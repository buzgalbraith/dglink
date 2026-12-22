"""
Extract knowledge graph information from tabular data files.

This module processes local structured tabular files (CSV, TSV, Excel),
grouped by a portal-specific iterator, to extract biomedical entities through
text grounding and construct a knowledge graph. Uses Gilda for entity
recognition and INDRA for ontology typing.
"""

from .constants import (
    MAX_TABULAR_FILE_SIZE_BYTES,
    REPORT_PATH,
    RESOURCE_PATH,
    GROUP_ENTITY_BIOLINK_PREDICATE,
    TFIDF_EDGE_ATTRIBUTE,
    TFIDF_SCOPED_EDGE_ATTRIBUTE,
    IDF_NODE_ATTRIBUTE,
    IDF_SCOPED_NODE_ATTRIBUTE,
    FILE_COUNT_EDGE_ATTRIBUTE,
    FILE_COUNT_NODE_ATTRIBUTE,
)
from .utils import write_graph
from .nodes import NodeSet
from .edges import EdgeSet
from .column_selectors import HeuristicSelector, LLMSelector, HierarchicalSelector
from .tabular_dataset import TabularDataset, GROUNDING_SUFFIXES
from .id_patterns import IdPatterns, build_id_patterns, DEFAULT_ID_SOURCES
from .omics_scope_classifiers import (
    GENE_ENTITY_TYPES,
    OMICS_SCOPE_EDGE_ATTRIBUTE,
    OmicsScopeClassifier,
    ScopeDecision,
)
from .timing import TIMER

from frictionless import Dialect, Schema, Resource, formats, Package
import pandas
from numpy import log2


from pathlib import Path
from collections import defaultdict
import csv
import logging
import tqdm
from typing import Iterator
import os
import re
import time


logger = logging.getLogger(__name__)


def _is_utf8(pth: Path, sample_size: int = 1_000_000) -> bool:
    """Check, on a best-effort basis, whether a file decodes cleanly as UTF-8.

    Frictionless's encoding auto-detection has a known false-positive on UTF-7
    for plain ASCII/UTF-8 files whose content contains runs of '+' (a UTF-7
    shift-sequence marker), e.g. genomic annotation columns like 'GERP++_RS'.
    Forcing UTF-8 for files that genuinely are UTF-8 avoids that misdetection
    without touching files that are actually encoded some other way (those
    still fall back to Frictionless's detector).
    """
    try:
        with open(pth, "rb") as f:
            f.read(sample_size).decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


def select_tabular_file_names(
    files, file_types, txt_exclude_terms=None, name_col="file_name"
):
    """Keep the rows of a polars file listing whose names look like tabular data.

    Parameters
    ----------
    files : polars.DataFrame
        File listing with a file name column.
    file_types : list of str
        Extensions to keep, e.g. ``[".tsv", ".csv", ".txt"]``.
    txt_exclude_terms : list of str, optional
        Name fragments (regexes), e.g. ``TXT_EXCLUDE_NAME_TERMS`` or a portal's
        extension of it; ``.txt`` files whose names contain any of them, ignoring
        case, are dropped (pipeline logs and QC output). Other extensions are never
        dropped by them.
    name_col : str
        Name of the file name column.

    Returns
    -------
    polars.DataFrame
        The kept rows.
    """
    import polars as pl

    name = pl.col(name_col)
    keep = name.str.contains(f"({'|'.join(re.escape(s) for s in file_types)})$")
    if txt_exclude_terms:
        exclude = f"(?i)({'|'.join(txt_exclude_terms)})"
        keep = keep & ~(name.str.ends_with(".txt") & name.str.contains(exclude))
    return files.filter(keep)


def _split_space_line(line: str) -> list[str]:
    """Split one line of a space delimited table (double quotes, runs of spaces)."""
    return next(csv.reader([line.rstrip("\r\n")], delimiter=" ", quotechar='"',
                           skipinitialspace=True), [])


# Cells of a space delimited table read as missing (R writes NA)
_MISSING_CELLS = {"", "NA", "NaN", "nan", "NULL"}
# A cell that is a plain number (no underscores or other text Python's int() accepts)
_NUMBER_RE = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")


def _space_cell(cell):
    """A cell of a space delimited table: None if missing, a number if numeric."""
    if cell is None or cell in _MISSING_CELLS:
        return None
    if _NUMBER_RE.fullmatch(cell):
        return int(cell) if cell.lstrip("+-").isdigit() else float(cell)
    return cell


