"""
GLiDE decision-model adapter.

Talks to a GLiDE server (``python -m glide.server``) over its System One HTTP
API. GLiDE does not generate text: for a ``choice`` question it returns a
probability for every option, which this adapter maps onto the fields of the
pydantic schema. Every schema field must therefore be a float.

The schema can carry two optional class variables to shape the request:

- ``decision_question``: the question GLiDE answers (``instructions``).
  Defaults to ``context``.
- ``option_descriptions``: ``{field_name: description}`` shown next to each
  option (``criteria``). Missing fields get an empty description.

They are ``ClassVar``s so they stay out of ``model_json_schema()`` and do not
change the prompts other providers receive.
"""

import time
import logging
from typing import Type

import requests
from pydantic import BaseModel

from .llm_client import LLMClient
from ..timing import TIMER

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "http://localhost:8000"
SYSTEMONE_PATH = "/v1/systemone"
QUESTION_KEY = "entity_type"
# The request itself is invalid (bad payload, prompt too long, > 255 options,
# wrong API key): retrying gives the same answer.
NON_RETRYABLE_STATUS = {400, 401, 403, 404, 422}


class GlideRequestError(RuntimeError):
    """The GLiDE server rejected the request; retrying will not help."""


class GlideClient(LLMClient):
    """Client for a GLiDE server (local or remote)."""

    def __init__(
        self,
        model: str = "glide-2b",
        base_url: str = DEFAULT_BASE_URL,
        api_key: str | None = None,
        timeout: float = 300,
    ):
        self.model: str = model
        self.provider = "glide"
        self.url = base_url.rstrip("/") + SYSTEMONE_PATH
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers["Content-Type"] = "application/json"
        if api_key:
            self.session.headers["Authorization"] = f"Bearer {api_key}"

    @staticmethod
    def _criteria(schema: Type[BaseModel]) -> dict[str, str]:
        non_float = [k for k, f in schema.model_fields.items() if f.annotation is not float]
        if non_float:
            raise TypeError(
                f"GLiDE needs a schema of float fields (one per option); {schema.__name__} has {non_float}"
            )
        descriptions = getattr(schema, "option_descriptions", None) or {}
        return {k: descriptions.get(k, "") for k in schema.model_fields}

    def _request(self, context: str, user_prompt: str, schema: Type[BaseModel]) -> dict:
        # The state is what is being decided on (the column and its values),
        # the instructions are the question asked about it.
        return {
            "model": self.model,
            "state": user_prompt,
            "questions": {
                QUESTION_KEY: {
                    "type": "choice",
                    "instructions": getattr(schema, "decision_question", None) or context,
                    "criteria": self._criteria(schema),
                }
            },
        }

    def _post(self, request: dict) -> dict:
        response = self.session.post(self.url, json=request, timeout=self.timeout)
        try:
            body = response.json()
        except ValueError:
            body = {"error": response.text[:500]}
        if response.status_code in NON_RETRYABLE_STATUS:
            raise GlideRequestError(f"HTTP {response.status_code}: {body.get('error', body)}")
        if not response.ok:
            raise RuntimeError(f"HTTP {response.status_code}: {body.get('error', body)}")
        return body

    def structured_call(
        self,
        context: str,
        user_prompt: str,
        schema: Type[BaseModel],
        max_retries: int = 3,
        retry_delay: float = 1.0,
        temperature: float | None = 0.0,
    ) -> BaseModel:
        """Score every schema field as an option and return their probabilities.

        ``temperature`` is accepted for interface compatibility only: GLiDE
        reads probabilities in one forward pass and does not sample.
        """
        request = self._request(context, user_prompt, schema)
        last_error = None
        for attempt in range(max_retries):
            try:
                with TIMER.stage("llm"):
                    body = self._post(request)
                usage = body.get("usage") or {}
                TIMER.add(
                    "llm",
                    input_tokens=usage.get("input_tokens"),
                    output_tokens=usage.get("output_tokens"),
                )
                return schema.model_validate(body["answers"][QUESTION_KEY]["probabilities"])
            except GlideRequestError:
                raise
            except Exception as e:
                last_error = e
                logger.warning(
                    f"{self.provider} call to {self.model} at {self.url} failed "
                    f"(attempt {attempt + 1}/{max_retries}): {type(e).__name__}: {e}"
                )
                time.sleep(retry_delay * (2**attempt))
        raise RuntimeError(
            f"No valid {self.provider} response from {self.model} after {max_retries} attempts"
        ) from last_error
