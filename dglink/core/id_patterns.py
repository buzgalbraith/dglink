"""
Detect columns of database identifiers (Ensembl ids, CURIEs, ...) in a table, and
ground their values without text grounding.

The sources to look for are bioregistry prefixes, given by the user (see
``build_id_patterns``). A column is an id column of a source when almost all of a
sample of its values are ids of that source (``detect_id_source``). Its values are
then grounded as CURIEs of that source (``resolve_id``): the CURIE is the node, its
name is looked up in INDRA's bio ontology where INDRA knows the namespace and is
the CURIE itself otherwise, and the IRI comes from bioregistry. Human Ensembl gene
ids are mapped to HGNC, so that they land on the same gene nodes as text grounding.
"""

from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
import logging
import re

import bioregistry
from bioregistry import normalize_curie, get_bioregistry_iri
from indra.databases import hgnc_client, mgi_client
from indra.databases.identifiers import ensure_prefix_if_needed, get_ns_from_identifiers
from indra.ontology.bio import bio_ontology

from .grounding import DEFAULT_BIOLINK_CATEGORY

logger = logging.getLogger(__name__)

_NA = (None, None, None, None)

# check to make sure no pattern matches obvious false positives 
JUNK_PROBES = ("1", "12", "123", "12345", "1234567", "sample1", "TP53", "WT", "A1", "control")

# bioregistry's ensembl pattern ends in a catch-all ([A-Z_a-z0-9]+...) that matches anything so over-ride
PATTERN_OVERRIDES = {
    "ensembl": r"ENS[A-Z]*[EFGPRT]\d{11}(?:\.\d+)?",
}

# default sources and their entity type. Only supporting sources that resolve 
# to name spaces used by Gilda to prevent the same concept appearing under two
# curies
DEFAULT_ID_SOURCES = {
    "ensembl": "biolink:Gene",
    "hgnc": "biolink:Gene",
    "chebi": "biolink:SmallMolecule",
}


def _anchored(pattern: str) -> re.Pattern:
    # Anchor the whole pattern: some bioregistry patterns (e.g. uniprot's '^A|B$')
    # only anchor the ends of their first and last alternatives
    return re.compile(rf"^(?:{pattern.removeprefix('^').removesuffix('$')})$")


@dataclass(frozen=True, eq=False)
class IdPatterns:
    """Compiled id patterns for a set of sources (build with ``build_id_patterns``)."""

    patterns: dict[str, re.Pattern]  # bioregistry prefix -> anchored local id pattern
    labels: dict[str, str | None]    # prefix -> Biolink label for unnamed ids, or None
    distinctive: frozenset[str]      # prefixes usable on any column
    keep_unmapped_ensembl: bool = False  # see resolve_id

    def identifier(self, value: str, prefix: str) -> str | None:
        """The local id `value` is of `prefix` (a CURIE or a bare id), or None."""
        return self._match(value, prefix)[0]

    def _match(self, value: str, prefix: str) -> tuple[str | None, bool]:
        """(local id or None, whether `value` was a CURIE naming `prefix`)."""
        value = value.strip()
        explicit = False
        if ":" in value:
            ref = bioregistry.parse_curie(value)
            if ref is not None and ref.prefix == prefix:
                value, explicit = ref.identifier, True
        return (value if self.patterns[prefix].match(value) else None), explicit

    def sources_for(self, value: str) -> dict[str, bool]:
        """Prefix -> whether `value` names it as a CURIE, for each prefix `value` is an id of."""
        matches = {p: self._match(value, p) for p in self.patterns}
        return {p: explicit for p, (ident, explicit) in matches.items() if ident is not None}


@lru_cache(maxsize=None)
def _build(sources: tuple[tuple[str, str | None], ...], keep_unmapped_ensembl: bool) -> IdPatterns:
    patterns, labels, distinctive = {}, {}, set()
    for src, label in sources:
        prefix = bioregistry.normalize_prefix(src)
        pattern = PATTERN_OVERRIDES.get(prefix) or (prefix and bioregistry.get_pattern(prefix))
        if not pattern:
            logger.warning(f"id source {src!r} is not a bioregistry prefix with a pattern; skipped")
            continue
        patterns[prefix] = _anchored(pattern)
        labels[prefix] = label
        if not any(patterns[prefix].match(p) for p in JUNK_PROBES):
            distinctive.add(prefix)
    return IdPatterns(patterns, labels, frozenset(distinctive), keep_unmapped_ensembl)


