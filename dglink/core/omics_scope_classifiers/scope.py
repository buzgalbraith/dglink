"""
Define the data types shared by the omics scope classifiers.

A gene column's *omics scope* says what its gene membership tells us about the
study it came from:

- ``reported``: genes the data actually singles out (mutation calls, fusion
  partners, hit lists, genes named in metadata).
- ``targeted``: the feature space of an assay designed around a pre-selected
  panel (NanoString, RPPA, PRM/SRM, amplicon panels), whatever its size.
- ``genome_wide``: the feature space of an untargeted assay that measures
  everything detectable (RNA-seq, gene-level copy number, miRNA-seq, global,
  phospho- or glyco-proteomics), however few features it detected.

Scope is a property of the experiment design, not only of the gene count: an
untargeted proteome detects ~8k proteins and an RPPA panel has ~150
antibodies, so count cutoffs alone get both wrong.
"""
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum
import json

# Edge property holding the omics scopes of a group -> gene edge. A string[]
# (unioned when one edge is found in several files), so "is this edge reported
# anywhere?" is `'reported' IN e.omics_scope`. Empty for unscoped edges.
from dglink.core.constants import OMICS_SCOPE_EDGE_ATTRIBUTE  # noqa: F401  (re-exported)


class Scope(str, Enum):
    """Omics scope of a gene column, from most to least specific.

    ``graph_omics_scope.most_specific_value`` relies on the declaration
    order.
    """

    REPORTED = "reported"
    TARGETED = "targeted"
    GENOME_WIDE = "genome_wide"




# Grounded entity types counted as genes when sizing a column
GENE_ENTITY_TYPES = frozenset(
    {
        "biolink:Gene",
        "biolink:Protein",
        "biolink:RNAProduct",
        "biolink:GeneProduct",
        "biolink:GeneOrGeneProduct",
    }
)


@dataclass(frozen=True)
class ScopeContext:
    """Store everything a classifier may use to decide a column's scope.

    Parameters
    ----------
    column :
        Name of the original (pre-grounding) column.
    n_genes :
        Distinct grounded gene entities in the column.
    file_name :
        Name of the file the column came from, if known.
    portal :
        Portal key, e.g. ``"gdc"``, ``"pdc"``, ``"gc"``, ``"nf"``.
    assay :
        Portal-provided assay metadata with unprefixed keys. GDC uses
        ``data_category``, ``data_type``, ``experimental_strategy``; PDC uses
        ``data_category``, ``file_type``, ``experiment_type``.
    unit_n_genes :
        Distinct genes across the same group's files of the same assay
        (group x assay union), if known. Portals split one assay over many
        files, so this is a better size estimate than ``n_genes``.
    headers :
        Column headers of the table (may be truncated).
    sample_values :
        A few raw values from the column.
    """

    column: str
    n_genes: int
    file_name: str | None = None
    portal: str | None = None
    assay: Mapping[str, str] | None = None
    unit_n_genes: int | None = None
    headers: tuple[str, ...] = ()
    sample_values: tuple[str, ...] = ()

    def assay_key(self) -> tuple | None:
        """Return a hashable (portal, assay) key, or None without an assay."""
        if not self.assay:
            return None
        return (self.portal,
                tuple(sorted((k, str(v)) for k, v in self.assay.items())))

    def assay_json(self) -> str:
        """Return the assay metadata as JSON with sorted keys."""
        return json.dumps(dict(self.assay or {}), sort_keys=True)


@dataclass(frozen=True)
class ScopeDecision:
    """Store a classifier's answer for one column, with its provenance."""

    scope: Scope
    method: str
    confidence: float = 1.0
    reason: str = ""
    extra: Mapping[str, object] = field(default_factory=dict)
