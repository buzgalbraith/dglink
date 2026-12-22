"""
Classify the omics scope of NF Data Portal files from their Synapse annotations.

Assay keys: ``assay``, ``dataType``, ``dataSubtype`` (the NF data model's file
annotations; ``fileFormat`` is cached too but not used). About a third of the tabular files that
yield genes are unannotated (notably most large expression matrices); they
go to the fallback classifier (count cutoff or LLM), as do assays whose
design is ambiguous (generic "mass spectrometry", RNA-seq tables without a
``dataType``).

The annotations are cached in a TSV (``NF_FILE_ANNOTATIONS_PATH``) by
``cache_file_annotations``, so classification needs no Synapse calls.
"""
import logging
import os
from collections.abc import Iterable, Mapping
from pathlib import Path

import polars as pl

from dglink.core.omics_scope_classifiers import AssayMetadataClassifier, AssayRule, Scope

from .constants import NF_DATA_PORTAL_CACHE_DIR

logger = logging.getLogger(__name__)

PORTAL = "nf"
NF_FILE_ANNOTATIONS_PATH = os.path.join(NF_DATA_PORTAL_CACHE_DIR, "file_annotations.tsv")
NF_TABULAR_FILE_PATHS = os.path.join(NF_DATA_PORTAL_CACHE_DIR, "tabular_file_paths.tsv")
# Annotation key -> manifest column
NF_ASSAY_KEYS = ("assay", "dataType", "dataSubtype", "fileFormat")

# Assays where a table's genes are the few the experiment singled out
_REPORTED_ASSAYS = (
    "whole exome sequencing", "whole genome sequencing", "targeted exome sequencing",
    "quantitative PCR", "immunohistochemistry", "immunocytochemistry", "immunoassay",
    "immunofluorescence", "western blot", "flow cytometry", "ELISA",
)


class NfDataPortalOmicsScopeClassifier(AssayMetadataClassifier):
    """Classify the omics scope of NF files by their Synapse assay annotations."""

    portal = PORTAL
    assay_scope_rules = (
        AssayRule(PORTAL, {"assay": "RNA-seq", "dataType": "gene expression", "dataSubtype": "processed"},
                  Scope.GENOME_WIDE, "processed RNA-seq expression matrix"),
        AssayRule(PORTAL, {"assay": "MIB/MS"},
                  Scope.TARGETED, "multiplexed inhibitor bead kinome panel"),
        AssayRule(PORTAL, {"dataType": "kinomics"},
                  Scope.TARGETED, "kinase-enriched (kinome) profiling"),
        AssayRule(PORTAL, {"assay": ("TMT quantitation", "iTRAQ", "label free mass spectrometry")},
                  Scope.GENOME_WIDE, "untargeted global proteome"),
        # Drug screens: the genes are a compound library's targets, a fixed panel.
        # Matched by assay, not dataType "drug screen": that tag is also put on
        # single-gene assays (sorbitol dehydrogenase, ATPase, focus forming)
        AssayRule(PORTAL, {"assay": ("cell viability assay", "high content screen", "high-throughput screening")},
                  Scope.TARGETED, "drug screen (compound library targets)"),
        AssayRule(PORTAL, {"assay": _REPORTED_ASSAYS},
                  Scope.REPORTED, "variant calls or single-gene assays"),
        # Generic mass spectrometry and RNA-seq without a dataType: left to the fallback
    )
    default_manifest = NF_FILE_ANNOTATIONS_PATH
    manifest_name_column = "file_name"
    # fileFormat is cached but not used as assay metadata: it says nothing about
    # design, and as part of the assay key it would make the count fallback size
    # every xlsx (or csv, ...) file of a project as one unit
    manifest_assay_columns = {k: k for k in ("assay", "dataType", "dataSubtype")}


def _annotation_value(annotations: Mapping, key: str) -> str:
    """Join a Synapse annotation's values (a list) with ';'; '' if absent."""
    v = annotations.get(key)
    if v is None:
        return ""
    if isinstance(v, (list, tuple)):
        return ";".join(str(x) for x in v if x is not None)
    return str(v)


def cache_file_annotations(
        file_ids: Iterable[str],
        path: Path | str = NF_FILE_ANNOTATIONS_PATH,
        refresh: bool = False,
        file_paths: Path | str | None = NF_TABULAR_FILE_PATHS) -> pl.DataFrame:
    """Fetch the Synapse annotations of NF files into the annotations cache.

    Files already cached are not fetched again unless `refresh`.

    Parameters
    ----------
    file_ids :
        Synapse file ids (``syn...``).
    path :
        The cache TSV (file_id, file_name, and one column per
        ``NF_ASSAY_KEYS``).
    refresh :
        If True, re-fetch files that are already cached.
    file_paths :
        The tabular file listing (file_syn_id, file_name) used for names;
        None or a missing file leaves names empty.

    Returns
    -------
    :
        The whole cache after the update.
    """
    from .utils import get_file_annotations  # Synapse client; only needed to fetch

    columns = ["file_id", "file_name", *NF_ASSAY_KEYS]
    path = Path(path)
    cached = (pl.read_csv(path, separator="\t", infer_schema_length=0) if path.exists()
              else pl.DataFrame(schema={c: pl.String for c in columns}))
    file_ids = list(dict.fromkeys(file_ids))
    todo = file_ids if refresh else [f for f in file_ids if f not in set(cached["file_id"])]
    names = {}
    if file_paths is not None and os.path.exists(file_paths):
        fp = pl.read_csv(file_paths, separator="\t", columns=["file_syn_id", "file_name"], infer_schema_length=0)
        names = dict(fp.unique("file_syn_id").iter_rows())
    if todo:
        logger.info(f"Fetching Synapse annotations for {len(todo)} NF files")
        fetched = get_file_annotations(file_ids=todo)
        new = pl.DataFrame(
            [{"file_id": f, "file_name": names.get(f, ""),
              **{k: _annotation_value(dict(a or {}), k) for k in NF_ASSAY_KEYS}}
             for f, a in fetched.items()],
            schema={c: pl.String for c in columns},
        )
        cached = pl.concat([cached.filter(~pl.col("file_id").is_in(new["file_id"].to_list())), new])
        path.parent.mkdir(parents=True, exist_ok=True)
        cached.write_csv(path, separator="\t")
    return cached
