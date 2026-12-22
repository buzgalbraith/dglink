"""
Ground the variable labels of Stata (.dta) files.

Clinical tables are mostly numeric codes (TRTMT=0/1, KLEVEL=3.1), so value
grounding finds nothing in them; their meaning is in the variable labels
("Q9A: Serum Potassium level"). Each label is grounded as a whole (best match:
the whole string, else its longest span) and linked to the file's group.
"""
import logging
import re
from typing import Tuple

import pyreadstat
import tqdm

from dglink import EdgeSet, NodeSet

from .constants import STOP_CURIES
from .grounding import ground_entity

logger = logging.getLogger(__name__)

VARIABLE_SOURCE = "variable_metadata"
EDGE_TYPE = "biolink:related_to"

# Clinical abbreviations gilda mis-grounds ("BP" -> biopterin, "HF" -> fibrinogen)
ABBREVIATIONS = {
    "BP": "blood pressure",
    "HF": "heart failure",
    "MI": "myocardial infarction",
}
_ABBREV_RE = re.compile(r"\b(" + "|".join(map(re.escape, ABBREVIATIONS)) + r")\b")
GENE_CATEGORIES = {"biolink:Gene", "biolink:Protein"}


def ground_label(label: str | None) -> tuple | None:
    """Ground a variable label; return (name, curie, iri, category) or None.

    Labels are skipped (None) when empty, or when they time an event
    ("Days rand. to First Vent. Arr. Hosp"): those repeat the event
    variable's concept and their abbreviations ground to noise. Matches on
    the stop list, and gene matches whose symbol is not in the label
    ("Race" -> AMACR), are rejected.
    """
    if not label or not label.strip():
        return None
    if label.strip().lower().startswith("days"):
        return None
    text = _ABBREV_RE.sub(lambda m: ABBREVIATIONS[m.group(1)], label)
    name, curie, iri, category = ground_entity(text)
    if curie is None or curie in STOP_CURIES:
        return None
    if category in GENE_CATEGORIES and not re.search(rf"\b{re.escape(name)}\b", label):
        return None
    return name, curie, iri, category


def process_dta(group_identifier: str, fp: str, file_id: str,
                node_set: NodeSet, edge_set: EdgeSet) -> int:
    """Add a .dta file's grounded variable labels to the graph.

    Only the file's metadata is read, not its data.

    Returns
    -------
    :
        The number of variables that grounded (0 if the file can't be read).
    """
    try:
        _, meta = pyreadstat.read_dta(fp, metadataonly=True)
    except Exception as e:
        logger.warning(f"Could not read {fp}: {e}")
        return 0
    n = 0
    for variable, label in meta.column_names_to_labels.items():
        grounding = ground_label(label)
        if grounding is None:
            continue
        name, curie, iri, category = grounding
        node_set.update_nodes({"curie:ID": curie, ":LABEL": category, "name": name,
                               "iri": iri, "grounded:boolean": "true", "source:string[]": VARIABLE_SOURCE})
        edge_set.update_edges({":START_ID": group_identifier, ":END_ID": curie, ":TYPE": EDGE_TYPE,
                               "source:string[]": VARIABLE_SOURCE, "raw_texts:string[]": label,
                               "columns:string[]": variable, "file_id:string[]": file_id})
        n += 1
    return n


def get_dta(group_identifiers, tabular_iterator, node_set, edge_set) -> Tuple[NodeSet, EdgeSet]:
    """Ground the variable labels of every .dta file the iterator yields."""
    for group_identifier, file_paths, file_ids in tqdm.tqdm(tabular_iterator, total=len(group_identifiers)):
        for fp, file_id in zip(file_paths, file_ids):
            n = process_dta(group_identifier, fp, file_id, node_set, edge_set)
            logger.info(f"{group_identifier}: {n} grounded variables in {fp}")
    return node_set, edge_set
