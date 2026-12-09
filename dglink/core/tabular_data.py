"""
Extract knowledge graph information from tabular data files.

This module processes local structured tabular files (CSV, TSV, Excel),
grouped by a portal-specific iterator, to extract biomedical entities through
text grounding and construct a knowledge graph. Uses Gilda for entity
recognition and INDRA for ontology typing.
"""

from .constants import (
    REPORT_PATH,
    GROUP_ENTITY_BIOLINK_PREDICATE,
)
from .utils import write_graph
from .nodes import NodeSet
from .edges import EdgeSet
from .column_selectors import HeuristicSelector, LLMSelector, HierarchicalSelector
from .tabular_dataset import TabularDataset
from .timing import TIMER

from frictionless import Dialect, Schema, Resource, formats, Package
import pandas


from pathlib import Path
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
        ``(fmt, dialect)``: ``fmt`` is "tsv", "csv" or None (not a delimited
        table that this can tell); ``dialect`` is a frictionless Dialect that
        skips the leading comment rows, or None when there are none.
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
    if not lead:
        return fmt, None
    n = len(lead)
    # snpEff style: the last comment line is the header (same number of fields as the data)
    if sep and len(lead[-1].split(sep)) == len(first_data.split(sep)):
        return fmt, Dialect(header_rows=[n], comment_rows=list(range(1, n)))
    # featureCounts style: the comments sit above an ordinary header row
    return fmt, Dialect(header_rows=[n + 1], comment_rows=list(range(1, n + 1)))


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
    for res in pac.resources:
        raw_schema = Schema.describe(
            res.path, control=control_func(res), format=format, encoding=encoding,
            **dialect_kw,
        )
        to_drop = [field.name for field in raw_schema.fields if field.type != "string"]
        for x in to_drop:
            raw_schema.remove_field(x)
        res.schema = raw_schema
    return pac


def frictionless_file_reader(pth: str, max_size_bytes=100 * 1024 * 1024):
    """Read a local tabular file using the Frictionless framework.

    Parses various tabular formats (CSV, TSV, Excel) into a dictionary of
    pandas DataFrames, with one DataFrame per sheet for multi-sheet files.

    Parameters
    ----------
    pth :
        Path to the tabular file to read.
    max_size_bytes : int
        Maximum file size to process in bytes (default: 100MB).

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
    """
    pascalify = lambda x: "".join(
        w.capitalize() for w in x.removeprefix("biolink:").split("_")
    )
    generate_edge_type = lambda x: (
        f"has_{x}" if not table.biolink_entity_types else GROUP_ENTITY_BIOLINK_PREDICATE
    )
    source = set(["tabular_data", "experimental_data"])
    for _, row in table.table.iterrows():
        for col in table.entity_columns:
            entity = row[f"{col}_entity"]
            entity_type = row[f"{col}_type"]
            if (not pandas.isna(entity)) & (not pandas.isna(entity_type)):
                entity = str(row[f"{col}_entity"]).replace('"', "").replace("'", "")
                entity_type = str(row[f"{col}_type"]).replace('"', "").replace("'", "")
                entity_name = str(row[f"{col}_name"]).replace('"', "").replace("'", "")
                raw_text = str(row[f"{col}_raw_text"]).replace('"', "").replace("'", "")
                column_name = (
                    str(row[f"{col}_column_name"]).replace('"', "").replace("'", "")
                )
                iri = str(row[f"{col}_iri"]).replace('"', "").replace("'", "")
                node_attributes = {
                    "curie:ID": entity,
                    ":LABEL": entity_type,
                    "name": entity_name,
                    "iri": iri,
                    "source:string[]": source,
                }
                node_set.update_nodes(new_node=node_attributes)
                # Where/how an entity was found (file, raw text, column) is per-occurrence
                # provenance, so it lives on the group -> entity edge rather than the entity
                # node. Edges are single-portal, so after merging portals the file -> portal
                # mapping stays unambiguous (a shared node would conflate them).
                edge_set.update_edges(
                    {
                        ":START_ID": group_identifier,
                        ":END_ID": entity,
                        ":TYPE": generate_edge_type(entity_type),
                        "source:string[]": source,
                        "raw_texts:string[]": raw_text,
                        "columns:string[]": column_name,
                        "file_id:string[]": file_id,
                    }
                )
    return node_set, edge_set


def get_dtype_counts(df: pandas.DataFrame) -> pandas.DataFrame:
    """Return the count of each data type in each column of a data frame."""
    records = {}
    for col in df.columns:
        string_count = df[col].apply(lambda x: isinstance(x, str)).sum()
        missing_count = df[col].isna().sum()
        records[col] = {
            "string": string_count,
            "missing": missing_count,
            "other": len(df) - string_count - missing_count,
        }
    return pandas.DataFrame(records).T


def check_df_readable(df, max_unnamed=2):
    """Validate that a DataFrame was parsed correctly and can be processed.

    Checks for parsing issues like excessive unnamed columns and filters to
    only the mostly string-valued columns suitable for entity grounding.

    Parameters
    ----------
    df : pandas.DataFrame | str
        DataFrame to validate, or the error string returned by the reader.
    max_unnamed : int
        Maximum number of "Unnamed" columns allowed (default: 2).

    Returns
    -------
    reason : str
        "good" if the DataFrame is valid for processing, "look_into" if
        not, or the reader's error string.
    df : pandas.DataFrame | None
        The DataFrame with only its mostly string-valued columns, or None if
        validation fails.

    Notes
    -----
    DataFrames with no columns or too many unnamed columns are considered
    unreadable, indicating parsing errors or improperly formatted source
    files.
    """
    # Check for error in reading
    if type(df) == str:
        return df, None
    if len(df.columns) < 1:
        return "look_into", df
    unnamed_count = sum(df.columns.str.contains("Unnamed", case=False))
    can_read = False
    if unnamed_count > max_unnamed:
        df = None
    else:
        type_counts = get_dtype_counts(df)
        # Remove columns that have more columns that are neither string nor missing then columns that are string valued
        good_cols = type_counts[
            (type_counts["string"] > type_counts["other"])
        ].index.tolist()
        df = df[good_cols]
        # Older method returns string column and any mixed data type column, was to permissive #
        # df = df.select_dtypes(include=["object", "string"])
        can_read = True
    return "good" if can_read else "look_into", df


