"""
Assemble the DGLink KG of the NHLBI BioData Catalyst data portal.

Builds from scratch by default: metadata graph, tabular files, then Stata
(.dta) variable labels. --resume starts from the checkpoint in RESOURCE_PATH
instead (get_tabular_data checkpoints there after each study), to continue
an interrupted run. Never resume from a graph you didn't build with this
script: whatever it holds is carried into the new graph.

Usage:
    python scripts/assemble_bdc_kg.py [--resume] [--download]
"""
import argparse

from dglink import NodeSet, EdgeSet, write_graph, load_graph
from dglink.portals.nhlbi.bdc import (NhlbiBioDataCatalystClient, get_metadata_graph, NODE_ATTRIBUTES,
                                      EDGE_ATTRIBUTES, download_tabular_files, get_tabular_iterator,
                                      get_dta_iterator)
from dglink.core.tabular_data import get_tabular_data
from dglink.core.dta_files import get_dta

# Where the assembled BDC graph (and its per-study checkpoints) are written. Never the
# shared default dglink/resources/graph/, which holds the NF Data Portal graph.
RESOURCE_PATH = "nhlbi_bdc_graph"
CREDENTIAL_FILE = "/Users/buzgalbraith/.gen3/credentials.json"

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--resume", action="store_true",
                        help=f"start from the checkpoint in {RESOURCE_PATH}/ instead of an empty graph")
    parser.add_argument("--download", action="store_true", help="download tabular files missing locally")
    args = parser.parse_args()

    if args.resume:
        # This portal's graph, not load_graph's default (dglink/resources/graph/, the NF graph)
        node_set, edge_set = load_graph(node_attributes=NODE_ATTRIBUTES, edge_attributes=EDGE_ATTRIBUTES,
                                        resource_path=RESOURCE_PATH)
    else:
        node_set = NodeSet(NODE_ATTRIBUTES)
        edge_set = EdgeSet(EDGE_ATTRIBUTES)

    client = NhlbiBioDataCatalystClient(credential_file=CREDENTIAL_FILE)
    all_projects = client.get_all_projects()

    node_set, edge_set = get_metadata_graph(client=client, edge_set=edge_set, node_set=node_set)

    if args.download:
        download_tabular_files(client=client, project_list=all_projects)

    study_ids, tabular_iterator = get_tabular_iterator(project_list=all_projects)
    get_tabular_data(
        group_identifiers=study_ids,
        node_set=node_set,
        edge_set=edge_set,
        tabular_iterator=tabular_iterator,
        quality_check_method="heuristic",
        checkpoint_path=RESOURCE_PATH,
    )

    study_ids, dta_iterator = get_dta_iterator(project_list=all_projects)
    get_dta(
        group_identifiers=study_ids,
        node_set=node_set,
        edge_set=edge_set,
        tabular_iterator=dta_iterator,
    )

    write_graph(node_set=node_set, edge_set=edge_set, resource_path=RESOURCE_PATH)