def build_id_patterns(sources, keep_unmapped_ensembl: bool = False) -> IdPatterns | None:
    """Compile the id patterns for `sources` (cached: each set is compiled once).

    Parameters
    ----------
    sources :
        Bioregistry prefixes (or synonyms, e.g. "entrez"), as an iterable, or a dict
        of prefix -> Biolink label (e.g. {"ensembl": "biolink:Gene"}), the label
        given to ids whose name INDRA does not know. An IdPatterns is returned as
        it is. None or empty: no id detection.
    keep_unmapped_ensembl :
        Keep Ensembl ids that do not map to an HGNC gene, as ensembl CURIEs named by
        their CURIE. By default they are not grounded (see resolve_id).
    """
    if isinstance(sources, IdPatterns):
        return sources
    if not sources:
        return None
    items = sources.items() if isinstance(sources, dict) else ((s, None) for s in sources)
    return _build(tuple(sorted(items)), keep_unmapped_ensembl)


def detect_id_source(values, column_name, id_patterns: IdPatterns, sample: int = 20,
                     min_frac: float = 0.9, min_values: int = 2) -> str | None:
    """The source a column's values are ids of, or None.

    A source is detected when at least `min_frac` of up to `sample` distinct
    non-missing values are its ids, and it is the only such source. A
    non-distinctive source (bare numbers or words) also needs the values to be
    CURIEs naming it ("HGNC:7773") or the column name to name it, e.g.
    "entrez_gene_id" for ncbigene.
    """
    vals = [str(v).strip() for v in values.dropna().unique()[:sample]]
    vals = [v for v in vals if v]
    if len(vals) < min_values:
        return None
    counts, explicit = Counter(), Counter()
    for v in vals:
        for p, is_curie in id_patterns.sources_for(v).items():
            counts[p] += 1
            explicit[p] += is_curie
    candidates = {p for p, n in counts.items() if n / len(vals) >= min_frac}
    named = {bioregistry.normalize_prefix(t) for t in re.split(r"[\W_]+", str(column_name)) if t}
    candidates = {p for p in candidates
                  if p in id_patterns.distinctive or p in named or explicit[p] / len(vals) >= min_frac}
    return candidates.pop() if len(candidates) == 1 else None


# Mouse Ensembl gene id -> MGI id (INDRA's MGI resource keeps MGI -> Ensembl)
_MOUSE_ENSEMBL_TO_MGI = {ens: mgi for mgi, ens in mgi_client.mgi_id_to_ensembl.items()}


def _ensembl_to_hgnc(identifier: str) -> str | None:
    """HGNC id of a human Ensembl gene id, or of the human ortholog of a mouse one."""
    if identifier.startswith("ENSMUSG"):
        mgi_id = _MOUSE_ENSEMBL_TO_MGI.get(identifier)
        return hgnc_client.get_hgnc_from_mouse(mgi_id) if mgi_id else None
    return hgnc_client.get_hgnc_from_ensembl(identifier)


@lru_cache(maxsize=None)
def resolve_id(prefix: str, identifier: str, label: str | None = None,
               keep_unmapped_ensembl: bool = False) -> tuple:
    """Ground an id as (curie, entity_type, name, iri), as ``_ground_value`` returns.

    Ensembl gene ids (human, or mouse through MGI orthology) that map to HGNC are
    grounded to the HGNC gene, as text grounding grounds gene symbols. Ensembl ids
    that do not map (mostly GENCODE genes without an HGNC symbol: novel
    transcripts, lncRNAs, pseudogenes) are not grounded (all None) unless
    `keep_unmapped_ensembl`: an RNA-seq matrix has ~20k of them, which would be
    nodes named only by their CURIE.

    Other ids keep their own CURIE; the name is INDRA's where INDRA knows the
    namespace, and the CURIE otherwise (the IRI leads to the source's page for
    it). The type is INDRA's, else `label`, else DEFAULT_ID_LABEL.
    """
    if prefix == "ensembl":
        identifier = identifier.split(".")[0]  # drop the version: ENSG...141510.17
        hgnc_id = _ensembl_to_hgnc(identifier)
        if hgnc_id is not None:
            return (normalize_curie(f"hgnc:{hgnc_id}"), bio_ontology.get_type("HGNC", hgnc_id),
                    bio_ontology.get_name("HGNC", hgnc_id), get_bioregistry_iri("hgnc", hgnc_id))
        if not keep_unmapped_ensembl:
            return _NA
    curie = normalize_curie(f"{prefix}:{identifier}") or f"{prefix}:{identifier}"
    name = entity_type = None
    ns = get_ns_from_identifiers(prefix)
    if ns is not None:
        indra_id = ensure_prefix_if_needed(ns, identifier)
        name = bio_ontology.get_name(ns, indra_id)
        entity_type = bio_ontology.get_type(ns, indra_id) if name else None
    return (curie, entity_type or label or DEFAULT_BIOLINK_CATEGORY, name or curie,
            get_bioregistry_iri(prefix, identifier))
