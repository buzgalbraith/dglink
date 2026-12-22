import os
from dglink.core.constants import CORE_EDGE_ATTRIBUTES, CORE_NODE_ATTRIBUTES, TABULAR_EDGE_ATTRIBUTES

# Module store info
home_dir: str = os.getenv("HOME") or "/"
NCI_GC_CACHE_DIR = os.path.join(
    home_dir,
    ".data",
    "nci_general_commons",
)
# Study -> file manifest (file names and formats; no assay metadata)
GC_MANIFEST_PATH = os.path.join(NCI_GC_CACHE_DIR, "study_to_files.tsv")
# API endpoints
NCI_GQL_ENDPOINT = "https://general.datacommons.cancer.gov/v1/graphql/"
NCI_GEN3_ENDPOINT = "https://nci-crdc.datacommons.io"

# Portal specific tabular file detentions
NCI_TABULAR_FILE_TYPES = ["CSV", "XLS", "XLSX", "ODS", "TXT"]


NODE_ATTRIBUTES = [
    *CORE_NODE_ATTRIBUTES,
    # Program fields
    "program_description",
    "num_participants",
    "num_files",
    "num_disease_sites",
    "num_samples",
    "program_url",
    # Study fields
    "study_access",
    "study_version",
    "study_data_types",
    "short_description",
    # StudyParticipantGroup
    "subject_count",
    # Publication fields
    "publication_type",
    "publication_status",
    "doi",
    # Investigator fields
    "email",
    "role_or_affiliation",
    "title",
    # Participant (biolink:Case) patient-course fields — the diagnosis-event
    # qualifiers (stage, morphology, site, age, ...) live on the edge, see EDGE_ATTRIBUTES
    "vital_status",
    "last_known_disease_status",
    "days_to_last_followup",
    "days_to_last_known_disease_status",
    # NB: tabular provenance is NOT a node attribute, see TABULAR_EDGE_ATTRIBUTES
]
EDGE_ATTRIBUTES = [
    *CORE_EDGE_ATTRIBUTES,
    # Investigator -> study
    "role",
    # Diagnosis-event qualifiers carried on the participant/study -> disease edge
    # (per-patient facts; kept off the shared grounded Disease concept node)
    "diagnosis_id",
    "disease_type",
    "primary_site",
    "tissue_or_organ_of_origin",
    "site_of_resection_or_biopsy",
    "tumor_grade",
    "tumor_stage_clinical_m",
    "tumor_stage_clinical_n",
    "tumor_stage_clinical_t",
    "morphology",
    "age_at_diagnosis",
    "incidence_type",
    "progression_or_recurrence",
    "days_to_recurrence",
    "study_diagnosis_id",
    "crdc_id",
    *TABULAR_EDGE_ATTRIBUTES,
]

# --- Biolink mapping ------------------------------------------------------
# NCI GC ids (program names, phs accessions, DOIs, investigator/diagnosis ids)
# are not uniform CURIEs; Biolink requires CURIE node ids, so we mint a single
# `ncigc:` prefix and apply it to every node id and edge endpoint consistently.
NCI_GC_CURIE_PREFIX = "ncigc"
GC_LABEL_TO_BIOLINK = {
    "Program": "biolink:Study",
    "Study": "biolink:Study",
    "StudyParticipantGroup": "biolink:StudyPopulation",
    "Publication": "biolink:Publication",
    "Investigator": "biolink:Agent",
    "Diagnosis": "biolink:Disease",
    "Participant": "biolink:Case",
}
GC_DEFAULT_BIOLINK_CATEGORY = "biolink:NamedThing"

# GC-native edge type -> Biolink predicate. The native relation is kept in
# `raw_type`. Note: "Published" is emitted as publication -> study (a publication
# mentions the study), which reverses the GC-native start/end.
GC_EDGE_TO_BIOLINK = {
    "Has_Study": "biolink:has_part",
    "Has_Participant_Group": "biolink:has_part",
    "Leads_Study": "biolink:contributes_to",
    "Study_Has_Diagnosis": "biolink:associated_with",
    "Study_Has_Participant": "biolink:has_part",
    "Participant_Has_Diagnosis": "biolink:associated_with",
    "Published": "biolink:mentions",
}


def gc_curie(value: str) -> str:
    """Prefix a raw NCI GC id as an `ncigc:` CURIE.

    Biolink requires CURIE ids.
    """
    return f"{NCI_GC_CURIE_PREFIX}:{value}"
