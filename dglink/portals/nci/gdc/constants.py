"""
Constants specific to the NCI Genomic Data Commons portal.
"""

from pathlib import Path

from pystow import module
from dglink.core.constants import CORE_EDGE_ATTRIBUTES, CORE_NODE_ATTRIBUTES, SIMILAR_PROJECT_EDGE_ATTRIBUTES, TABULAR_EDGE_ATTRIBUTES

NCI_GDC_CACHE_DIR = module("nci_genomic_data_commons").base
# Case -> file manifest (with file assay metadata) written by the metadata pass
GDC_MANIFEST_PATH = NCI_GDC_CACHE_DIR.joinpath("case_to_files.tsv")
# Pinned list of the cases whose tabular files are ingested (one id per line, '#'
# comments). Checked in, so rebuilds ingest the same cases; see assemble_gdc_kg.py.
GDC_CASE_LIST_PATH = Path(__file__).resolve().parents[3] / "resources" / "gdc_case_ids.txt"

DATA_ENDPNT = "https://api.gdc.cancer.gov/data"
CASES_ENDPNT = "https://api.gdc.cancer.gov/cases/"
NODE_ATTRIBUTES = [
    *CORE_NODE_ATTRIBUTES,
    # NB: tabular provenance is NOT a node attribute, see TABULAR_EDGE_ATTRIBUTES
    "submitter_id:string[]",  # Human-readable GDC submitter barcode(s); an alias, not a node
    # Sample (specimen) fields
    "tumor_descriptor",
    "specimen_type",
    "sample_type",
    "tissue_type",
    "preservation_method",
    # Case demographic fields (expanded `demographic` object)
    "gender",
    "race",
    "ethnicity",
    "vital_status",
    "age_at_index",
    "days_to_death",
    "days_to_birth",
    # Project -> biolink:Study fields (expanded `project` object)
    "program",
    "disease_type",
    "primary_site",
    # NB: per-diagnosis fields (primary_diagnosis, morphology, stage, ...) are NOT node
    # attributes — they ride on the case -> disease edge (see EDGE_ATTRIBUTES). The Disease
    # node itself is a grounded concept (name / curie / iri only).
]
EDGE_ATTRIBUTES = [
    *CORE_EDGE_ATTRIBUTES,
    # Diagnosis-event qualifiers carried on the case -> disease edge (per-patient;
    # kept off the shared grounded Disease concept node)
    "diagnosis_id",
    "primary_diagnosis",
    "morphology",
    "tissue_or_organ_of_origin",
    "site_of_resection_or_biopsy",
    "tumor_grade",
    "ajcc_pathologic_stage",
    "classification_of_tumor",
    "prior_malignancy",
    "age_at_diagnosis",
    "progression_or_recurrence",
    "last_known_disease_status",
    *TABULAR_EDGE_ATTRIBUTES,
    *SIMILAR_PROJECT_EDGE_ATTRIBUTES,
]

# Fields to take from files for csv
FILE_FIELDS = [
    "access",
    "data_category",
    "data_format",
    "data_type",
    "experimental_strategy",
    "file_name",
    "file_size",
]


# Prefix GDC UUIDs with gdc to conform to biolink curies
GDC_CURIE_PREFIX = "ncigdc"

# GDC-native entity type -> concrete Biolink category (verified against Biolink
# 4.2.2). The specimen subdivisions have no dedicated Biolink class, so they all
# map to biolink:MaterialSample; the native distinction is kept in `raw_label`.
GDC_LABEL_TO_BIOLINK = {
    "case": "biolink:Case",
    "sample": "biolink:MaterialSample",
    "aliquot": "biolink:MaterialSample",
    "analyte": "biolink:MaterialSample",
    "portion": "biolink:MaterialSample",
    "slide": "biolink:MaterialSample",
    "diagnosis": "biolink:Disease",
}
GDC_DEFAULT_BIOLINK_CATEGORY = "biolink:NamedThing"


GDC_RELATION = {
    "sample": ("biolink:derives_from", "child_to_case"),
    "aliquot": ("biolink:derives_from", "child_to_case"),
    "analyte": ("biolink:derives_from", "child_to_case"),
    "portion": ("biolink:derives_from", "child_to_case"),
    "slide": ("biolink:derives_from", "child_to_case"),
    "diagnosis": ("biolink:associated_with", "case_to_child"),
}
