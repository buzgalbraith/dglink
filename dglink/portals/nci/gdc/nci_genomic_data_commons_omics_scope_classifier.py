"""
Classify the omics scope of NCI Genomic Data Commons files.

Assay keys (unprefixed from the manifest's ``file_*`` columns):
``data_category``, ``data_type``, ``experimental_strategy``.
"""
from dglink.core.omics_scope_classifiers import (AssayMetadataClassifier,
                                                 AssayRule, Scope)

from .constants import GDC_MANIFEST_PATH

PORTAL = "gdc"
GW, TG, RP = Scope.GENOME_WIDE, Scope.TARGETED, Scope.REPORTED


class NciGenomicCommonsOmicsScopeClassifier(AssayMetadataClassifier):
    """Classify the omics scope of GDC files by their data type and strategy."""

    portal = PORTAL
    assay_scope_rules = (
        AssayRule(PORTAL, {"data_type": "Gene Expression Quantification"},
                  GW, "RNA-seq gene counts"),
        AssayRule(PORTAL, {"data_type": "Splice Junction Quantification"},
                  GW, "RNA-seq junctions"),
        AssayRule(PORTAL, {"data_type": "Gene Level Copy Number"},
                  GW, "per-gene CN over the genome"),
        AssayRule(PORTAL, {"experimental_strategy": "miRNA-Seq"},
                  GW, "all detected miRNAs"),
        AssayRule(PORTAL,
                  {"experimental_strategy": "Reverse Phase Protein Array"},
                  TG, "antibody panel"),
        AssayRule(PORTAL, {"data_type": "Transcript Fusion"},
                  RP, "called fusion partners"),
        AssayRule(PORTAL, {"data_category": "Simple Nucleotide Variation"},
                  RP, "variant calls"),
        AssayRule(PORTAL, {"data_category": ("Clinical", "Biospecimen")},
                  RP, "genes named in metadata"),
        # Single Cell Analysis / Differential Gene Expression: result tables,
        # ambiguous, so left to the fallback
    )
    default_manifest = GDC_MANIFEST_PATH
    manifest_name_column = "file_file_name"
    manifest_assay_columns = {
        "data_category": "file_data_category",
        "data_type": "file_data_type",
        "experimental_strategy": "file_experimental_strategy",
    }
    # The manifest's placeholder for an absent experimental strategy
    manifest_missing_values = frozenset({"file_experimental_strategy_missing"})