def _read_space_table(pth: Path, encoding: str | None) -> pandas.DataFrame | None:
    """Read a space delimited ``.txt`` table, as R's ``write.table`` writes them.

    Leading ``#`` lines are skipped, as in :func:`_sniff_text_table` (the last one
    is the header when it has as many fields as the data, snpEff style). When
    the data rows have one field more than the header, the file has row names
    (R's default), and the first column is named ``row_name`` so that the
    header lines up with the data. As frictionless does for the other formats,
    missing cells (``NA`` ...) are read as None and numeric cells as numbers,
    so TabularDataset can drop the numeric columns (or keep them as id columns).
    Returns None when there is no header and data row.
    """
    with open(pth, encoding=encoding, errors="replace", newline="") as f:
        lines = [ln for ln in f if ln.strip()]
    lead = []
    while lines and lines[0].startswith("#"):
        lead.append(lines.pop(0))
    rows = [_split_space_line(ln) for ln in lines]
    if not rows:
        return None
    if lead and len(_split_space_line(lead[-1])) == len(rows[0]):
        header = _split_space_line(lead[-1])  # snpEff style: '#' header line
    else:
        header, rows = rows[0], rows[1:]
    if not rows:
        return None
    if len(rows[0]) == len(header) + 1:
        header = ["row_name"] + header
    width = len(header)
    # Repeated or empty names made unique (name, name.1, ...), as pandas does
    seen = defaultdict(int)
    for i, name in enumerate(header):
        name = name or f"field{i + 1}"
        header[i] = f"{name}.{seen[name]}" if seen[name] else name
        seen[name] += 1
    # Ragged rows are cut or padded to the header
    rows = [(r + [None] * width)[:width] for r in rows]
    rows = [[_space_cell(c) for c in r] for r in rows]
    return pandas.DataFrame(rows, columns=header, dtype=object)


def _sniff_text_table(pth: Path, encoding: str | None, max_lines: int = 200):
    """Find the delimiter, header row and leading comment rows of a ``.txt`` table.

    Tool outputs often open with ``#`` lines: featureCounts writes a
    ``# Program:...`` line above its header, and snpEff writes a comment line
    and then a header that itself starts with ``#`` (``#GeneName\\tGeneId...``).
    Sniffing only the first line reads such files as one column, so the
    delimiter is taken from the first line that is not a comment instead.

    Parameters
    ----------
    pth : Path
        The text file.
    encoding : str or None
        Encoding to read it with (None: the platform default).
    max_lines : int
        How many leading lines to look at.

    Returns
    -------
    tuple
        ``(fmt, dialect)``: ``fmt`` is "tsv", "csv", "space" (space delimited,
        as R's ``write.table`` writes; read with :func:`_read_space_table`) or
        None (not a delimited table that this can tell); ``dialect`` is a
        frictionless Dialect that skips the leading comment rows, or None when
        there are none (always None for "space").
    """
    lead = []  # leading comment lines, in file order
    first_data = None
    with open(pth, encoding=encoding, errors="replace") as f:
        for i, line in enumerate(f):
            if i >= max_lines:
                break
            if not line.strip():
                continue
            if line.startswith("#") and first_data is None:
                lead.append(line)
                continue
            first_data = line
            break
    if first_data is None:
        return None, None
    fmt = sep = None
    for s, name in (("\t", "tsv"), (",", "csv")):  # tab first: more specific
        if len(first_data.split(s)) > 1:
            fmt, sep = name, s
            break
    # Space delimited (R write.table): read by _read_space_table, which also handles
    # the header R writes without a field for the row names
    if fmt is None and len(_split_space_line(first_data)) > 1:
        return "space", None
    if not lead:
        return fmt, None
    n = len(lead)
    # snpEff style: the last comment line is the header (same number of fields as the data)
    if sep and len(lead[-1].split(sep)) == len(first_data.split(sep)):
        return fmt, Dialect(header_rows=[n], comment_rows=list(range(1, n)))
    # featureCounts style: the comments sit above an ordinary header row
    return fmt, Dialect(header_rows=[n + 1], comment_rows=list(range(1, n + 1)))


def _excel_first_nonblank_row(pth: Path, sheet, max_rows: int = 1000, _wb_cache: dict | None = None) -> int:
    """1-based number of an Excel sheet's first row with a non-empty cell.

    Frictionless takes row 1 as the header even when it is blank, which leaves
    every column unnamed (field1, field2, ...) for sheets whose table starts
    lower down. Returns 1 when row 1 has content, the sheet is empty, no
    non-empty row is found in the first `max_rows`, or the sheet cannot be read.

    Parameters
    ----------
    pth :
        Path to the .xlsx or .xls file.
    sheet :
        Sheet name, or 1-based sheet index (as frictionless ExcelControl takes it).
    max_rows :
        Rows to look at before giving up.
    _wb_cache :
        Optional dict to reuse one opened .xlsx workbook across a file's sheets.
    """
    def nonblank(cell):
        return cell is not None and str(cell).strip() != "" and str(cell) != "nan"

    try:
        if pth.suffix == ".xlsx":
            from openpyxl import load_workbook
            cache = _wb_cache if _wb_cache is not None else {}
            if "wb" not in cache:
                cache["wb"] = load_workbook(pth, read_only=True, data_only=True)
            wb = cache["wb"]
            ws = wb.worksheets[sheet - 1] if isinstance(sheet, int) else wb[sheet]
            rows = ws.iter_rows(max_row=max_rows, values_only=True)
        else:
            rows = pandas.read_excel(
                pth, header=None, nrows=max_rows,
                sheet_name=sheet - 1 if isinstance(sheet, int) else sheet,
            ).itertuples(index=False)
        for i, row in enumerate(rows, start=1):
            if any(nonblank(c) for c in row):
                return i
    except Exception:
        logger.debug(f"could not look for the header row of {pth} sheet {sheet}", exc_info=True)
    return 1


