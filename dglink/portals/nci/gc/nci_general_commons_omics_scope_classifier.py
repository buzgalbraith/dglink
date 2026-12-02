"""
Classify the omics scope of NCI General Commons files.

The General Commons manifest records only file names and formats (CSV, XLSX,
...), not assays, so there are no assay rules: GC files always go to the
fallback classifier (count cutoff or LLM). File format is deliberately not
reported as assay metadata; it says nothing about design, and an LLM
classifier would otherwise cache every CSV under one answer.
"""
import os

from dglink.core.omics_scope_classifiers import AssayMetadataClassifier

from .constants import GC_MANIFEST_PATH


class NciGeneralCommonsOmicsScopeClassifier(AssayMetadataClassifier):
    """Classify the omics scope of GC files, which have no assay metadata."""

    portal = "gc"
    assay_scope_rules = ()
    default_manifest = GC_MANIFEST_PATH
    manifest_name_column = "file_name"
    manifest_extra_columns = ("path",)

    def file_name(self, row):
        """Return the downloaded file's local name, else its portal name.

        Portal names are often generic (``table_1.csv``); local names carry
        the study and sample
        (``characterization_tables..._NCNHIR_20nm_colloidal_silver..._table_1.csv``),
        which gives an omics scope classifier more to go on.
        """
        if row["path"]:
            return os.path.basename(row["path"])
        return row["file_name"]
