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

# Largest tabular file (or Synapse table, as its downloaded CSV) read into the graph
MAX_TABULAR_FILE_SIZE_BYTES = 100 * 1024 * 1024

RESOURCE_TYPES = [
    "metadata",
    "projects",
    "publications",
    "wiki",
    "metadata_tables",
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


## generic terms to skip ## 
STOP_CURIES = {
    "mesh:D010361",  # Patients ("Patient ID")
    "mesh:D007060",  # Id (psychoanalysis; "ID")
    "mesh:D006664",  # History ("History of Diabetes")
    "mesh:D044967",  # Serum ("Serum Potassium level")
    "mesh:D008722",  # Methods
    "mesh:D011897",  # Random Allocation ("age at randomization")
    "efo:0000428",   # dose
    "efo:0009629",   # event
    "efo:0009642",   # follow-up
    "efo:0011061",   # toxicity (kept as part of the outcome, not an entity)
    "go:0008219",    # cell death ("Death")
    # Generic concepts that column headers name (from a header scan of 244 NF files)
    "mesh:D012723",  # Sex
    "mesh:D003933",  # Diagnosis ("primary_diagnosis", "days_to_diagnosis")
    "mesh:D009275",  # Names ("Feature Name")
    "mesh:D004194",  # Disease ("disease_name")
    "mesh:D000818",  # Animals ("Animal ID")
    "mesh:D007990",  # Libraries ("library_layout")
    "mesh:D009369",  # Neoplasms ("Is_Tumor")
    "mesh:D002460",  # Cell Line
    "mesh:D001835",  # Body Weight
    "mesh:D001827",  # Body Height
    "mesh:D007700",  # Kinetics
    "mesh:D006813",  # Humidity
    "mesh:D013696",  # Temperature
    "mesh:D020471",  # Collection ("Collection_Date")
    "mesh:D064886",  # Dataset
    "mesh:D039781",  # PubMed ("Study_Pubmed_id")
    "mesh:D020500",  # Statistics
    "mesh:D020481",  # Index
    "mesh:D008156",  # Luciferases (assay readout)
    "efo:0000001",   # experimental factor
    "efo:0000548",   # instrument
    "efo:0000683",   # replicate
    "efo:0000724",   # timepoint
    "efo:0001444",   # measurement
    "efo:0001715",   # volume
    "efo:0002605",   # gene name
    "efo:0004033",   # experiment accession
    "efo:0007027",   # SD
    "efo:0010194",   # barcode
    "chebi:15339",   # acceptor ("splice_acceptor_variant")
    "chebi:16670",   # peptide ("# Unique Peptides")
    "chebi:17891",   # donor ("splice_donor_variant")
    "chebi:22695",   # base ("base_count")
    "chebi:23888",   # drug ("drug_name")
    "chebi:33252",   # atomic nucleus ("regular nuclei")
    "chebi:33731",   # cluster
    "chebi:35209",   # label
    "chebi:35225",   # buffer
    "chebi:46887",   # acetyl ("Acetyl (Protein N-term)")
    "chebi:143130",  # impurity ("Potential contaminant")
    "hp:0012830",    # Position
    "mesh:D002138",  # Calibration
    "mesh:D005006",  # Ethnicity ("race")
    "mesh:D010770",  # Phosphotransferases ("Kinase Name")
    "efo:0000324",   # cell type
    "efo:0001796",   # published ("Published on")
    "efo:0005067",   # block ("Batch", "block_id")
}

# Header-only stops: curies that column-header abbreviations or words collide with.
# Real entities, but in a header they are almost always something else, so they are
# only skipped for headers (TabularDataset.ground_table_headers), not cell values.
HEADER_STOP_CURIES = STOP_CURIES | {
    # genes
    "hgnc:108",      # ACHE ("YT")
    "hgnc:1063",     # BLVRB ("Scan #")
    "hgnc:1530",     # MICU1 ("calc. pI")
    "hgnc:1940",     # CHM ("Rep1")
    "hgnc:1941",     # CHML ("Rep2")
    "hgnc:3098",     # TOR1A ("TA Instruments")
    "hgnc:3349",     # ENG ("End")
    "hgnc:3563",     # FABP9 ("PerF")
    "hgnc:5958",     # IK ("RER")
    "hgnc:6720",     # LTF ("LF")
    "hgnc:6913",     # MAX ("Max grey")
    "hgnc:6923",     # MBNL1 ("(exp)")
    "hgnc:7701",     # NDUFB6 ("95% CI")
    "hgnc:7756",     # NES (normalized enrichment score)
    "hgnc:7821",     # NID1 ("Nid")
    "hgnc:7887",     # NOVA2 ("ANOVA_p")
    "hgnc:7908",     # NPHS1 ("cNF", cutaneous neurofibroma)
    "hgnc:8573",     # PAEP ("PEP")
    "hgnc:9954",     # REL ("Rel. Time")
    "hgnc:10520",    # SAFB ("HET")
    "hgnc:11281",    # SRA1 ("SRA Study")
    "hgnc:11908",    # TNFRSF11A ("rank")
    "hgnc:11975",    # TNXA ("XA")
    "hgnc:12703",    # BEST1 ("Best score")
    "hgnc:18674",    # DDX41 ("Abs. Time")
    "hgnc:19071",    # ALYREF ("REF")
    "hgnc:20296",    # FNDC3A ("HUGO ID")
    "hgnc:28755",    # C1orf210 ("Temp")
    "hgnc:7421",     # MT-CO2 ("CO2")
    "hgnc:5949",     # CD101 ("hair1_v7")
    "hgnc:5950",     # IGSF3 ("bruising1_v3")
    "hgnc:6868",     # MAP6 ("stop_gained")
    "hgnc:6915",     # MB ("size_MB")
    "hgnc:7095",     # MID1 (SMILES string header)
    "hgnc:11261",    # SPRR2A ("Intensity 21")
    "hgnc:12295",    # TRGV9 ("Intensity V2")
    "hgnc:15667",    # MTPN ("Intensity V1")
    "hgnc:26023",    # EXD3 ("Nbr of particles")
    "fplx:SAA",      # SAA ("# AAs")
    "fplx:STAT",     # STAT ("Stat")
    "uniprot:P03409",  # ("tax_id")
    # chemicals
    "chebi:63631",   # topiramate ("TPM")
    "chebi:15379",   # dioxygen ("O2")
    "chebi:30047",   # vanadium dioxide ("VO2")
    "chebi:84603",   # ("VCO2", "H(3)")
    "chebi:17053",   # L-aspartic acid ("Delta")
    "chebi:50308",   # CMP residue ("Gamma")
    "chebi:5133",    # fluthiacet-methyl ("Mechanism of action")
    "chebi:3478",    # cefaclor ("ccl_name", cancer cell line)
    "chebi:16973",   # 11-deoxycorticosterone ("doc_id")
    "chebi:2943",    # azafenidin ("Milestone")
    "chebi:19227",   # 2'-O-methyluridine ("uM")
    "chebi:25434",   # sulfur mustard ("start_lost")
    "chebi:38624",   # demeton-S-methyl ("DSM_Scale")
    "chebi:34698",   # diethyl phthalate ("DEP")
    "chebi:34367",   # biphenyl-4,4'-diol ("DOD")
    "chebi:50070",   # ascopyrone M ("APM")
    "chebi:75830",   # HOME ("away from home")
    "chebi:77853",   # persistent organic pollutant ("pop_code")
    "chebi:145500",  # thiencarbazone-methyl ("Stride Velocity")
    "chebi:148439",  # cyclanilide ("retention time")
    "chebi:30000",   # selenocysteine residue ("Sec.")
    "chebi:28073",   # chromium atom ("CHROM")
    "chebi:33390",   # curium atom ("cm.")
    "chebi:33344",   # niobium atom ("nb")
    "chebi:33313",   # polonium atom ("_PO")
    "chebi:27568",   # selenium atom ("_SE")
    "chebi:28685",   # molybdenum atom ("(mo)")
    "chebi:25107",   # magnesium atom ("(mg)")
    # other
    "doid:1996",     # rectum adenocarcinoma ("read_count")
    "go:0097721",    # ciliary vesicle ("%CV")
    "efo:0005147",   # Columbia ecotype ("Col")
    "efo:0022450",   # HB1119 cell ("19")
    "mesh:D055608",  # Galaxies ("fastq_galaxy")
    "mesh:C565991",  # Wilms Tumor 3 ("WT3")
}