def get_frictionless_package(pth):
    """Load a tabular file into a Frictionless Package.

    Handles various file formats (CSV, TSV, Excel) with fallback strategies for
    problematic Excel files. Creates a Package with Resources that have schemas
    containing only string-type fields for text analysis.

    Parameters
    ----------
    pth : Path
        Path object pointing to the tabular file.

    Returns
    -------
    Package
        Frictionless Package containing one or more Resources (one per sheet
        for Excel).

    Notes
    -----
    For Excel files, attempts three strategies in order:
    1. Direct Package loading
    2. Loading each sheet as separate Resource
    3. Fallback to TSV format if Excel parsing fails

    Non-string columns are removed from schemas since entity grounding only
    operates on text data.
    """
    pac = Package()
    format = pth.suffix
    control_func = lambda x: None
    dialect_kw = {}  # set for .txt files with leading comment rows
    # utf-8 encoding is preferred but can also try to infer it directly
    encoding = "utf-8" if _is_utf8(pth) else None
    if pth.suffix in [".xlsx", ".xls"]:
        # Try to directly load as a package
        try:
            pac = Package(pth)
            control_func = lambda x: formats.ExcelControl(
                sheet=x.dialect.controls[0].sheet
            )
        # This fails for some excel sheets with weird formatting
        except:
            # Try to add each sheet of the file to the package as a resource
            try:
                if format == ".xlsx":
                    from openpyxl import load_workbook

                    col_names = load_workbook(pth, read_only=True).sheetnames
                else:
                    col_names = pandas.ExcelFile(pth).sheet_names
                # This check makes it type safe. I do not think should have any effect remove if does
                if not isinstance(col_names, list):
                    raise ValueError(f"col_names of type {type(col_names)} unexpected")

                # Name each resource after its sheet (as Package(pth) does): by default
                # they would all take the file's name and overwrite each other downstream
                used = set()
                for i, sheet in enumerate(col_names):
                    name = re.sub(r"[^a-z0-9._-]+", "-", str(sheet).lower()).strip("-")
                    if not name or name in used:
                        name = f"{name or 'sheet'}-{i}"
                    used.add(name)
                    pac.add_resource(
                        Resource(pth, name=name, control=formats.ExcelControl(sheet=sheet))
                    )
                control_func = lambda x: formats.ExcelControl(
                    sheet=x.dialect.controls[0].sheet
                )
            # If this fails, as a last ditch effort try loading the file as an excel file.
            except:
                pac.add_resource(Resource(pth, format="tsv"))
                format = ".tsv"
    elif pth.suffix == ".txt":
        # Delimiter from the first non-comment line; leading '#' rows skipped
        fmt, dialect = _sniff_text_table(pth, encoding)
        if fmt == "space":
            # frictionless_file_reader reads these with _read_space_table; as a
            # frictionless resource they are csv with a space delimiter
            fmt = "csv"
            dialect = Dialect(controls=[formats.CsvControl(
                delimiter=" ", quote_char='"', skip_initial_space=True)])
        extra = {"dialect": dialect} if dialect is not None else {}
        if fmt is not None:
            pac.add_resource(Resource(pth, format=fmt, encoding=encoding, **extra))
            format = f".{fmt}"
        # Fallback: let Frictionless auto-detect
        else:
            pac.add_resource(Resource(pth, encoding=encoding, **extra))
        if dialect is not None:
            dialect_kw = {"dialect": dialect}
    else:
        pac.add_resource(Resource(pth, encoding=encoding))
    wb_cache = {}  # one opened workbook shared by the file's sheets
    for res in pac.resources:
        control = control_func(res)
        res_dialect_kw = dialect_kw
        # Excel sheets whose table starts below blank rows: take the first
        # non-blank row as the header instead of the blank row 1
        if format in (".xlsx", ".xls") and control is not None:
            header_row = _excel_first_nonblank_row(pth, control.sheet, _wb_cache=wb_cache)
            if header_row > 1:
                dialect = Dialect(
                    header_rows=[header_row], skip_blank_rows=True,
                    controls=[formats.ExcelControl(sheet=control.sheet)],
                )
                res.dialect = dialect  # read_rows in frictionless_file_reader uses it
                res_dialect_kw = {"dialect": dialect}
                control = None
        raw_schema = Schema.describe(
            res.path, control=control, format=format, encoding=encoding,
            **res_dialect_kw,
        )
        to_drop = [field.name for field in raw_schema.fields if field.type != "string"]
        for x in to_drop:
            raw_schema.remove_field(x)
        res.schema = raw_schema
    if "wb" in wb_cache:
        wb_cache["wb"].close()  # read-only workbooks keep the file open
    return pac


