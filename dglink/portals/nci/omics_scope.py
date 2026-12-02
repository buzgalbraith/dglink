"""
Register the omics scope classifiers of the NCI portals (GDC, PDC, GC).

Each portal keeps its own classifier class; this registers them so code that
works on a merged graph (the post-hoc annotator, the dry run) can build one
classifier over several portals.
"""
from collections.abc import Iterable, Mapping
from pathlib import Path

from dglink.core.omics_scope_classifiers import (DEFAULT_CLASSIFIER_KIND,
                                                 OmicsScopeClassifier,
                                                 make_omics_scope_classifier)

from .gc import NciGeneralCommonsOmicsScopeClassifier
from .gdc import NciGenomicCommonsOmicsScopeClassifier
from .pdc import NciProteomicCommonsOmicsScopeClassifier

# Portal key (ScopeContext.portal, the group CURIE prefix without "nci") ->
# classifier class
NCI_OMICS_SCOPE_CLASSIFIERS = {
    c.portal: c for c in (NciGenomicCommonsOmicsScopeClassifier,
                          NciProteomicCommonsOmicsScopeClassifier,
                          NciGeneralCommonsOmicsScopeClassifier)
}


def nci_omics_scope_classifier(
        kind: str = DEFAULT_CLASSIFIER_KIND,
        portals: Iterable[str] | None = None,
        manifest_paths: Mapping[str, Path | str] | None = None,
        **fallback_kwargs) -> OmicsScopeClassifier:
    """Make an omics scope classifier over NCI portals, named by key.

    Parameters
    ----------
    kind :
        One of ``CLASSIFIER_KINDS``.
    portals :
        The portal keys (e.g. ``["gdc", "pdc"]``). If not given, all NCI
        portals are used.
    manifest_paths :
        Portal key -> manifest path, overriding the portals' default
        manifests.
    fallback_kwargs :
        Count cutoff and LLM settings, see ``make_fallback``.

    Returns
    -------
    :
        The classifier, see ``make_omics_scope_classifier``.
    """
    portals = (list(NCI_OMICS_SCOPE_CLASSIFIERS) if portals is None
               else list(portals))
    unknown = set(portals) - set(NCI_OMICS_SCOPE_CLASSIFIERS)
    if unknown:
        raise ValueError(f"Unknown NCI portal(s) {sorted(unknown)}; expected "
                         f"{sorted(NCI_OMICS_SCOPE_CLASSIFIERS)}")
    return make_omics_scope_classifier(
        kind, portals=[NCI_OMICS_SCOPE_CLASSIFIERS[p] for p in portals],
        manifest_paths=manifest_paths, **fallback_kwargs)
