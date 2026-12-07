"""
Assemble a knowledge graph from the NCI Genomic Data Commons (GDC) portal.

https://portal.gdc.cancer.gov/
"""

from dglink import NodeSet, EdgeSet, write_graph
from dglink.portals.nci.gdc import (
    NODE_ATTRIBUTES,
    EDGE_ATTRIBUTES,
    get_case_hierarchy,
    download_tabular_files,
)
from dglink.portals.nci.gdc.utils import (
    get_tabular_iterator,
    read_case_list,
    sample_case_ids,
    write_case_list,
)
from dglink.portals.nci.gdc.constants import GDC_CASE_LIST_PATH
from dglink.core.tabular_data import get_tabular_data
from dglink.portals.nci.gdc import NciGenomicCommonsOmicsScopeClassifier

import os

batch_size = 500  # Number of cases to process at one

RESOURCE_PATH = "nci_gdc_graph"  # Where the assembled GC graph is written


# Cases whose tabular files are ingested. The pinned list (GDC_CASE_LIST_PATH, checked
# in) is used when it exists, so rebuilds ingest the same cases the benchmark manifest
# covers. Without it, N_CASES cases are sampled reproducibly with SEED and the sample is
# written there, to pin it for later runs. Delete the file to draw a new sample.
CASE_LIST_PATH = GDC_CASE_LIST_PATH
N_CASES = 150
SEED = 10082

# Omics scope labelling of gene edges (reported / targeted / genome_wide): the portal's
# assay rules, then this fallback for files no rule covers: "count" (count cutoff; free,
# deterministic) or "llm" (LLM -> count cutoff; makes API calls). None disables labelling.
OMICS_SCOPE_FALLBACK = "count"

# Determines if want to keep biological samples, which creates a large number of nodes
INCLUDE_BIOSPECIMEN = 0
# Set case list if want specific cases
case_ids = None

from dglink import load_graph

node_set, edge_set = load_graph(resource_path=RESOURCE_PATH)
if __name__ == "__main__":
    # Set up a new node and edge set
    node_set = NodeSet(attributes=NODE_ATTRIBUTES)
    edge_set = EdgeSet(attributes=EDGE_ATTRIBUTES)
    # Load all meta data
    get_case_hierarchy(
        node_set=node_set,
        edge_set=edge_set,
        batch_length=batch_size,
        include_biospecimen=INCLUDE_BIOSPECIMEN,
        checkpoint_path=RESOURCE_PATH,
    )
    # Use the explicit list, else the pinned list, else sample (and pin) a new one
    if not case_ids:
        if os.path.exists(CASE_LIST_PATH):
            case_ids = read_case_list(CASE_LIST_PATH)
        else:
            case_ids = sample_case_ids(N_CASES, SEED)
            write_case_list(
                case_ids,
                CASE_LIST_PATH,
                header=f"Sampled by scripts/assemble_gdc_kg.py: N_CASES={N_CASES}, SEED={SEED}.",
            )
    download_tabular_files(case_list=case_ids, verbose=True)
    case_to_files = get_tabular_iterator(case_list=case_ids)
    omics_scope_classifier = None
    if OMICS_SCOPE_FALLBACK:
        omics_scope_classifier = NciGenomicCommonsOmicsScopeClassifier(fallback=OMICS_SCOPE_FALLBACK)
    reports = get_tabular_data(
        group_identifiers=case_ids,
        node_set=node_set,
        edge_set=edge_set,
        tabular_iterator=case_to_files,
        quality_check_method="heuristic",
        omics_scope_classifier=omics_scope_classifier,
        # Checkpoint into this portal's own graph dir, not the shared default
        checkpoint_path=RESOURCE_PATH,
    )
    write_graph(node_set=node_set, edge_set=edge_set, resource_path=RESOURCE_PATH)
