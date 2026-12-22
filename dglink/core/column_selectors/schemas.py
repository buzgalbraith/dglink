"""
Schemas to match columns against.
"""

from typing import ClassVar

from pydantic import BaseModel


# Current schema target based ish of of BioLink
class BiologicalEntity(BaseModel):
    # Used by decision models (GLiDE) only. ClassVars are left out of
    # model_json_schema(), so the prompts of the other providers do not change.
    decision_question: ClassVar[str] = "Which BioLink entity type do the values in this column name?"
    option_descriptions: ClassVar[dict[str, str]] = {
        "GeneOrGeneProduct": "genes, transcripts or proteins",
        "MolecularEntity": "drugs, chemicals or small molecules",
        "Disease": "diseases or phenotypes",
        "BiologicalProcess": "pathways or biological processes",
        "AnatomicalEntity": "tissues, organs or cell types",
        "OrganismTaxon": "species or strains",
        "CellLine": "named cell lines",
        "Other": "none of the above, e.g. IDs, numbers, dates or free text",
    }

    GeneOrGeneProduct: float
    MolecularEntity: float
    Disease: float
    BiologicalProcess: float
    AnatomicalEntity: float
    OrganismTaxon: float
    CellLine: float
    Other: float


# Older schema target
class EvaluationResponse(BaseModel):
    human_rna: float
    small_molecule: float
    anatomical_region: float
    cellular_location: float
    human_gene_protein: float
    experimental_factor: float
    biological_process: float
    organism: float
    nonhuman_gene_protein: float
    disease: float
    protein_family_complex: float
    human_gene_other: float
    no_schema_match: float


class ColumnEvaluation(EvaluationResponse):
    """EvaluationResponse with the column it describes.

    Used by the table-wide selector.
    """

    column_name: str


class EvaluationResponseBatch(BaseModel):
    """Response model for batch (table-wide) column evaluation."""

    columns: list[ColumnEvaluation]
