"""
Generic Amazon Bedrock adapter using the model-agnostic Converse API.

Works for any Bedrock model that supports Converse structured outputs
(``outputConfig.textFormat`` = the pydantic schema as JSON schema), e.g.
Claude (``global.anthropic.claude-haiku-5-5``, the default) or OpenAI models
such as ``global.openai.gpt-6-luna``.

AWS credentials come from the normal chain (env vars, ~/.aws config/SSO/login),
and the region from $AWS_REGION, default us-east-1.
"""

import json
import os
import time
import logging
from typing import Type
from pydantic import BaseModel

from .llm_client import LLMClient
from ..optional_deps import import_optional
from ..timing import TIMER

logger = logging.getLogger(__name__)

DEFAULT_BEDROCK_MODEL = "global.anthropic.claude-haiku-5-5"
# Bedrock errors that retrying won't fix: bad request/model ID, no model access
NON_RETRYABLE_ERRORS = {
    "ValidationException",
    "AccessDeniedException",
    "ResourceNotFoundException",
    "UnrecognizedClientException",
}


def json_schema_for(schema: Type[BaseModel]) -> dict:
    """Return the pydantic model as a JSON schema for structured outputs."""
    sc = schema.model_json_schema()
    # Structured outputs require it on every object, including nested ones in $defs
    for obj in [sc, *sc.get("$defs", {}).values()]:
        if obj.get("type") == "object":
            obj["additionalProperties"] = False
    return sc


class BedrockClient(LLMClient):
    """
    Bedrock Converse implementation of the LLM client adapter.
    """

    def __init__(
        self,
        model: str = DEFAULT_BEDROCK_MODEL,
        max_tokens: int = 16000,
        read_timeout: float = 300.0,
    ):
        """Initialize a Bedrock runtime client.

        Parameters
        ----------
        model :
            Bedrock model or inference-profile ID, e.g. ``global.anthropic.claude-haiku-5-5``
            or ``global.openai.gpt-6-luna``.
        max_tokens :
            Per-response output cap. Reasoning counts toward it, so keep it
            well above the size of the JSON answer.
        read_timeout :
            Seconds to wait for a reply before failing the request.
        """
        boto3 = import_optional("boto3", "bedrock")
        botocore_config = import_optional("botocore.config", "bedrock")
        self.model: str = model or DEFAULT_BEDROCK_MODEL
        self.provider = "bedrock"
        self.max_tokens = max_tokens
        self.client = boto3.client(
            service_name="bedrock-runtime",
            region_name=os.environ.get("AWS_REGION", "us-east-1"),
            config=botocore_config.Config(
                read_timeout=read_timeout,
                retries={"max_attempts": 3, "mode": "adaptive"},  # Throttling/5xx
            ),
        )

    def _request(self, context: str, user_prompt: str, schema: Type[BaseModel]) -> dict:
        return {
            "modelId": self.model,
            "system": [{"text": context}],
            "messages": [{"role": "user", "content": [{"text": user_prompt}]}],
            "inferenceConfig": {"maxTokens": self.max_tokens},
            "outputConfig": {
                "textFormat": {
                    "type": "json_schema",
                    "structure": {
                        "jsonSchema": {
                            "schema": json.dumps(json_schema_for(schema)),
                            "name": schema.__name__,
                        }
                    },
                }
            },
        }

    @staticmethod
    def _parse_reply(response: dict, schema: Type[BaseModel]) -> BaseModel:
        """Validate a Converse reply against ``schema``.

        Reasoning blocks are skipped; the answer is the text block.
        """
        stop_reason = response.get("stopReason")
        if stop_reason == "max_tokens":
            raise RuntimeError("reply hit max_tokens")
        if stop_reason == "refusal":
            raise RuntimeError("model refused")
        if stop_reason in ("content_filtered", "guardrail_intervened"):
            raise RuntimeError(f"reply blocked: {stop_reason}")
        content = response.get("output", {}).get("message", {}).get("content", [])
        text = next((b["text"] for b in content if "text" in b), "")
        return schema.model_validate_json(text)

    def structured_call(
        self,
        context: str,
        user_prompt: str,
        schema: Type[BaseModel],
        max_retries: int = 3,
        retry_delay: float = 1.0,
        temperature: float | None = 0.0,
    ) -> BaseModel:
        """Make an LLM API call with structured pydantic response format.

        ``temperature`` is accepted for interface compatibility but not sent:
        current Claude models and reasoning models reject non-default sampling
        parameters. boto3 retries throttling and server errors, and this loop
        also retries refusals, truncated replies and replies that fail schema
        validation.
        """
        request = self._request(context, user_prompt, schema)
        last_error = None
        for attempt in range(max_retries):
            try:
                with TIMER.stage("llm"):
                    response = self.client.converse(**request)
                usage = response.get("usage") or {}
                TIMER.add(
                    "llm",
                    input_tokens=usage.get("inputTokens"),
                    output_tokens=usage.get("outputTokens"),
                )
                return self._parse_reply(response, schema)
            except Exception as e:
                code = getattr(e, "response", {}).get("Error", {}).get("Code")
                if code in NON_RETRYABLE_ERRORS:
                    raise
                last_error = e
                logger.warning(
                    f"{self.provider} call to {self.model} failed (attempt {attempt + 1}/{max_retries}): "
                    f"{type(e).__name__}: {e}"
                )
                time.sleep(retry_delay * (2**attempt))
        raise RuntimeError(
            f"No valid {self.provider} response from {self.model} after {max_retries} attempts"
        ) from last_error