def frictionless_file_reader(pth: str, max_size_bytes=MAX_TABULAR_FILE_SIZE_BYTES):
    """Read a local tabular file using the Frictionless framework.

    Parses various tabular formats (CSV, TSV, Excel) into a dictionary of
    pandas DataFrames, with one DataFrame per sheet for multi-sheet files.

    Parameters
    ----------
    pth :
        Path to the tabular file to read.
    max_size_bytes : int
        Maximum file size to process in bytes (default:
        MAX_TABULAR_FILE_SIZE_BYTES, 100MB).

    Returns
    -------
    dict
        Dictionary mapping sheet names to pandas DataFrames. If the file
        exceeds the size limit, returns {"all": "to_large"}, and if a sheet
        cannot be read, returns {"all": "unable_to_read"}.

    Notes
    -----
    Uses frictionless for robust parsing with fallback strategies for
    problematic Excel files. All sheets from multi-sheet files are returned
    separately.
    """
    # Issues with pull
    fp = Path(pth)
    file_size = os.path.getsize(fp)
    if file_size > max_size_bytes:
        logger.info("file to large to read")
        return {"all": "to_large"}
    # Space delimited .txt (R write.table): read directly, so that a header without
    # a row-name field still lines up with the data
    if fp.suffix == ".txt":
        encoding = "utf-8" if _is_utf8(fp) else None
        if _sniff_text_table(fp, encoding)[0] == "space":
            try:
                df = _read_space_table(fp, encoding)
            except Exception:
                return {"all": "unable_to_read"}
            return {} if df is None else {Resource(str(fp)).name: df}
    # Load file contents into frictionless package

    pack = get_frictionless_package(pth=fp)
    # Load frictionless package into dictionary of pandas data frames
    df_dict = {}
    from frictionless.resources import TableResource

    for res in pack.resources:
        # Type check to make things type safe remove is this cause issue
        if not isinstance(res, TableResource):
            continue
        try:
            df_dict[res.name] = pandas.DataFrame(res.read_rows())
        except:
            return {"all": "unable_to_read"}
    return df_dict


def extract_df_graph(
    table: TabularDataset,
    group_identifier,
    file_id,
    node_set: NodeSet,
    edge_set: EdgeSet,
    source: str | None = None,
    pascalify_types: bool = False,
) -> tuple[NodeSet, EdgeSet]:
    """Add the grounded entities of a table to a knowledge graph.

    Iterates through grounded entities and creates:
    - Nodes for each unique entity with ontology metadata (CURIE, type, name,
      IRI)
    - Edges connecting the group to each entity (e.g., "has_gene",
      "has_disease")

    Parameters
    ----------
    table :
        Table with grounded entity columns (entity, type, name, raw_text,
        etc.) for each of its `entity_columns`.
    group_identifier
        Group ID for edge creation.
    file_id
        File identifier for provenance tracking.
    node_set :
        Existing set of nodes to update.
    edge_set :
        Existing set of edges to update.
    source :
        what to label source as defaults to set(["tabular_data", "experimental_data"])
    pascalify_types :
        Not currently used.

    Returns
    -------
    node_set : NodeSet
        The updated node set.
    edge_set : EdgeSet
        The updated edge set.

    Notes
    -----
    Tracks provenance by storing raw text, column names, and file IDs in edge
    attributes. Edge types are dynamically created based on entity type
    (e.g., "has_protein"), unless the table uses Biolink entity types.

    If an omics scope classifier has labelled the table
    (``table.entity_omics_scope``), gene edges also get the column's scope in
    ``omics_scope:string[]`` (kept only if the edge set declares that
    attribute).
    """
    pascalify = lambda x: "".join(
        w.capitalize() for w in x.removeprefix("biolink:").split("_")
    )
    generate_edge_type = lambda x: (
        f"has_{x}" if not table.biolink_entity_types else GROUP_ENTITY_BIOLINK_PREDICATE
    )
    source = set(["tabular_data", "experimental_data"]) if source is None else set([source])
    entity_omics_scope = getattr(table, "entity_omics_scope", None) or {}
    # Each (entity, type, name, raw text, column, iri) combination only needs adding once:
    # nodes and edges union their string[] attributes, so repeated rows add nothing
    for col in table.entity_columns:
        cols = [f"{col}_{suffix}" for suffix in GROUNDING_SUFFIXES]
        sub = table.table[cols]
        sub = sub[sub[f"{col}_entity"].notna() & sub[f"{col}_type"].notna()]
        if sub.empty:
            continue
        sub = sub.drop_duplicates().map(lambda x: str(x).replace('"', "").replace("'", "")).drop_duplicates()
        omics_scope = entity_omics_scope.get(col)
        for entity, entity_type, entity_name, raw_text, column_name, iri in sub.itertuples(
            index=False, name=None
        ):
            node_set.update_nodes(new_node={
                "curie:ID": entity,
                ":LABEL": entity_type,
                "name": entity_name,
                "iri": iri,
                "source:string[]": source,
            })
            # Where/how an entity was found (file, raw text, column) is per-occurrence
            # provenance, so it lives on the group -> entity edge rather than the entity
            # node. Edges are single-portal, so after merging portals the file -> portal
            # mapping stays unambiguous (a shared node would conflate them).
            edge = {
                ":START_ID": group_identifier,
                ":END_ID": entity,
                ":TYPE": generate_edge_type(entity_type),
                "source:string[]": source,
                "raw_texts:string[]": raw_text,
                "columns:string[]": column_name,
                "file_id:string[]": file_id,
            }
            if omics_scope is not None and entity_type in GENE_ENTITY_TYPES:
                edge[OMICS_SCOPE_EDGE_ATTRIBUTE] = omics_scope.value
            edge_set.update_edges(edge)
    ## add table headers if they were grounded ## 
    for header_grounding in table.table_header_groundings:
        node_set.update_nodes(
            new_node={
                "curie:ID": header_grounding.get('curie'),
                ":LABEL": header_grounding.get('entity_type'),
                "name": header_grounding.get("name"),
                "iri": header_grounding.get("iri"),
                "source:string[]": source,
            }
        )
        edge_set.update_edges(
            {
                ":START_ID": group_identifier,
                ":END_ID": header_grounding.get('curie'),
                ":TYPE": generate_edge_type(header_grounding.get('entity_type')),
                "source:string[]": source,
                "raw_texts:string[]": header_grounding.get('raw_text'),
                "columns:string[]": header_grounding.get('column'),
                "file_id:string[]": file_id,
            }
        )

    return node_set, edge_set


