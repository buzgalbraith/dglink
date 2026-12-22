"""
Assemble the NF Data Portal knowledge graph.

This is a complete restructure of the assemble NF KG method.
"""

from dglink import NodeSet, EdgeSet, get_projects, write_graph, load_graph
from dglink.core.tabular_data import get_tabular_data
from dglink.core.omics_scope_classifiers import LLMScopeClassifier
from dglink.portals.nf_data_portal import (
    get_tabular_iterator, get_wikis, get_metadata_tables, get_publications, get_tools, get_meta, get_fastq_metadata,
    NfDataPortalOmicsScopeClassifier, cache_file_annotations,
)
from dglink.portals.nf_data_portal.constants import NODE_ATTRIBUTES, EDGE_ATTRIBUTES, NF_STUDIES_BASE_URL, NF_LABEL_TO_BIOLINK
from dglink.portals.nf_data_portal.utils import get_all_nf_studies, save_nf_studies_snapshot
from dglink.core.timing import TIMER
from dglink.core.constants import REPORT_PATH

import os

import logging
logger = logging.getLogger(__name__)

QC_METHOD = 'hierarchal_selector' 
# LLM used by the column selector (passed through get_tabular_data to the selector)
LLM_PROVIDER = "anthropic"
LLM_MODEL = "global.anthropic.claude-haiku-5-5"
# QC_METHOD = None


RESOURCE_PATH = "nf_graph"  # Where the assembled GC graph is written

# RESUME_FROM_TABULAR: load the graph checkpointed after the tabular stage
# (dglink/resources/graph/{nodes,edges}.tsv) and skip the projects + tabular stages,
# so the LLM column selection is not redone.
RESUME_FROM_TABULAR = True
# Omics scope labelling of gene edges (reported / targeted / genome_wide): the portal's
# assay rules, then this fallback for files no rule covers: "count" (count cutoff; free,
# deterministic) or "llm" (LLM -> count cutoff; makes API calls). None disables labelling.
# Only applied when the tabular stage runs (not with RESUME_FROM_TABULAR).
OMICS_SCOPE_FALLBACK = "count"
# RUN_FASTQ: FASTQ metadata stage is muted for now (the 2026-11-13 full run died here or in wikis).
RUN_FASTQ = False
# REFRESH_WALKS: redo stale folder walks before listing files (slow; can add files and
# downloads). False builds on the files view + cached walks as they are.
REFRESH_WALKS = False

if __name__ == "__main__":
    if RESUME_FROM_TABULAR:
        # Load the tabular checkpoint
        with TIMER.stage("load_checkpoint"):
            node_set, edge_set = load_graph(
                node_attributes=NODE_ATTRIBUTES,
                edge_attributes=EDGE_ATTRIBUTES,
                resource_path="dglink/resources/graph/",
                node_name="nodes.tsv",
                edge_name="edges.tsv",
            )
        print(f"resumed from checkpoint: {len(node_set)} nodes, {len(edge_set)} edges")
    else:
        # Make a new graph
        node_set = NodeSet(attributes=NODE_ATTRIBUTES)
        edge_set = EdgeSet(attributes=EDGE_ATTRIBUTES)
    # Get a full list of studies
    print("getting studies and all that...")
    with TIMER.stage("api.list_studies"):
        project_ids = get_all_nf_studies()
        # project_ids = ['syn2343195']  # single-study test build
    if not RESUME_FROM_TABULAR:
        # Add projects to KG as nodes
        with TIMER.stage("projects"):
            node_set, edge_set = get_projects(
                project_ids=project_ids,
                node_set=node_set,
                edge_set=edge_set,
                studies_base_url=NF_STUDIES_BASE_URL,
                write_set=True,
                label=NF_LABEL_TO_BIOLINK["Project"],
                raw_label="Project",
            )

        # Process the tabular data
        # File listing + download happen eagerly in get_tabular_iterator (timed as
        # "crawl_file_listing" and "download"); "tabular" is processing only.
        with TIMER.stage("tabular.fetch_files"):
            # A list, so the file ids can also be used for the annotation cache
            tabular_groups = list(get_tabular_iterator(project_list=project_ids, refresh_walks=REFRESH_WALKS))
        omics_scope_classifier = None
        if OMICS_SCOPE_FALLBACK:
            # The rules read the files' Synapse annotations from a local cache;
            # only files not cached yet are fetched
            with TIMER.stage("tabular.file_annotations"):
                cache_file_annotations(
                    file_ids=[f for _, _, file_ids in tabular_groups for f in file_ids])
            # The LLM fallback uses this run's LLM settings, not LLMScopeClassifier's defaults
            fallback = (LLMScopeClassifier(provider=LLM_PROVIDER, model=LLM_MODEL)
                        if OMICS_SCOPE_FALLBACK == "llm" else OMICS_SCOPE_FALLBACK)
            omics_scope_classifier = NfDataPortalOmicsScopeClassifier(fallback=fallback)
        with TIMER.stage("tabular"):
            reports = get_tabular_data(
                group_identifiers=project_ids,
                node_set=node_set,
                edge_set = edge_set,
                tabular_iterator=tabular_groups,
                quality_check_method=QC_METHOD,
                omics_scope_classifier=omics_scope_classifier,
                # The shared default graph dir, which RESUME_FROM_TABULAR reloads
                checkpoint_path="dglink/resources/graph/",
                provider=LLM_PROVIDER,
                model=LLM_MODEL,
            )
    # Add metadata from the FastQ sequencing files
    if RUN_FASTQ:
        with TIMER.stage("fastq_metadata"):
            node_set, edge_set = get_fastq_metadata(project_list=project_ids, node_set=node_set, edge_set=edge_set, write_set=True)
    # Load in wikis
    with TIMER.stage("wikis"):
        node_set, edge_set = get_wikis(
            node_set=node_set,
            edge_set=edge_set,
            project_ids=project_ids,
            write_set=True,
        )
    # Load in the projects' Synapse metadata tables
    with TIMER.stage("metadata_tables"):
        node_set, edge_set = get_metadata_tables(
            node_set=node_set,
            edge_set=edge_set,
            project_ids=project_ids,
            write_set=True,
        )
    # Load in publications
    with TIMER.stage("publications"):
        node_set, edge_set = get_publications(
            node_set=node_set, edge_set=edge_set, project_ids=project_ids, write_set=True
        )
    # Load in tools
    with TIMER.stage("tools"):
        node_set, edge_set = get_tools(
            node_set=node_set, edge_set=edge_set, project_ids=project_ids, write_set=True
        )
    # Load in metadata
    with TIMER.stage("metadata"):
        node_set, edge_set = get_meta(
            project_ids=project_ids,
            node_set=node_set,
            edge_set=edge_set,
            write_set=True,
        )
    # Write the graph
    with TIMER.stage("write_graph"):
        write_graph(node_set=node_set, edge_set=edge_set, resource_path=RESOURCE_PATH)
        # Keep the studies table this build used next to the graph (benchmark gold uses it)
        save_nf_studies_snapshot(RESOURCE_PATH)
    TIMER.print_summary()
    # A resumed run has no tabular timings, so don't let it pass as the full-run report
    timing_name = "timing_nf_resume.json" if RESUME_FROM_TABULAR else "timing_nf.json"
    TIMER.write_report(
        os.path.join(REPORT_PATH, timing_name),
        n_projects=len(project_ids),
        n_nodes=len(node_set),
        n_edges=len(edge_set),
        qc_method=QC_METHOD,
        resumed_from_tabular=RESUME_FROM_TABULAR,
        ran_fastq=RUN_FASTQ,
    )
