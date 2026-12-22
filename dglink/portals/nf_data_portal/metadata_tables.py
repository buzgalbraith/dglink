"""Add the entities in each project's Synapse metadata tables to the graph."""

from .constants import syn, NF_DATA_PORTAL_CACHE_DIR
from dglink.core.constants import RESOURCE_PATH, MAX_TABULAR_FILE_SIZE_BYTES
from dglink.core.tabular_data import (
    TabularDataset,
    quality_check_groundings,
    extract_df_graph,
)
from dglink import write_graph, NodeSet, EdgeSet

from synapseclient.models.table import Table

import pandas
import tqdm
import logging
import os

logger = logging.getLogger(__name__)

METADATA_TABLES_SOURCE = "metadata_tables"
# Where each table's CSV was saved, with the same columns as tabular_file_paths.tsv.
# Kept apart from that file so the tabular stage does not read the tables again.
METADATA_TABLE_PATHS = os.path.join(NF_DATA_PORTAL_CACHE_DIR, "metadata_table_paths.tsv")
METADATA_TABLE_PATH_COLUMNS = ["project_syn_id", "file_syn_id", "file_name", "file_path"]
# Tables not grounded. syn16780891 (syn11672851 "SMILES to Internal ID", 312,991 rows of
# SMILES): the 2026-12-17 full build crashed the machine while grounding it (~12 GB RSS).
SKIP_METADATA_TABLES = {"syn16780891"}


def load_metadata_table(
    table_id: str, max_size_bytes: int = MAX_TABULAR_FILE_SIZE_BYTES,
) -> tuple[pandas.DataFrame | None, str]:
    """Download a Synapse table as CSV and read it, unless the CSV is too large.

    The CSV is saved in the Synapse cache, so a table already downloaded is not
    downloaded again. The table is measured as its CSV, so it is held to the same
    size limit as the portal's tabular files. Every cell is read as text, as the
    grounding works on text. Returns the table, or None if the CSV is over
    `max_size_bytes`, and the CSV's path.
    """
    # A folder per table in the Synapse cache: a stable path, and a table already
    # downloaded there is not downloaded again
    download_dir = os.path.join(syn.cache.cache_root_dir, "metadata_tables", table_id)
    csv_path = Table.query(
        query=f"select * from {table_id}",
        include_row_id_and_row_version=False,
        download_location=download_dir,  # without it a DataFrame is returned, not a path
        synapse_client=syn,
    )
    assert isinstance(csv_path, str)
    size = os.path.getsize(csv_path)
    if size > max_size_bytes:
        logger.warning(
            f"Skipping table {table_id}: {size / 1024 / 1024:.1f} MB is over the "
            f"{max_size_bytes / 1024 / 1024:.0f} MB limit"
        )
        return None, csv_path
    # The quote and escape characters Table.query writes the CSV with
    return pandas.read_csv(csv_path, dtype=str, quotechar='"', escapechar="\\"), csv_path


def record_table_path(
    project_id: str, table_id: str, table_name: str, csv_path: str,
    manifest_path: str = METADATA_TABLE_PATHS,
) -> None:
    """Add or replace the table's row in the metadata table manifest."""
    row = pandas.DataFrame(
        [[project_id, table_id, table_name, csv_path]], columns=METADATA_TABLE_PATH_COLUMNS
    )
    if os.path.exists(manifest_path):
        manifest = pandas.read_csv(manifest_path, sep="\t", dtype=str)
        manifest = manifest[manifest["file_syn_id"] != table_id]
        row = pandas.concat([manifest, row], ignore_index=True)
    row.to_csv(manifest_path, sep="\t", index=False)


def get_project_metadata_tables(
    project_id: str, node_set: NodeSet, edge_set: EdgeSet,
) -> tuple[NodeSet, EdgeSet]:
    """Ground every Synapse table in a project and link its entities to the project.

    Each table is grounded, column-selected with the heuristic selector and added
    with the table's syn ID as the file ID. A table that is over the size limit or
    fails is logged and skipped, so the project's other tables are still read.
    """
    for child in syn.getChildren(parent=project_id, includeTypes=["table"]):
        table_id = child.get("id")
        table_name = child.get("name", table_id)
        if table_id in SKIP_METADATA_TABLES:
            logger.warning(f"Project {project_id}: skipping table {table_id} ({table_name}), in SKIP_METADATA_TABLES")
            continue
        try:
            df, csv_path = load_metadata_table(table_id)
            # Recorded even when too large to ground, so searches of the cache can name it
            record_table_path(project_id, table_id, table_name, csv_path)
            if df is None:
                continue
            logger.info(
                f"Project {project_id}: loaded table {table_id} ({table_name}), "
                f"{len(df)} rows x {len(df.columns)} columns"
            )
            tabular_dataset = TabularDataset(
                dataset_path=f"{table_id}/{table_name}",
                sheet_name=table_name,
                table=df,
            )
            tabular_dataset.ground_table(biolink_entity_types=True)
            quality_check_groundings(qc_method="heuristic", table=tabular_dataset)
            node_set, edge_set = extract_df_graph(
                tabular_dataset,
                project_id,
                table_id,
                node_set=node_set,
                edge_set=edge_set,
                source=METADATA_TABLES_SOURCE,
            )
            logger.info(
                f"Project {project_id}: added table {table_id}, entity columns "
                f"{list(tabular_dataset.entity_columns)}"
            )
        except Exception as e:
            logger.warning(
                f"Project {project_id}: metadata table {table_id} could not be processed, {e}"
            )
    return node_set, edge_set


def get_metadata_tables(
    project_ids: list,
    node_set: NodeSet,
    edge_set: EdgeSet,
    write_set: bool = False,
) -> tuple[NodeSet, EdgeSet]:
    """Add the entities in the metadata tables of each project to the graph."""
    logger.info("Getting project metadata tables.")
    for project_id in tqdm.tqdm(project_ids):
        try:
            node_set, edge_set = get_project_metadata_tables(
                project_id, node_set, edge_set
            )
        except Exception as e:
            # e.g. the project's children could not be listed
            logger.warning(f"Project {project_id}: metadata tables could not be listed, {e}")
    if write_set:
        write_graph(
            node_set=node_set,
            edge_set=edge_set,
            source_filter=True,
            strict=True,
            source_name=METADATA_TABLES_SOURCE,
            resource_path=os.path.join(RESOURCE_PATH, "artifacts"),
        )
    return node_set, edge_set