def load_file(fp: str | Path, id_patterns: IdPatterns | None = None) -> list[TabularDataset | str]:
    """Read a tabular file into one TabularDataset per sheet.

    Parameters
    ----------
    fp :
        Local path to the file (CSV, TSV, Excel, delimited ``.txt``...).
    id_patterns :
        Id patterns to detect columns of database ids with (see
        dglink.core.id_patterns), or None for no id detection.

    Returns
    -------
    :
        For each sheet, a TabularDataset (whose ``reason`` says whether it can
        be grounded: "good", "unnamed_columns", "no_string_columns" or
        "no_columns_found"), or the reader's error string ("unable_to_read",
        "to_large") when the file could not be read.
    """
    fp:Path = fp if isinstance(fp, Path) else Path(fp)
    raw = frictionless_file_reader(fp)
    sheets_dict = []
    for sheet_name in raw:
        df = raw.get(sheet_name)
        ## in this case there is just an error
        if isinstance(df, str):
            sheets_dict.append(df)
        else:
            sheets_dict.append(
                TabularDataset(
                    fp,
                    sheet_name,
                    df,
                    id_patterns=id_patterns,
                )
            )
    return sheets_dict


def quality_check_groundings(qc_method: str, table: TabularDataset, **kwargs) -> None:
    if qc_method == "heuristic":
        selector = HeuristicSelector(**kwargs)
    elif qc_method == "llm_schema_match":
        selector = LLMSelector(**kwargs)
    elif qc_method in ("hierarchical_selector", "hierarchal_selector"):
        selector = HierarchicalSelector(**kwargs)
    else:
        raise ValueError(f"invalid QC method {qc_method}")
    # Id columns (TabularDataset.id_columns) are entity columns by construction, so
    # only the other columns go through the selector
    id_cols = [c for c in table.original_columns if c in table.id_columns]
    other_cols = [c for c in table.original_columns if c not in table.id_columns]
    selector.execute(table, verbose=True, columns=other_cols)
    table.entity_columns = list(table.entity_columns) + id_cols


def classify_column_omics_scopes(
        table: TabularDataset, file_id: str,
        omics_scope_classifier: OmicsScopeClassifier
) -> dict[str, ScopeDecision]:
    """Label the selected gene columns of a table with their omics scope.

    The classifier builds the columns' contexts (a portal classifier adds the
    portal and the file's assay metadata from its manifest), then sets
    ``table.entity_omics_scope``, which ``extract_df_graph`` writes onto gene
    edges.

    Parameters
    ----------
    table :
        The grounded table, after column selection.
    file_id :
        The id of the file the table came from.
    omics_scope_classifier :
        The omics scope classifier, typically the portal's.

    Returns
    -------
    :
        Column -> ScopeDecision for the gene columns.
    """
    contexts = omics_scope_classifier.contexts(table, file_id)
    return omics_scope_classifier.execute(table, contexts)


def _file_ids(item: dict) -> set:
    """The non-empty file ids of an edge."""
    return {f for f in (item.get("file_id:string[]") or ()) if f not in ("", None)}


