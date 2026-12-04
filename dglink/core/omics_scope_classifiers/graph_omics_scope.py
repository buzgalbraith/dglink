"""
Classify the omics scope of an already assembled graph.

The extraction pipeline labels columns as it goes; this module labels a graph
that was built without omics scopes (or re-labels it with another
classifier). It
rebuilds one ScopeContext per (group, file) from the graph's tabular
group -> gene edges plus portal file metadata, classifies each file, and
writes the scopes onto the edges.

A graph may hold several portals (e.g. a merged NCI graph): each file is
classified by its own portal's classifier (``PortalDispatchClassifier``).

Approximations, since an assembled graph keeps no table contents:
  * one context per file (all of a file's gene columns together);
  * headers are the column names on the file's edges and sample values come
    from the edges' raw texts;
  * ``file_id:string[]`` is truncated to 20 files per edge at write time, so
    an edge seen in more files is labelled from the first 20 only.
"""
from collections.abc import Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

from .assay_metadata_classifier import AssayMetadataClassifier, FileAssay
from .llm_scope_classifier import LLMScopeClassifier
from .omics_scope_classifier import OmicsScopeClassifier
from .scope import OMICS_SCOPE_EDGE_ATTRIBUTE, Scope, ScopeContext, ScopeDecision

GENE_CURIE_RE = r"^(hgnc|uniprot):"
EDGE_KEY = [":START_ID", ":END_ID", ":TYPE"]
_TIERS = [s.value for s in Scope]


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


class PortalDispatchClassifier(OmicsScopeClassifier):
    """Classify each context with its own portal's classifier.

    For graphs that hold several portals: a context goes to the classifier
    whose ``portal`` matches ``ctx.portal``, so each portal keeps its own
    rules and manifest. Contexts from a portal without a classifier go to
    `fallback`.
    """

    name = "portal_dispatch"

    def __init__(self, classifiers: Iterable[AssayMetadataClassifier],
                 fallback: OmicsScopeClassifier) -> None:
        """Initialize the dispatcher.

        Parameters
        ----------
        classifiers :
            One classifier per portal. Pass them the same `fallback` so an
            LLM fallback shares its call budget and cache across portals.
        fallback :
            The classifier for contexts from other portals; also what
            ``find_llm`` searches.
        """
        self.classifiers = {}
        for c in classifiers:
            if c.portal in self.classifiers:
                raise ValueError(f"Two classifiers for portal {c.portal!r}")
            self.classifiers[c.portal] = c
        self.fallback = fallback

    @property
    def file_assays(self) -> dict[str, FileAssay]:
        """Return the file metadata of every portal, by bare file id."""
        out = {}
        for c in self.classifiers.values():
            out.update(c.file_assays)
        return out

    def classify(self, ctx: ScopeContext) -> ScopeDecision:
        c = self.classifiers.get(ctx.portal)
        return (c if c is not None else self.fallback).classify(ctx)


def load_tabular_gene_edges(graph_dir: Path | str) -> pd.DataFrame:
    """Load a graph's tabular group -> gene edges, one row per (edge, file).

    Parameters
    ----------
    graph_dir :
        The graph directory, holding ``edges.tsv``.

    Returns
    -------
    :
        The edges with ``f`` (the file id as written), ``fid`` (without the
        portal prefix) and ``portal`` (the group's CURIE prefix without
        ``nci``, e.g. ``gdc``) added.
    """
    e = pd.read_csv(
        Path(graph_dir) / "edges.tsv", sep="\t", dtype=str, low_memory=False,
        usecols=[*EDGE_KEY, "source:string[]", "file_id:string[]",
                 "columns:string[]", "raw_texts:string[]"],
    )
    tab = e["source:string[]"].fillna("").str.contains("tabular")
    g = e[tab & e[":END_ID"].str.match(GENE_CURIE_RE, na=False)].copy()
    g["f"] = g["file_id:string[]"].fillna("").str.split(";")
    x = g.explode("f").reset_index(drop=True)
    x = x[x.f != ""].reset_index(drop=True)
    x["portal"] = x[":START_ID"].str.split(":").str[0].str.removeprefix("nci")
    x["fid"] = x.f.str.split(":", n=1).str[-1]
    return x


def build_file_contexts(x: pd.DataFrame,
                        file_assays: Mapping[str, FileAssay]) -> pd.DataFrame:
    """Build a ScopeContext for each (group, file) of a graph's gene edges.

    Parameters
    ----------
    x :
        The gene edges from ``load_tabular_gene_edges``.
    file_assays :
        Bare file id (``fid``) -> FileAssay, as portal manifests give it.

    Returns
    -------
    :
        One row per (group, file), with its ScopeContext in ``ctx``.
    """
    assay = {f: m.assay for f, m in file_assays.items() if m.assay}
    names = {f: m.file_name for f, m in file_assays.items()}
    akey = x.fid.map(lambda f: repr(sorted(assay[f].items()))
                     if f in assay else None)
    x = x.assign(_akey=akey)
    unit = (x.dropna(subset=["_akey"])
            .groupby([":START_ID", "_akey"])[":END_ID"].nunique())
    rows = []
    for (group, f), d in x.groupby([":START_ID", "f"], sort=False):
        fid, portal = d.fid.iat[0], d.portal.iat[0]
        k = d._akey.iat[0] if isinstance(d._akey.iat[0], str) else None
        headers = (d["columns:string[]"].fillna("").str.split(";")
                   .explode().value_counts().index[:40])
        samples = (d["raw_texts:string[]"].dropna().str.split(";").str[0]
                   .drop_duplicates())
        rows.append({
            "group": group, "file": f, "portal": portal,
            "file_name": names.get(fid),
            "ctx": ScopeContext(
                column="+".join(sorted(set(headers[:3]))) or "unknown",
                n_genes=int(d[":END_ID"].nunique()),
                file_name=names.get(fid),
                portal=portal,
                assay=assay.get(fid),
                unit_n_genes=(int(unit[(group, k)]) if k is not None
                              else None),
                headers=tuple(h for h in headers if h),
                sample_values=tuple(samples.sample(min(10, len(samples)),
                                                   random_state=0)),
            ),
        })
    return pd.DataFrame(rows)


