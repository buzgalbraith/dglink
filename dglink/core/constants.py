import os
from pathlib import Path

DGLINK_CACHE = Path.joinpath(Path(os.getenv("HOME") or "."), ".dglink")
RESOURCE_PATH = "dglink/resources/graph/"
REPORT_PATH = "dglink/resources/reports/"
SEMANTIC_SEARCH_RESOURCE_PATH = "dglink/applications/semantic_search/neo4j/graph"

# --- Node / edge attributes shared by every portal's graph ----------------------
# Each portal's NODE_ATTRIBUTES / EDGE_ATTRIBUTES spreads these in and adds its own
# fields. curie:ID must stay first (NodeSet keys nodes by the first attribute).

# IDF of an entity over the groups' experimental edges, over all of them and over the
# scoped subset (see TFIDF_EDGE_ATTRIBUTE; dglink.core.tabular_data.add_edges_tf_idf)
IDF_NODE_ATTRIBUTE = "idf:float"
IDF_SCOPED_NODE_ATTRIBUTE = "idf_scoped:float"
# Evidence counts: the number of distinct source files behind an edge, and behind an
# entity (over all its file-bearing edges). string[] attributes are written with at
# most 20 items (EdgeSet/NodeSet.write_*), so the written file_id list is only a
# sample; these are the true counts. Set by dglink.core.tabular_data.add_evidence_counts
# while the full file sets are in memory, then carried through load/write unchanged.
# merge_graphs sums the node count across portals (file ids are unique per portal).
FILE_COUNT_EDGE_ATTRIBUTE = "n_files:int"
FILE_COUNT_NODE_ATTRIBUTE = "n_files:int"
CORE_NODE_ATTRIBUTES = [
    "curie:ID",
    ":LABEL",
    "raw_label",  # Portal-native type kept alongside the Biolink category (e.g. "aliquot")
    "name",
    "iri",
    "grounded:boolean",  # True if name/curie came from ontology grounding, false if raw text
    "source:string[]",
    IDF_NODE_ATTRIBUTE,
    IDF_SCOPED_NODE_ATTRIBUTE,
    FILE_COUNT_NODE_ATTRIBUTE,
]
CORE_EDGE_ATTRIBUTES = [
    ":START_ID",
    ":END_ID",
    ":TYPE",
    "raw_type",  # Portal-native relation kept alongside the Biolink predicate
    "source:string[]",
]
# Tabular provenance: which file / column / raw text an extracted entity was found in.
# It rides on the group -> entity edge, not the entity node, so it stays per-portal
# after merging portals onto a shared node.
TABULAR_PROVENANCE_EDGE_ATTRIBUTES = [
    "raw_texts:string[]",
    "columns:string[]",
    "file_id:string[]",  # At most 20 written; the true count is FILE_COUNT_EDGE_ATTRIBUTE
    FILE_COUNT_EDGE_ATTRIBUTE,
]
# Scores on group -> entity edges from tabular data.
# omics_scope: reported / targeted / genome_wide (see dglink.core.omics_scope_classifiers),
# a string[] unioned across files, empty for non-gene edges.
OMICS_SCOPE_EDGE_ATTRIBUTE = "omics_scope:string[]"
# TF-IDF of the entity for the group over all experimental edges, and over the
# scoped subset (reported gene edges + unscoped non-gene edges)
TFIDF_EDGE_ATTRIBUTE = "tfidf:float"
TFIDF_SCOPED_EDGE_ATTRIBUTE = "tfidf_scoped:float"
TABULAR_SCORE_EDGE_ATTRIBUTES = [
    OMICS_SCOPE_EDGE_ATTRIBUTE,
    TFIDF_EDGE_ATTRIBUTE,
    TFIDF_SCOPED_EDGE_ATTRIBUTE,
]
TABULAR_EDGE_ATTRIBUTES = [*TABULAR_PROVENANCE_EDGE_ATTRIBUTES, *TABULAR_SCORE_EDGE_ATTRIBUTES]
# Predicted similar-project edges (dglink.applications.project_similarity)
SIMILAR_PROJECT_EDGE_ATTRIBUTES = [
    "jacquard_score",
    "score_cutoff",
    "intersection_score",
    "union_score",
    "shared_edges:string[]",
    "head_only_edges:string[]",
    "tail_only_edges:string[]",
    "edge_weights:string[]",
]

TABULAR_FILE_TYPES = [
    ".tsv",
    ".xls",
    ".xlsx",
    ".csv",
]