def stored_count(item: dict, attribute: str) -> int | None:
    """A stored evidence count as an int, or None if unset.

    Fresh builds hold ints; a graph reloaded from TSV may hold ints, floats or
    strings, or "" for unset.
    """
    val = item.get(attribute, "")
    if val in ("", None):
        return None
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return None


def file_count(edge: dict) -> int:
    """The number of distinct files behind an edge.

    The stored ``FILE_COUNT_EDGE_ATTRIBUTE`` if set, else the size of its file id
    set. Prefer the stored count: after a write/reload the set holds at most 20 ids.
    """
    stored = stored_count(edge, FILE_COUNT_EDGE_ATTRIBUTE)
    return stored if stored is not None else len(_file_ids(edge))


def add_evidence_counts(node_set: NodeSet, edge_set: EdgeSet) -> tuple[NodeSet, EdgeSet]:
    """Record how many distinct source files back each edge and each entity.

    Edges with file ids get ``FILE_COUNT_EDGE_ATTRIBUTE`` = their number of distinct
    file ids. Each node that file-bearing edges point to gets
    ``FILE_COUNT_NODE_ATTRIBUTE`` = the number of distinct files over all of them
    (a file shared by two groups, e.g. a GDC clinical supplement, counts once).

    Call it while the full file id sets are in memory, i.e. before the graph is
    written and reloaded: ``write_edge_set`` keeps at most 20 ids per edge. A stored
    count is never lowered (the new value is max(stored, counted)), so calling it
    again, or on a reloaded checkpoint whose sets were truncated, keeps true counts.
    Edges without file ids, and nodes without file-bearing edges, are left as is.

    Parameters
    ----------
    node_set :
        Nodes; entity nodes get ``FILE_COUNT_NODE_ATTRIBUTE``.
    edge_set :
        Edges; file-bearing edges get ``FILE_COUNT_EDGE_ATTRIBUTE``.

    Returns
    -------
    :
        The updated node and edge sets.
    """
    node_files = defaultdict(set)
    node_floor = defaultdict(int)  # Largest single-edge count per node: a lower bound
    for edge in edge_set.edges.values():
        files = _file_ids(edge)
        if not files:
            continue
        stored = stored_count(edge, FILE_COUNT_EDGE_ATTRIBUTE) or 0
        edge[FILE_COUNT_EDGE_ATTRIBUTE] = max(stored, len(files))
        tail = edge[":END_ID"]
        node_files[tail] |= files
        node_floor[tail] = max(node_floor[tail], edge[FILE_COUNT_EDGE_ATTRIBUTE])
    for curie, files in node_files.items():
        node = node_set.nodes.get(curie)
        if node is None:
            continue
        stored = stored_count(node, FILE_COUNT_NODE_ATTRIBUTE) or 0
        node[FILE_COUNT_NODE_ATTRIBUTE] = max(stored, len(files), node_floor[curie])
    return node_set, edge_set


def add_edges_tf_idf(
    node_set: NodeSet, edge_set: EdgeSet, scoped: bool = False
) -> tuple[NodeSet, EdgeSet]:
    """Score experimental group -> entity edges by TF-IDF and their entities by IDF.

    Each group is a document and each entity a term. An edge's term count is
    the number of files the entity was found in (``file_count``: the stored
    ``FILE_COUNT_EDGE_ATTRIBUTE``, so not capped by the 20-item write limit), TF divides it by the group's total, and IDF is log2 of the number of groups
    over the number of groups linked to the entity. Experimental edges are
    ``biolink:related_to`` edges from tabular data.

    Parameters
    ----------
    node_set :
        Nodes; entity nodes get ``IDF_NODE_ATTRIBUTE`` (or the scoped one).
    edge_set :
        Edges; experimental edges get ``TFIDF_EDGE_ATTRIBUTE`` (or the scoped one).
    scoped :
        If True, only count the scoped subset: reported gene edges and
        unscoped (non-gene) edges, dropping targeted / genome-wide-only ones.

    Returns
    -------
    :
        The updated node and edge sets. Previous scores are cleared first.
    """

    def is_experimental(edge) -> bool:
        return ("tabular_data" in edge.get("source:string[]")
                and edge.get(":TYPE") == GROUP_ENTITY_BIOLINK_PREDICATE)

    def is_out_of_scope(edge) -> bool:
        scopes = {s for s in edge.get(OMICS_SCOPE_EDGE_ATTRIBUTE) if s not in ("", None)}
        return bool(scopes) and "reported" not in scopes

    def is_skipped(edge) -> bool:
        return not is_experimental(edge) or (scoped and is_out_of_scope(edge))

    edge_attr = TFIDF_SCOPED_EDGE_ATTRIBUTE if scoped else TFIDF_EDGE_ATTRIBUTE
    node_attr = IDF_SCOPED_NODE_ATTRIBUTE if scoped else IDF_NODE_ATTRIBUTE

    # Document length per group and document frequency per entity
    doc_len, doc_freq = defaultdict(int), defaultdict(int)
    for edge in edge_set.edges.values():
        if is_skipped(edge):
            continue
        doc_len[edge[":START_ID"]] += file_count(edge)
        doc_freq[edge[":END_ID"]] += 1

    # Clear previous scores, including on edges no longer counted
    for edge in edge_set.edges.values():
        edge[edge_attr] = ""
    for node in node_set.nodes.values():
        node[node_attr] = ""

    n_docs = len(doc_len)
    for edge in edge_set.edges.values():
        if is_skipped(edge):
            continue
        tail = edge[":END_ID"]
        idf = float(log2(n_docs / doc_freq[tail]))
        node = node_set.nodes.get(tail)
        if node is not None:
            node[node_attr] = idf
        if doc_len[edge[":START_ID"]]:
            edge[edge_attr] = file_count(edge) / doc_len[edge[":START_ID"]] * idf

    return node_set, edge_set