def classify_files(files: pd.DataFrame, classifier: OmicsScopeClassifier,
                   name: str = "omics_scope",
                   llm_workers: int = 8) -> pd.DataFrame:
    """Classify each file's context.

    If the classifier contains an LLM, its cache is first warmed with one call
    per distinct cache key, in parallel.

    Parameters
    ----------
    files :
        The contexts from ``build_file_contexts``.
    classifier :
        The omics scope classifier.
    name :
        The prefix of the added columns.
    llm_workers :
        The number of parallel LLM calls.

    Returns
    -------
    :
        A copy of `files` with ``<name>``, ``<name>_method`` and
        ``<name>_reason`` added, and ``<name>_llm_probs`` if the classifier
        contains an LLM.
    """
    llm = find_llm(classifier)
    if llm is not None and llm_workers > 1:
        reps = {llm.cache_key(c): c for c in files.ctx}
        with ThreadPoolExecutor(llm_workers) as ex:
            list(ex.map(classifier.classify, reps.values()))
    decisions = files.ctx.map(classifier.classify)
    files = files.copy()
    files[name] = decisions.map(lambda d: d.scope.value)
    files[f"{name}_method"] = decisions.map(lambda d: d.method)
    files[f"{name}_reason"] = decisions.map(lambda d: d.reason)
    if llm is not None:
        files[f"{name}_llm_probs"] = decisions.map(
            lambda d: d.extra.get("llm"))
    return files


def edge_scopes(x: pd.DataFrame, files: pd.DataFrame,
                name: str = "omics_scope") -> dict[tuple, frozenset]:
    """Map each (start, end, type) gene edge to the set of its files' scopes.

    Parameters
    ----------
    x :
        The gene edges from ``load_tabular_gene_edges``.
    files :
        The classified files from ``classify_files``.
    name :
        The column holding each file's scope.

    Returns
    -------
    :
        (start, end, type) -> the scope values of the edge's files.
    """
    m = x.merge(files[["group", "file", name]], left_on=[":START_ID", "f"],
                right_on=["group", "file"], how="left")
    m = m.dropna(subset=[name])
    return {k: frozenset(v) for k, v in m.groupby(EDGE_KEY)[name]}


def most_specific_value(scopes) -> str | None:
    """Return the most specific of several scope values, or None.

    Reported is more specific than targeted, which is more specific than
    genome-wide.
    """
    vals = [s for s in scopes if s in _TIERS]
    return min(vals, key=_TIERS.index) if vals else None


def _format_set(values) -> str:
    """Format a string[] cell as EdgeSet.write_edge_set does.

    The values are sorted, joined by ``;`` and quoted.
    """
    joined = ";".join(sorted(values, key=str))
    return f'"{joined}"' if joined else ""


def annotate_edges_file(src: Path | str, dst: Path | str,
                        scopes: Mapping[tuple, frozenset],
                        attribute: str = OMICS_SCOPE_EDGE_ATTRIBUTE
                        ) -> dict[str, int]:
    """Copy an edges.tsv, setting `attribute` on the edges in `scopes`.

    Streams line by line and leaves every other cell byte-for-byte unchanged.
    The column is appended if missing; an existing column is overwritten for
    the edges in `scopes` and kept as-is for the rest.

    Rows with more fields than the header (a cell containing a literal tab)
    are malformed: the new column's position is ambiguous there, so they are
    copied unchanged and not annotated.

    Parameters
    ----------
    src :
        The input edges.tsv.
    dst :
        The output edges.tsv, which must differ from `src`.
    scopes :
        (start, end, type) -> the edge's scope values.
    attribute :
        The edge attribute to set.

    Returns
    -------
    :
        Counts of ``edges``, ``annotated`` edges, ``malformed`` rows and
        ``skipped`` (malformed rows that had a scope).
    """
    src, dst = Path(src), Path(dst)
    if src.resolve() == dst.resolve():
        raise ValueError("Refusing to overwrite the input edges file; write "
                         "to another directory")
    counts = {"edges": 0, "annotated": 0, "malformed": 0, "skipped": 0}
    with open(src) as fin, open(dst, "w") as fout:
        header = fin.readline().rstrip("\n").split("\t")
        n_in = len(header)
        key_idx = [header.index(k) for k in EDGE_KEY]
        if attribute in header:
            a_idx = header.index(attribute)
        else:
            header.append(attribute)
            a_idx = len(header) - 1
        fout.write("\t".join(header) + "\n")
        for line in fin:
            cells = line.rstrip("\n").split("\t")
            counts["edges"] += 1
            s = scopes.get(tuple(cells[i] for i in key_idx))
            if len(cells) > n_in:
                counts["malformed"] += 1
                counts["skipped"] += bool(s)
                fout.write(line if line.endswith("\n") else line + "\n")
                continue
            cells += [""] * (len(header) - len(cells))
            if s:
                cells[a_idx] = _format_set(s)
                counts["annotated"] += 1
            fout.write("\t".join(cells) + "\n")
    return counts