def load_file(group_identifier: str, fp: str):
    """Load a tabular file and validate readability of all sheets.

    Parses with the frictionless framework, and validates each sheet (for
    multi-sheet files like Excel) for entity grounding.

    Parameters
    ----------
    group_identifier :
        Identifier for the group of files (project_id in the NF data portal
        and case_id in GDC).
    fp :
        Local path to the file.

    Returns
    -------
    dfs : list
        One DataFrame per sheet, or None if the sheet is unreadable.
    read_states : list[dict]
        One status dict per sheet, with keys group_identifier, fp, can_read,
        reason and sheet.

    Notes
    -----
    Handles files that are too large or cannot be parsed gracefully, by
    returning a None DataFrame and a status dict with the failure reason.
    """
    df_dict = frictionless_file_reader(fp)
    dfs = []
    read_states = []
    for sheet in df_dict:
        df = df_dict[sheet]
        # Determine if the file was read in correctly
        reason, df = check_df_readable(df)
        # Adding to a list of what files can actually be read
        read_states.append(
            {
                "group_identifier": group_identifier,
                "fp": fp,
                "can_read": reason == "good",
                "reason": reason,
                "sheet": sheet,
            }
        )
        dfs.append(df)
    return dfs, read_states


def quality_check_groundings(qc_method: str, table: TabularDataset, **kwargs) -> None:
    if qc_method == "heuristic":
        selector = HeuristicSelector(**kwargs)
    elif qc_method == "llm_schema_match":
        selector = LLMSelector(**kwargs)
    elif qc_method in ("hierarchical_selector", "hierarchal_selector"):
        selector = HierarchicalSelector(**kwargs)
    else:
        raise ValueError(f"invalid QC method {qc_method}")
    selector.execute(table, verbose=True)


def get_tabular_data(
    group_identifiers: list,
    node_set: NodeSet,
    edge_set: EdgeSet,
    tabular_iterator: Iterator,
    write_reports: bool = True,
    quality_check_method: str|None = "heuristic",
    **kwargs,
) -> list[pandas.DataFrame]:
    """Process tabular files from multiple groups and build a knowledge graph.

    Main orchestration function that reads the tabular files (CSV, TSV,
    Excel) that `tabular_iterator` yields for each group, extracts biomedical
    entities through text grounding with Gilda, and constructs a knowledge
    graph. Supports multi-sheet Excel files and various CSV/TSV dialects.
    """
    logger.info(f"Adding tabular experimental data for {len(group_identifiers)} groups")
    files_read = []
    cols_read = []
    quality_check_method = quality_check_method or 'heuristic'
    for group_identifier, file_paths, file_ids in tqdm.tqdm(
        tabular_iterator, total=len(group_identifiers)
    ):
        for fp, file_id in zip(file_paths, file_ids):
            t0 = time.perf_counter()
            dfs, read_states = load_file(group_identifier=group_identifier, fp=fp)
            parse_s = time.perf_counter() - t0
            TIMER.record("tabular.parse", parse_s)
            try:
                TIMER.add("tabular.parse", files=1, bytes=os.path.getsize(fp))
            except OSError:
                TIMER.add("tabular.parse", files=1)
            for df, read_state in zip(dfs, read_states):
                read_state["file_id"] = file_id
                read_state["parse_seconds"] = round(parse_s, 4)
                files_read.append(read_state)
                if df is not None:
                    tabular_dataset = TabularDataset(
                        dataset_path=Path(fp),
                        sheet_name=read_state.get("sheet"),
                        table=df,
                    )
                    # Try to ground everything in the dataframe
                    t0 = time.perf_counter()
                    tabular_dataset.ground_table(biolink_entity_types=True)
                    t1 = time.perf_counter()
                    # Quality check groundings and only select those that pass
                    quality_check_groundings(
                        qc_method=quality_check_method, table=tabular_dataset, **kwargs
                    )
                    t2 = time.perf_counter()
                    node_set, edge_set = extract_df_graph(
                        tabular_dataset,
                        group_identifier,
                        file_id,
                        node_set=node_set,
                        edge_set=edge_set,
                    )
                    t3 = time.perf_counter()
                    TIMER.record("tabular.grounding", t1 - t0)
                    TIMER.record("tabular.column_selection", t2 - t1)
                    TIMER.record("tabular.extract", t3 - t2)
                    read_state["grounding_seconds"] = round(t1 - t0, 4)
                    read_state["column_selection_seconds"] = round(t2 - t1, 4)
                    read_state["extract_seconds"] = round(t3 - t2, 4)
                    for col in tabular_dataset.entity_columns:
                        cols_read.append(
                            {
                                "group_identifier": group_identifier,
                                "file_id": file_id,
                                "file_path": fp,
                                "sheet": read_state["sheet"],
                                "col": col,
                            }
                        )
        # Checkpoint the graph after each group (timed separately: it's I/O, not processing)
        with TIMER.stage("tabular.checkpoint_write"):
            write_graph(node_set=node_set, edge_set=edge_set)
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
