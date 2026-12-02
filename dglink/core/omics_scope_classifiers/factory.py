"""
Build a configured omics scope classifier from a short name and its portals.

Shared by the assemble scripts and the post-hoc graph annotator, so both label
edges the same way.

Kinds (the method for files no assay rule covers):
  * ``count``     -- count cutoff only; portal assay rules are not used.
  * ``rules``     -- portal assay rules, count cutoff as fallback (the default:
                     free, deterministic, no API key).
  * ``rules+llm`` -- portal assay rules, then the LLM for files no rule covers,
                     then the count cutoff if the LLM fails or is unsure.
"""
from collections.abc import Mapping, Sequence
from pathlib import Path

from .assay_metadata_classifier import AssayMetadataClassifier
from .count_cutoff_classifier import CountCutoffClassifier
from .llm_scope_classifier import LLMScopeClassifier
from .omics_scope_classifier import OmicsScopeClassifier

CLASSIFIER_KINDS = ("count", "rules", "rules+llm")
DEFAULT_CLASSIFIER_KIND = "rules"


def make_fallback(kind: str = DEFAULT_CLASSIFIER_KIND,
                  reported_max: int = 250, genome_wide_min: int = 10_000,
                  prefer_unit: bool = True, provider: str = "openai",
                  model: str = "gpt-5-mini", max_llm_calls: int | None = None,
                  **llm_kwargs) -> OmicsScopeClassifier:
    """Make the classifier for files that no assay rule covers.

    Parameters
    ----------
    kind :
        One of ``CLASSIFIER_KINDS``. ``rules+llm`` gives an LLM classifier
        that falls back to the count cutoff; the others give the count
        cutoff.
    reported_max :
        The count cutoff's reported bound.
    genome_wide_min :
        The count cutoff's genome-wide bound.
    prefer_unit :
        If True, the count cutoff sizes by the group x assay union.
    provider :
        The LLM provider.
    model :
        The LLM model name.
    max_llm_calls :
        The budget of LLM calls.
    llm_kwargs :
        Other LLMScopeClassifier settings.

    Returns
    -------
    :
        The fallback classifier.
    """
    if kind not in CLASSIFIER_KINDS:
        raise ValueError(f"Unknown omics scope classifier kind {kind!r}; "
                         f"expected one of {CLASSIFIER_KINDS}")
    count = CountCutoffClassifier(reported_max=reported_max,
                                  genome_wide_min=genome_wide_min,
                                  prefer_unit=prefer_unit)
    if kind != "rules+llm":
        return count
    return LLMScopeClassifier(provider=provider, model=model, fallback=count,
                              max_calls=max_llm_calls, **llm_kwargs)


def make_omics_scope_classifier(
        kind: str = DEFAULT_CLASSIFIER_KIND,
        portals: Sequence[type[AssayMetadataClassifier]] = (),
        manifest_paths: Mapping[str, Path | str] | None = None,
        **fallback_kwargs) -> OmicsScopeClassifier:
    """Make the omics scope classifier for `kind` over `portals`.

    Parameters
    ----------
    kind :
        One of ``CLASSIFIER_KINDS`` (see the module docstring).
    portals :
        Portal classifier classes (AssayMetadataClassifier subclasses), e.g.
        ``[NciProteomicCommonsOmicsScopeClassifier]``. One portal gives that
        portal's classifier, which is what an assemble script passes to
        ``get_tabular_data``. Several give one AssayMetadataClassifier with
        their rules concatenated and their file tables merged, for merged
        graphs. With ``count``, the rules are dropped.
    manifest_paths :
        Portal -> manifest path, overriding the portals' default manifests.
    fallback_kwargs :
        Count cutoff and LLM settings, see ``make_fallback``.

    Returns
    -------
    :
        The classifier. Without portals, the bare fallback (``count``) or an
        assay classifier without rules.
    """
    fallback = make_fallback(kind, **fallback_kwargs)
    manifest_paths = dict(manifest_paths or {})
    unknown = set(manifest_paths) - {p.portal for p in portals}
    if unknown:
        raise ValueError(f"Manifest override(s) for portal(s) not given: "
                         f"{sorted(unknown)}")
    rules = () if kind == "count" else None
    built = [p(rules=rules, fallback=fallback,
               manifest_path=manifest_paths.get(p.portal)) for p in portals]
    if len(built) == 1:
        return built[0]
    if not built and kind == "count":
        return fallback
    file_assays = {}
    for c in built:
        file_assays.update(c.file_assays)
    return AssayMetadataClassifier([r for c in built for r in c.rules],
                                   fallback=fallback, file_assays=file_assays)


def find_llm(classifier: OmicsScopeClassifier) -> LLMScopeClassifier | None:
    """Find the LLMScopeClassifier in a classifier's chain of fallbacks.

    Parameters
    ----------
    classifier :
        The classifier to search, itself included.

    Returns
    -------
    :
        The LLM classifier, or None if the chain has none.
    """
    seen = 0
    while classifier is not None and seen < 10:
        if isinstance(classifier, LLMScopeClassifier):
            return classifier
        classifier = getattr(classifier, "fallback", None)
        seen += 1
    return None
