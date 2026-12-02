"""
Classify omics scope by asking an LLM about the experiment design.

The model sees the portal, assay metadata, file name, headers, gene count and
sample values, and is asked whether the assay is untargeted, a curated panel,
or a list of called/selected genes, judged by design rather than size.

Calls are cached: by (portal, assay) when assay metadata exists, since every
file of an assay gets the same answer, else by (file, column). The client is
created lazily, so constructing the classifier needs no API key.
"""
import json
import logging
import textwrap
import threading

from pydantic import BaseModel

from ..column_selectors.llm_selector import make_llm_client
from ..llm_clients import LLMClient
from .count_cutoff_classifier import CountCutoffClassifier
from .omics_scope_classifier import OmicsScopeClassifier
from .scope import Scope, ScopeContext, ScopeDecision

logger = logging.getLogger(__name__)


class ScopeResponse(BaseModel):
    """Store the LLM's probability for each scope."""

    reported: float
    targeted: float
    genome_wide: float


SYSTEM_PROMPT = textwrap.dedent("""
    You are a genomics data curator. You are shown one column of gene or protein
    identifiers from a data file in a biomedical data portal, with metadata about
    the file. Decide what the column's gene membership says about the study:

    - reported: the genes were singled out by the data: mutation or variant calls,
      fusion partners, differential-expression hits, genes named in clinical or
      sample metadata, a short list in a supplementary table.
    - targeted: the column is the feature space of an assay designed around a
      pre-selected panel: NanoString panels, RPPA antibody panels, PRM/SRM/MRM,
      amplicon or capture panels. Size does not matter.
    - genome_wide: the column is the feature space of an untargeted assay that
      measures everything detectable: RNA-seq or microarray expression, gene-level
      copy number, miRNA-seq, global/phospho/glyco/acetyl proteomics. Size does not
      matter; an untargeted proteome may detect only a few thousand proteins.

    Judge by experiment design, not by the number of genes alone.
    Give a probability for each class; the three values must sum to 1.
""").strip()


class LLMScopeClassifier(OmicsScopeClassifier):
    name = "llm_scope"

    def __init__(self, provider: str = "openai", model: str = "gpt-5-mini",
                 confidence_threshold: float = 0.5,
                 fallback: OmicsScopeClassifier | None = None,
                 max_retries: int = 3, retry_delay: float = 1.0,
                 temperature: float = 0.0,
                 llm_client: LLMClient | None = None,
                 max_calls: int | None = None) -> None:
        """Initialize the LLM omics scope classifier.

        Parameters
        ----------
        provider :
            The LLM provider (e.g. ``"openai"``).
        model :
            The model name.
        confidence_threshold :
            Below this top-class probability, defer to `fallback`.
        fallback :
            The classifier used on low confidence, a failed call or a spent
            budget. If not given, a CountCutoffClassifier is used.
        max_retries :
            The number of retries of a failed call.
        retry_delay :
            The delay between retries, in seconds.
        temperature :
            The sampling temperature.
        llm_client :
            A client to use (e.g. in tests). If not given, one is made on
            first use, so constructing the classifier needs no API key.
        max_calls :
            The budget of LLM calls. Once spent, uncached columns use
            `fallback`.
        """
        self.provider = provider.lower()
        self.model = model
        self.confidence_threshold = confidence_threshold
        self.fallback = (fallback if fallback is not None
                         else CountCutoffClassifier())
        self.max_retries = max_retries
        self.retry_delay = retry_delay
        self.temperature = temperature
        self._client = llm_client
        self.max_calls = max_calls
        self._cache: dict[tuple, ScopeDecision] = {}
        self.n_calls = 0
        # classify() may be called from worker threads
        self._lock = threading.Lock()

    @property
    def llm_client(self) -> LLMClient:
        """Return the LLM client, making it on first use."""
        if self._client is None:
            self._client = make_llm_client(self.provider, self.model)
        return self._client

    @staticmethod
    def cache_key(ctx: ScopeContext) -> tuple:
        """Return the key a context's answer is cached under.

        Contexts with assay metadata share one answer per (portal, assay);
        others are cached per (portal, file, column).
        """
        key = ctx.assay_key()
        if key is not None:
            return ("assay", key)
        return ("file", ctx.portal, ctx.file_name, ctx.column)

    def user_prompt(self, ctx: ScopeContext) -> str:
        """Return the user prompt describing one column."""
        size = f"{ctx.n_genes} distinct genes in this column"
        if ctx.unit_n_genes is not None:
            size += (f"; {ctx.unit_n_genes} across all of this study's files "
                     f"of the same assay")
        return textwrap.dedent(f"""
            Portal: {ctx.portal or "unknown"}
            Assay metadata: {ctx.assay_json() if ctx.assay else "none"}
            File name: {ctx.file_name or "unknown"}
            Column: {ctx.column}
            Size: {size}
            Table headers: {json.dumps(list(ctx.headers))}
            Example values: {json.dumps(list(ctx.sample_values))}
        """).strip()

    def classify(self, ctx: ScopeContext) -> ScopeDecision:
        key = self.cache_key(ctx)
        with self._lock:
            if key in self._cache:
                return self._cache[key]
            over_budget = (self.max_calls is not None
                           and self.n_calls >= self.max_calls)
            if not over_budget:
                self.n_calls += 1
        if over_budget:
            d = self.fallback.classify(ctx)
            return ScopeDecision(d.scope, f"{self.name}>{d.method}",
                                 d.confidence, f"llm budget spent; {d.reason}")
        try:
            resp = self.llm_client.structured_call(
                context=SYSTEM_PROMPT,
                user_prompt=self.user_prompt(ctx),
                schema=ScopeResponse,
                max_retries=self.max_retries,
                retry_delay=self.retry_delay,
                temperature=self.temperature,
            ).model_dump()
        except Exception as e:  # noqa: BLE001 - Fall back, don't fail the run
            logger.warning(f"LLM omics scope call failed for {key}: {e}")
            d = self.fallback.classify(ctx)
            return ScopeDecision(d.scope, f"{self.name}>{d.method}",
                                 d.confidence, f"llm error; {d.reason}")
        best = max(resp, key=resp.get)
        if resp[best] < self.confidence_threshold:
            d = self.fallback.classify(ctx)
            decision = ScopeDecision(
                d.scope, f"{self.name}>{d.method}", d.confidence,
                f"llm low confidence {resp}; {d.reason}", {"llm": resp},
            )
        else:
            decision = ScopeDecision(Scope(best), self.name, float(resp[best]),
                                     "", {"llm": resp})
        with self._lock:
            self._cache[key] = decision
        return decision
