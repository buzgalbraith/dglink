"""
Assemble a knowledge graph by parsing the NCI General Commons (GC) portal.

https://datacommons.cancer.gov/repository/general-commons
"""

from dglink import NodeSet, EdgeSet, write_graph
from dglink.portals.nci.gc import NciGeneralCommonsClient
from dglink.portals.nci.gc.constants import NODE_ATTRIBUTES, EDGE_ATTRIBUTES
from dglink.portals.nci.gc.utils import (
    get_metadata_graph,
    download_tabular_files,
    get_tabular_iterator,
)
from dglink.core.tabular_data import get_tabular_data
from dglink.portals.nci.gc import NciGeneralCommonsOmicsScopeClassifier

RESOURCE_PATH = "nci_gc_graph"  # Where the assembled GC graph is written

# Omics scope labelling of gene edges (reported / targeted / genome_wide): the portal's
# assay rules, then this fallback for files no rule covers: "count" (count cutoff; free,
# deterministic) or "llm" (LLM -> count cutoff; makes API calls). None disables labelling.
OMICS_SCOPE_FALLBACK = "count"

if __name__ == "__main__":
    node_set = NodeSet(attributes=NODE_ATTRIBUTES)
    edge_set = EdgeSet(attributes=EDGE_ATTRIBUTES)
    client = NciGeneralCommonsClient(
        gen3_credential_file="nci_general_commons_credentials"
    )

    # Structural / metadata subgraph (programs, publications, investigators, diagnoses)
    get_metadata_graph(client, node_set=node_set, edge_set=edge_set)

    # Download open-access tabular files (skips already-cached files)
    download_tabular_files(client)

    # Ground the tabular data and attach entities to their study nodes
    study_ids, tabular_iterator = get_tabular_iterator()
    omics_scope_classifier = None
    if OMICS_SCOPE_FALLBACK:
        omics_scope_classifier = NciGeneralCommonsOmicsScopeClassifier(fallback=OMICS_SCOPE_FALLBACK)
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