# Names of QV or log files to ignore when scanning over `.txt` files for tables. portal
# extends the list with names specific to its pipelines (e.g. NF_TXT_EXCLUDE_NAME_TERMS).
TXT_EXCLUDE_NAME_TERMS = [
    # logs and run metadata
    "log", "trace", "debug", "usage", "config", "params", "samplesheet", "software",
    "command", "cmd", "version", "readme", "md5", "checksum",
    # QC and summary output
    "_qc", "qc_", r"stats?\b", r"stat\.", "statistics", "metrics", "histogram",
    "coverage", "report", "summary",
    # widely used QC / preprocessing tools
    "multiqc", "fastqc", "fastp", "cutadapt", "trimming", "picard", "markduplicates",
    "duplication", "flagstat",
]

VCF_FILE_TYPES = [
    ".vcf",
    ".gvcf",
    ".vcf.gz",
    ".gvcf.gz",
]

RESOURCE_TYPES = [
    "metadata",
    "projects",
    "publications",
    "wiki",
    "tools",
    ["vcf_data", "experimental_data"],
    ["tabular_data", "experimental_data"],
    ["dicom_data", "experimental_data"],
]
UNSTRUCTURED_DICOM_FIELDS = [
    "ImageComments",
]

# List of entity types found in experimental data + a null class that are passed as classes to the LLM for schema matching
TABULAR_ENTITY_TYPES_LLM = [
    "human_rna",
    "small_molecule",
    "anatomical_region",
    "cellular_location",
    "human_gene_protein",
    "experimental_factor",  # General should not be in experimental data
    "biological_process",
    "organism",
    "nonhuman_gene_protein",
    "disease",
    "protein_family_complex",
    "human_gene_other",
]
INDRA_BIOLINK_EXPERIMENTAL_DATA_TYPE_MAP = {
    "human_gene_protein": "biolink:Gene",  # Set taxon to human
    "human_gene_other": "biolink:Gene",  # This one is always a gene but we do not anything else about it
    "nonhuman_gene_protein": "biolink:Gene",  # Want to try to set taxon with uniprot, set as either human mouse rat or other
    "small_molecule": "biolink:SmallMolecule",
    "disease": "biolink:Disease",
    "cellular_location": "biolink:CellularComponent",
    "anatomical_region": "biolink:GrossAnatomicalStructure",
    "organism": "biolink:OrganismTaxon",
    "biological_process": "biolink:BiologicalProcess",
    "small_molecule": "biolink:SmallMolecule",
    "human_rna": "biolink:RNAProduct",
    "protein_family_complex": "biolink:MacromolecularComplex",  # This is just generalizing (MacromolecularComplexOrProteinFamily does not exist in Biolink 4.x)
    # These two do not map cleanly onto biolink so we are just linking them to named thing
    "other": "biolink:NamedThing",
    "experimental_factor": "biolink:NamedThing",
}


GENE_OR_PROTEIN_INDRA_TYPES = {"human_gene_protein", "nonhuman_gene_protein"}
GENE_CURIE_PREFIXES = {"hgnc", "hgnc.symbol", "ncbigene", "ensembl", "ensemblgene"}
PROTEIN_CURIE_PREFIXES = {"uniprot", "uniprotkb", "pr"}
# INDRA types HPO terms as "disease"; Biolink models them as phenotypic features
PHENOTYPE_CURIE_PREFIXES = {"hp"}
# Disease vocabularies that INDRA's ontology may not type
DISEASE_CURIE_PREFIXES = {"mondo", "orpha", "omim", "doid"}


def map_biolink_category(indra_type, curie=None):
    """Map an INDRA/Gilda entity type to a concrete Biolink category.

    Gene/protein-ambiguous types are disambiguated using the grounded CURIE's
    namespace (e.g. hgnc -> biolink:Gene, uniprot -> biolink:Protein). Falls
    back to biolink:Gene when the namespace is unknown. HPO terms are
    biolink:PhenotypicFeature and terms from disease vocabularies are
    biolink:Disease whatever their INDRA type. Any non-ambiguous type is
    looked up in INDRA_BIOLINK_EXPERIMENTAL_DATA_TYPE_MAP, and unknown types
    are returned as-is.
    """
    prefix = curie.split(":")[0].lower() if isinstance(curie, str) and curie else ""
    if prefix in PHENOTYPE_CURIE_PREFIXES:
        return "biolink:PhenotypicFeature"
    if prefix in DISEASE_CURIE_PREFIXES:
        return "biolink:Disease"
    if indra_type in GENE_OR_PROTEIN_INDRA_TYPES:
        if prefix in PROTEIN_CURIE_PREFIXES:
            return "biolink:Protein"
        return "biolink:Gene"
    return INDRA_BIOLINK_EXPERIMENTAL_DATA_TYPE_MAP.get(indra_type, indra_type)


# Base edge type for biolink
GROUP_ENTITY_BIOLINK_PREDICATE = "biolink:related_to"