def get_tabular_data(
    group_identifiers: list,
    node_set: NodeSet,
    edge_set: EdgeSet,
    tabular_iterator: Iterator,
    write_reports: bool = True,
    quality_check_method: str|None = "heuristic",
    ground_table_headers:bool = True,
    omics_scope_classifier: OmicsScopeClassifier | None = None,
    checkpoint_path: str | None = RESOURCE_PATH,
    id_sources=DEFAULT_ID_SOURCES,
    **kwargs,
) -> list[pandas.DataFrame]:
    """Process tabular files from multiple groups and build a knowledge graph.

    Main orchestration function that reads the tabular files (CSV, TSV,
    Excel) that `tabular_iterator` yields for each group, extracts biomedical
    entities through text grounding with Gilda, and constructs a knowledge
    graph. Supports multi-sheet Excel files and various CSV/TSV dialects.

    Omics scope labelling (optional): with an `omics_scope_classifier`, each
    selected gene column is labelled reported / targeted / genome-wide after
    column selection, and the label is written to gene edges as
    ``omics_scope:string[]``. Pass the portal's classifier (e.g.
    ``NciProteomicCommonsOmicsScopeClassifier(fallback="count")``)
    so its assay rules and file metadata apply. Nothing is dropped; without a classifier,
    behaviour is unchanged.

    Parameters
    ----------
    group_identifiers :
        The groups (e.g. studies or cases) to process.
    node_set :
        The node set to add entities to.
    edge_set :
        The edge set to add group -> entity edges to.
    tabular_iterator :
        Yields (group identifier, file paths, file ids) per group.
    write_reports :
        If True, write the file and column reports to ``REPORT_PATH``.
    quality_check_method :
        The column selection method (``heuristic``, ``llm_schema_match`` or
        ``hierarchical_selector``).
    omics_scope_classifier :
        The omics scope classifier. If not given, no scopes are labelled.
    checkpoint_path :
        Directory the graph is checkpointed to after each group, or None for no
        checkpoints. Pass the caller's own graph directory: the default is the
        shared ``RESOURCE_PATH`` (the NF Data Portal graph, which
        ``assemble_nf_kg.py`` resumes from), so another portal's build left on the
        default overwrites that graph.
    id_sources :
        Bioregistry prefixes of database ids to look for in the tables (e.g.
        ["ensembl", "uniprot"]), or a dict of prefix -> Biolink label for the ids
        whose name INDRA does not know (e.g. {"ensembl": "biolink:Gene"}). Columns
        of such ids are grounded as CURIEs of their source instead of by text (see
        dglink.core.id_patterns). Default: DEFAULT_ID_SOURCES (ensembl, hgnc,
        chebi: the sources that resolve to text grounding's namespaces). Ensembl ids that do not map to an
        HGNC gene are left ungrounded; pass ``build_id_patterns(sources,
        keep_unmapped_ensembl=True)`` to keep them. None: no id detection.
    kwargs :
        Passed to the column selector.

    Returns
    -------
    :
        The file report and the column report.
    """
    logger.info(f"Adding tabular experimental data for {len(group_identifiers)} groups")
    # Compiled once for the whole run (and cached across runs with the same sources)
    id_patterns = build_id_patterns(id_sources)
    files_read = []
    cols_read = []
    quality_check_method = quality_check_method or 'heuristic'
    for group_identifier, file_paths, file_ids in tqdm.tqdm(
        tabular_iterator, total=len(group_identifiers)
    ):
        for fp, file_id in zip(file_paths, file_ids):
            t0 = time.perf_counter()
            sheets = load_file(fp, id_patterns=id_patterns)
            parse_s = time.perf_counter() - t0
            TIMER.record("tabular.parse", parse_s)
            try:
                TIMER.add("tabular.parse", files=1, bytes=os.path.getsize(fp))
            except OSError:
                TIMER.add("tabular.parse", files=1)
            for sheet in sheets:
                can_load = not isinstance(sheet, str)
                if can_load:
                    reason = sheet.reason
                    sheet_name = sheet.sheet_name
                else:
                    reason = sheet ## in default cases just returns unable_to_read
                    sheet_name = 'all'
                can_parse = reason == 'good'
                read_state = {
                    "group_identifier": group_identifier,
                    "fp": fp,
                    "can_load": can_load, ## can something from the file be loaded
                    "can_parse" : can_parse, ## can an actual table be parsed
                    "reason": reason, ## text reasoning for what happen during processing
                    "sheet": sheet_name,
                    'file_id' : file_id,
                    'parse_seconds' : round(parse_s, 4),
                    # Stage timings, left at 0 for the stages a sheet skips
                    'header_grounding_seconds': 0.0,
                    'grounding_seconds': 0.0,
                    'column_selection_seconds': 0.0,
                    'extract_seconds': 0.0,
                }
                if not can_load:
                    files_read.append(read_state)
                    continue
                ## ground table col names if desired even if table not fully parsed ##
                if ground_table_headers and sheet.reason != 'unnamed_columns':
                    t0 = time.perf_counter()
                    sheet.ground_table_headers(biolink_entity_types=True)
                    header_s = time.perf_counter() - t0
                    TIMER.record("tabular.header_grounding", header_s)
                    read_state["header_grounding_seconds"] = round(header_s, 4)
                if can_parse:
                    t0 = time.perf_counter()
                    sheet.ground_table(biolink_entity_types=True)
                    t1 = time.perf_counter()
                    # Quality check groundings and only select those that pass
                    quality_check_groundings(
                        qc_method=quality_check_method, table=sheet, **kwargs
                    )
                    t2 = time.perf_counter()
                    if omics_scope_classifier is None:
                        omics_scope_decisions = {}
                    else:
                        omics_scope_decisions = classify_column_omics_scopes(sheet, file_id, omics_scope_classifier)
                    t_scope = time.perf_counter()
                    TIMER.record("tabular.grounding", t1 - t0)
                    TIMER.record("tabular.column_selection", t2 - t1)
                    if omics_scope_classifier is not None:
                        TIMER.record("tabular.omics_scope", t_scope - t2)
                    read_state["grounding_seconds"] = round(t1 - t0, 4)
                    read_state["column_selection_seconds"] = round(t2 - t1, 4)
                t0 = time.perf_counter()
                node_set, edge_set = extract_df_graph(
                    sheet,
                    group_identifier,
                    file_id,
                    node_set=node_set,
                    edge_set=edge_set,
                )
                extract_s = time.perf_counter() - t0
                TIMER.record("tabular.extract", extract_s)
                read_state["extract_seconds"] = round(extract_s, 4)

                files_read.append(read_state)
                for col in sheet.entity_columns:
                    col_row = {
                        "group_identifier": group_identifier,
                        "file_id": file_id,
                        "file_path": fp,
                        "sheet": read_state["sheet"],
                        "col": col,
                        "id_source": sheet.id_columns.get(col),
                    }
                    if omics_scope_classifier is not None:
                        d = omics_scope_decisions.get(col)
                        col_row["omics_scope"] = (d.scope.value if d
                                                    else None)
                        col_row["omics_scope_method"] = (d.method if d
                                                            else None)
                        col_row["omics_scope_reason"] = (d.reason if d
                                                            else None)
                    cols_read.append(col_row)
        # Evidence counts before every checkpoint, so a run resumed from one keeps
        # true counts rather than recounting the 20 file ids written per edge
        with TIMER.stage("tabular.evidence_counts"):
            node_set, edge_set = add_evidence_counts(node_set=node_set, edge_set=edge_set)
        # Checkpoint the graph after each group (timed separately: it's I/O, not processing)
        if checkpoint_path is not None:
            with TIMER.stage("tabular.checkpoint_write"):
                write_graph(node_set=node_set, edge_set=edge_set,
                            resource_path=checkpoint_path)

    # Evidence counts (already set at each checkpoint; repeated so a run with no groups
    # still has them); TF-IDF below reads them
    node_set, edge_set = add_evidence_counts(node_set=node_set, edge_set=edge_set)
    # Score experimental edges by TF-IDF (and over the scoped subset if classified)
    node_set, edge_set = add_edges_tf_idf(node_set=node_set, edge_set=edge_set)
    if omics_scope_classifier is not None:
        node_set, edge_set = add_edges_tf_idf(node_set=node_set, edge_set=edge_set, scoped=True)

    files_df = pandas.DataFrame(data=files_read)
    cols_df = pandas.DataFrame(data=cols_read)
    if write_reports:
        os.makedirs(REPORT_PATH, exist_ok=True)
        files_df.to_csv(
            os.path.join(REPORT_PATH, "file_report.tsv"), sep="\t", index=False
        )
        cols_df.to_csv(
            os.path.join(REPORT_PATH, "col_report.tsv"), sep="\t", index=False
        )

    return [files_df, cols_df]