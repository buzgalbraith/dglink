"""
Utility functions for core DGLink functionality.
"""

from .nodes import NodeSet
from .edges import EdgeSet
from .constants import RESOURCE_PATH, RESOURCE_TYPES
import os.path
import logging

logger = logging.getLogger(__name__)


def load_graph(
    node_attributes: list = [],
    edge_attributes: list = [],
    resource_path=RESOURCE_PATH,
    edge_name="edges.tsv",
    node_name="nodes.tsv",
):
    """
    Read in a knowledge graph as a Node and Edge set.
    """
    node_set = NodeSet(attributes=node_attributes)
    edge_set = EdgeSet(attributes=edge_attributes)

    node_set.load_node_set(os.path.join(resource_path, node_name))
    edge_set.load_edge_set(os.path.join(resource_path, edge_name))
    return node_set, edge_set


def write_graph(
    node_set: NodeSet,
    edge_set: EdgeSet,
    resource_path=RESOURCE_PATH,
    edge_name="edges.tsv",
    node_name="nodes.tsv",
    pascalify:bool = False,
    source_filter: bool = False,
    strict: bool = False,
    source_name: str = None,
    mixed: bool = False,
):
    """
    Write a graph as a Node and Edge set to Neo4j compatible TSV files.
    """
    os.makedirs(resource_path, exist_ok=True)
    if source_filter:
        # Make input list
        source_name = [source_name] if type(source_name) == str else source_name
        write_name = "_".join(source_name)
        ns, es = get_graph_for_source(
            node_set=node_set, edge_set=edge_set, source_name=source_name, strict=strict
        )
        ns.write_node_set(os.path.join(resource_path, f"nodes_{write_name}.tsv"), pascalify=pascalify)
        es.write_edge_set(os.path.join(resource_path, f"edges_{write_name}.tsv"), pascalify=pascalify)
    elif mixed:
        ns, es = get_graph_for_source(node_set=node_set, edge_set=edge_set, mixed=True)
        ns.write_node_set(os.path.join(resource_path, "nodes_mixed.tsv"), pascalify=pascalify)
        es.write_edge_set(os.path.join(resource_path, "edges_mixed.tsv"), pascalify=pascalify)

    else:
        node_set.write_node_set(os.path.join(resource_path, node_name), pascalify=pascalify)
        edge_set.write_edge_set(os.path.join(resource_path, edge_name), pascalify=pascalify)
    # Save all nodes and edges from multiple sources


def filter_edge_set(edge_set: EdgeSet, filter_for: str, pascalify:bool = False,):
    """Filter out edges of a certain type."""
    filtered_edge_set = EdgeSet()
    for edge_id in edge_set.edges:
        edge = edge_set.edges[edge_id]
        if edge[":TYPE"] != filter_for:
            filtered_edge_set.edges[edge_id] = edge
    filtered_edge_set.write_edge_set(os.path.join(RESOURCE_PATH, "edges.tsv"), pascalify=pascalify)
    return filtered_edge_set


def get_graph_for_source(
    node_set: NodeSet,
    edge_set: EdgeSet,
    source_name: list = None,
    strict: bool = True,
    mixed: bool = False,
):
    filter_node_set = NodeSet()
    filter_edge_set = EdgeSet()
    # Get resource set for a specific source
    if not mixed:
        for node_id in node_set.nodes:
            add = True
            node = node_set.nodes[node_id]
            if strict and len(node["source:string[]"]) > 1 and len(source_name) < 2:
                add = False
            elif any([a not in node["source:string[]"] for a in source_name]):
                add = False
            if add:
                filter_node_set.nodes[node_id] = node_set.nodes[node_id]
        for edge_id in edge_set.edges:
            add = True
            edge = edge_set.edges[edge_id]
            if strict and len(edge["source:string[]"]) > 1 and len(source_name) < 2:
                add = False
            elif any([a not in edge["source:string[]"] for a in source_name]):
                add = False
            if add:
                filter_edge_set.edges[edge_id] = edge_set.edges[edge_id]
        return filter_node_set, filter_edge_set
    # Get resource sets from mixed sources
    for node_id in node_set.nodes:
        node = node_set.nodes[node_id]
        if len(node["source:string[]"]) > 1:
            filter_node_set.nodes[node_id] = node_set.nodes[node_id]
    for edge_id in edge_set.edges:
        edge = edge_set.edges[edge_id]
        if len(edge["source:string[]"]) > 1:
            filter_edge_set.edges[edge_id] = edge_set.edges[edge_id]
    return filter_node_set, filter_edge_set


