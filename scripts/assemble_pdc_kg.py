"""
Assemble a knowledge graph from the NCI Proteomic Data Commons (PDC) portal.

https://pdc.cancer.gov/pdc/
"""

from dglink import NodeSet, EdgeSet, write_graph
from dglink.portals.nci.pdc import NciProteomicCommonsClient
from dglink.portals.nci.pdc.constants import NODE_ATTRIBUTES, EDGE_ATTRIBUTES
from dglink.portals.nci.pdc.utils import (
    get_metadata_graph,
    download_tabular_files,
    get_tabular_iterator,
)
from dglink.core.tabular_data import get_tabular_data
from dglink.portals.nci.pdc.constants import PDC_MANIFEST_PATH
from dglink.portals.nci.pdc import NciProteomicCommonsOmicsScopeClassifier

import polars as pl

RESOURCE_PATH = "nci_pdc_graph"

# Omics scope labelling of gene edges (reported / targeted / genome_wide): the portal's
# assay rules, then this fallback for files no rule covers: "count" (count cutoff; free,
# deterministic) or "llm" (LLM -> count cutoff; makes API calls). None disables labelling.
OMICS_SCOPE_FALLBACK = "count"


# Determines if want to keep biological samples, which creates a large number of nodes
INCLUDE_BIOSPECIMEN = 0
EX_STUDIES = [
    "b91a12b7-f3a0-11ea-b1fd-0aad30af8a83",
    "57b7e39e-d0bd-4aa9-8d46-62a854905797",
    "7b6e6ed7-1401-48c8-a43f-9e65fd2a5bb3",
]
# Studies to build: a list of PDC study ids (e.g. EX_STUDIES), or None for every study in
# the cached study -> file manifest (only studies with downloaded tabular files get edges)
STUDY_LIST = None


if __name__ == "__main__":
    node_set = NodeSet(attributes=NODE_ATTRIBUTES)
    edge_set = EdgeSet(attributes=EDGE_ATTRIBUTES)
    client = NciProteomicCommonsClient()

    # Structural / metadata subgraph
    # (program -> project -> study -> case -> sample -> aliquot, plus disease nodes)
    get_metadata_graph(
        client,
        node_set=node_set,
        edge_set=edge_set,
        include_biospecimen=INCLUDE_BIOSPECIMEN,
    )
    study_list = STUDY_LIST
    if study_list is None:
        study_list = (
            pl.read_csv(PDC_MANIFEST_PATH, separator="\t", columns=["study_id"], infer_schema_length=0)
            ["study_id"].unique(maintain_order=True).to_list()
        )
    # Download open-access tabular files (skips already-cached files)
    download_tabular_files(client=client, study_list=study_list)

    # Ground the tabular data and attach the extracted entities to their study nodes
    study_ids, tabular_iterator = get_tabular_iterator(study_list=study_list)
    omics_scope_classifier = None
    if OMICS_SCOPE_FALLBACK:
        omics_scope_classifier = NciProteomicCommonsOmicsScopeClassifier(fallback=OMICS_SCOPE_FALLBACK)
    get_tabular_data(
        group_identifiers=study_ids,
        node_set=node_set,
        edge_set=edge_set,
        tabular_iterator=tabular_iterator,
        quality_check_method="heuristic",
        omics_scope_classifier=omics_scope_classifier,
        # Checkpoint into this portal's own graph dir, not the shared default
        checkpoint_path=RESOURCE_PATH,
    )

    write_graph(node_set=node_set, edge_set=edge_set, resource_path=RESOURCE_PATH)
