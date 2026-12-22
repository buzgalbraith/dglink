"""
Register the omics scope classifiers of the NCI portals (GDC, PDC, GC).

Each portal keeps its own classifier class, and each assemble script labels
its portal's edges before the portals are merged. This registry is for code
that works on a merged graph (the post-hoc annotator, the dry run): it builds
one classifier per portal and combines them with a
``PortalDispatchClassifier``.
"""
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