def write_artifacts(
    node_set: NodeSet,
    edge_set: EdgeSet,
    resource_types: list = RESOURCE_TYPES,
    resource_path: str = RESOURCE_PATH,
):
    """Write the artifacts of a graph for a given set of resource types.

    The artifacts are the resource sets for each resource type.
    """
    # Get the strict version of each resource type
    for resource_type in resource_types:
        write_graph(
            node_set=node_set,
            edge_set=edge_set,
            source_filter=True,
            strict=True,
            source_name=resource_type,
            resource_path=os.path.join(resource_path, "artifacts"),
        )
    # Write out the mixed types
    write_graph(
        node_set=node_set,
        edge_set=edge_set,
        mixed=True,
        resource_path=os.path.join(resource_path, "artifacts"),
    )


def write_graph_and_artifacts_default(
    node_set: NodeSet,
    edge_set: EdgeSet,
    resource_types: list = RESOURCE_TYPES,
    resource_path: str = RESOURCE_PATH,
    node_name: str = "nodes.tsv",
    edge_name: str = "edges.tsv",
):
    """Write a graph and its sub-graphs split by source type."""
    write_graph(
        node_set=node_set,
        edge_set=edge_set,
        resource_path=resource_path,
        node_name=node_name,
        edge_name=edge_name,
    )
    write_artifacts(
        node_set=node_set,
        edge_set=edge_set,
        resource_types=resource_types,
        resource_path=resource_path,
    )


def merge_resource_sets(
    artifacts_path: str = os.path.join(RESOURCE_PATH, "artifacts"),
    write_resource: bool = True,
):
    """Merge all resource sets saved at a given path."""
    resource_files = os.listdir(artifacts_path)
    node_sets = filter(lambda x: x.startswith("nodes"), resource_files)
    edge_sets = filter(lambda x: x.startswith("edges"), resource_files)
    full_node_set = NodeSet()
    full_edge_set = EdgeSet()
    for node_path in node_sets:
        node_set = NodeSet()
        node_set.load_node_set(os.path.join(artifacts_path, node_path))
        for node_id in node_set.nodes:
            if node_id not in full_node_set.nodes:
                full_node_set.update_nodes(node_set.nodes[node_id])
    for edge_path in edge_sets:
        edge_set = EdgeSet()
        edge_set.load_edge_set(os.path.join(artifacts_path, edge_path))
        for edge_id in edge_set.edges:
            if edge_id not in full_edge_set.edges:
                full_edge_set.update_edges(edge_set.edges[edge_id])
    if write_resource:
        write_graph(node_set=full_node_set, edge_set=full_edge_set)
    return full_node_set, full_edge_set






def call_with_timeout(func, timeout_seconds: float, *args, **kwargs):
    """Run ``func(*args, **kwargs)`` and return its result, or raise TimeoutError.

    The call runs in a daemon thread, so a call that never returns (e.g. a
    download stuck on a connection the server has closed) does not block the
    caller or keep the process alive at exit. Such a thread is abandoned, not
    stopped: it stays parked until the process ends.

    Parameters
    ----------
    func : callable
        The function to call.
    timeout_seconds : float
        Wall-clock limit for the call.
    *args, **kwargs
        Passed to ``func``.

    Returns
    -------
    Any
        What ``func`` returned. An exception it raised is raised again here.

    Raises
    ------
    TimeoutError
        If ``func`` has not returned after ``timeout_seconds``.
    """
    import threading

    outcome = {}

    def target():
        try:
            outcome["result"] = func(*args, **kwargs)
        except BaseException as e:  # re-raised in the caller's thread
            outcome["error"] = e

    worker = threading.Thread(target=target, daemon=True)
    worker.start()
    worker.join(timeout_seconds)
    if worker.is_alive():
        raise TimeoutError(f"{getattr(func, '__name__', func)} did not return in {timeout_seconds}s")
    if "error" in outcome:
        raise outcome["error"]
    return outcome["result"]
