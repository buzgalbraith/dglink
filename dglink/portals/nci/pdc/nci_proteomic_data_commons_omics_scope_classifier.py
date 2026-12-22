"""
Classify the omics scope of NCI Proteomic Data Commons files.

Assay keys: ``data_category``, ``file_type``. The study-level
``experiment_type`` (TMT/iTRAQ/Label Free) is the quantification label and
says nothing about targeting, so the rules key on ``data_category``.
"""
from dglink.core.omics_scope_classifiers import (AssayMetadataClassifier,
                                                 AssayRule, Scope)

from .constants import PDC_MANIFEST_PATH

PORTAL = "pdc"


class NciProteomicCommonsOmicsScopeClassifier(AssayMetadataClassifier):
    """Classify the omics scope of PDC files by their data category."""

    portal = PORTAL
    assay_scope_rules = (
        AssayRule(PORTAL, {"data_category": "Protein Assembly"},
                  Scope.GENOME_WIDE, "untargeted global proteome"),
        AssayRule(PORTAL, {"data_category": "Alternate Processing Pipeline"},
                  Scope.GENOME_WIDE,
                  "re-processed untargeted (glyco/phospho/acetyl) proteome"),
        AssayRule(PORTAL, {"data_category": "Other Metadata"},
                  Scope.REPORTED, "genes named in metadata"),
        # Supplementary Data: heterogeneous, so left to the fallback
    )
    default_manifest = PDC_MANIFEST_PATH
    manifest_name_column = "file_name"
    manifest_assay_columns = {"data_category": "data_category",
                              "file_type": "file_type"}
