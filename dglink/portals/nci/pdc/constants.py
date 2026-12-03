from pystow import module
from dglink.core.constants import CORE_EDGE_ATTRIBUTES, CORE_NODE_ATTRIBUTES, TABULAR_EDGE_ATTRIBUTES

# Module store info
NCI_PDC_CACHE_DIR = module("nci_proteomic_data_commons").base
# Study -> file manifest (with file assay metadata)
PDC_MANIFEST_PATH = NCI_PDC_CACHE_DIR.joinpath("study_to_files.tsv")

# API endpoints
PDC_GQL_ENDPOINT = "https://pdc.cancer.gov/graphql"
PDC_SWAGGER_ENDPOINT = ""

# Portal specific tabular file CHOICES
NCI_TABULAR_FILE_TYPES = ["csv", "xls", "xlsx", "ods", "txt", "tsv"]


NODE_ATTRIBUTES = [
    *CORE_NODE_ATTRIBUTES,
    "submitter_id:string[]",  # Human-readable PDC submitter id(s); an alias, not a node
    # Study fields
    "analytical_fraction",
    "experiment_type",
    "acquisition_type",
    # Disease / site metadata (carried on study, case, sample, disease nodes)
    "disease_type",
    "primary_site",
    # Biospecimen fields
    "sample_type",
    "taxon",
    "pool",
    "status",
    # NB: tabular provenance is NOT a node attribute, see TABULAR_EDGE_ATTRIBUTES
]
EDGE_ATTRIBUTES = [
    *CORE_EDGE_ATTRIBUTES,
    # Disease qualifiers carried on the parent -> disease edge (kept off the grounded
    # Disease concept node so it merges across portals)
    "disease_type",
    "primary_site",
    *TABULAR_EDGE_ATTRIBUTES,
]

# --- Biolink mapping ------------------------------------------------------
# PDC entity ids are UUIDs (study_id, case_id, sample_id, ...) and are not
# CURIEs; Biolink requires CURIE node ids, so we mint a single `pdc:` prefix and
# apply it to every node id and edge endpoint consistently. Disease/site names
# are not UUIDs, so they are slugged and given the same prefix.
PDC_CURIE_PREFIX = "ncipdc"

# PDC-native entity type -> concrete Biolink category (the native distinction is
# kept in `raw_label`). Program/Project/Study are all study-like groupings; the
# specimen subdivisions have no dedicated Biolink class so they map to
# biolink:MaterialSample.
PDC_LABEL_TO_BIOLINK = {
    "program": "biolink:Study",
    "project": "biolink:Study",
    "study": "biolink:Study",
    "case": "biolink:Case",
    "sample": "biolink:MaterialSample",
    "aliquot": "biolink:MaterialSample",
    "disease": "biolink:Disease",
}
PDC_DEFAULT_BIOLINK_CATEGORY = "biolink:NamedThing"

# PDC-native edge type -> Biolink predicate. The native relation is kept in
# `raw_type`. `derives_from` edges point from the child specimen up to its parent
# (aliquot -> sample -> case), matching GDC's specimen hierarchy convention.
PDC_EDGE_TO_BIOLINK = {
    "Has_Project": "biolink:has_part",  # Program -> project
    "Has_Study": "biolink:has_part",  # Project -> study
    "Has_Case": "biolink:has_part",  # Study -> case
    "Derived_From_Case": "biolink:derives_from",  # Sample -> case
    "Derived_From_Sample": "biolink:derives_from",  # Aliquot -> sample
    "Associated_Disease": "biolink:associated_with",  # Study/case -> disease
}


def pdc_curie(value: str) -> str:
    """Prefix a raw PDC id (or slugged name) as a `pdc:` CURIE.

    Biolink requires CURIE ids.
    """
    return f"{PDC_CURIE_PREFIX}:{value}"
