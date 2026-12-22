"""
Classify the omics scope of NHLBI BioData Catalyst (BDC) files.

Assay key: ``data_type``, from the cached Gen3 file manifest
(``project_to_files.tsv``, written by ``NhlbiBioDataCatalystClient``). The
manifest's ``node_type`` is not used: every tabular file is a
``reference_file``, so it says nothing about design, and as part of the assay
key it would make the count fallback size unrelated files as one unit. Nor is
``data_format`` (TXT, CSV, ...), for the same reason.

The open tabular files seen so far have two data types:

- ``Variant Annotation`` (1000 Genomes): per-chromosome annotated coding
  variants called from WGS of the whole 1000 Genomes cohort. A single file
  holds only one chromosome's ~1k genes, but together they cover every gene
  with a coding variant in ~2.5k genomes (~20k genes). The genes are the
  feature space of an untargeted assay, not genes the study singles out.
- ``Unharmonized Clinical Data`` (BioLINCC teaching sets, tutorials): genes
  named in clinical or file metadata.

Other data types (e.g. from controlled-access studies) go to the fallback.
"""
from dglink.core.omics_scope_classifiers import (AssayMetadataClassifier,
                                                 AssayRule, Scope)

from .constants import BDC_CURIE_PREFIX, BDC_MANIFEST_PATH

# Must match the portal key the post-hoc annotator derives from group CURIEs
# (the prefix, here not starting with "nci")
PORTAL = BDC_CURIE_PREFIX


class NhlbiBioDataCatalystOmicsScopeClassifier(AssayMetadataClassifier):
    """Classify the omics scope of BDC files by their data type."""

    portal = PORTAL
    assay_scope_rules = (
        AssayRule(PORTAL, {"data_type": "Variant Annotation"},
                  Scope.GENOME_WIDE,
                  "cohort-wide WGS variant annotation (every gene with a variant)"),
        AssayRule(PORTAL, {"data_type": ("Unharmonized Clinical Data",
                                         "Harmonized Clinical Data",
                                         "Clinical Data")},
                  Scope.REPORTED, "genes named in clinical metadata"),
    )
    default_manifest = BDC_MANIFEST_PATH
    manifest_id_column = "object_id"
    manifest_name_column = "file_name"
    manifest_assay_columns = {"data_type": "data_type"}
