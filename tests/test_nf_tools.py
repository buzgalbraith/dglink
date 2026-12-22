import logging
from unittest import mock

import pandas
import pytest

from dglink import EdgeSet, NodeSet
from dglink.portals.nf_data_portal import tools
from dglink.portals.nf_data_portal.constants import (
    EDGE_ATTRIBUTES,
    NF_TOOL_DROPPED_COLUMNS,
    NF_TOOL_EDGE_COLUMNS,
    NF_TOOL_ID_COLUMNS,
    NF_TOOL_PROPERTIES,
    NF_TOOLS_TABLE,
    NODE_ATTRIBUTES,
)
from dglink.portals.nf_data_portal.tools import (
    TOOL_PUBLICATION_TABLES,
    TOOLS_PUBLICATIONS_TABLE,
    get_tool_edges,
    get_tool_nodes,
    get_tool_publication_edges,
    tool_curie,
)

## --- tool nodes -------------------------------------------------------------

CELL_LINE = {
    "resourceId": "uuid-1",
    "rrid": "rrid:CVCL_1150",
    "resourceName": "CTV-1",
    "resourceType": "Cell Line",
    "synonyms": ["CTV1", ""],
    "age": 56.0,
    "sex": "Male",
    "tissue": ["Blood"],
    "aiSummary": "AI text",
    "completenessCategory": "Good",
    "geneticDisorder": ["Neurofibromatosis type 1"],
}
ANIMAL_MODEL = {
    "resourceId": "uuid-2",
    "rrid": None,
    "resourceName": "Nf1 flox mouse",
    "resourceType": "Animal Model",
    "synonyms": [],
    "backgroundStrain": "C57BL/6",
}
ANTIBODY = {
    "resourceId": "uuid-3",
    "rrid": "RRID:AB_123",
    "resourceName": "NF1 antibody",
    "resourceType": "Antibody",
    "synonyms": None,
    "targetAntigen": "NF1 (aa 2760 C-term)",
    "reactiveSpecies": ["Human", "Mouse"],
}


def _tool_nodes(rows, monkeypatch):
    def query(sql):
        assert NF_TOOLS_TABLE in sql
        result = mock.MagicMock()
        result.asDataFrame.return_value = pandas.DataFrame(rows)
        return result

    monkeypatch.setattr(tools, "syn", mock.MagicMock(tableQuery=query))
    node_set, edge_set, name_to_curie, resource_to_curie = get_tool_nodes(
        NodeSet(attributes=NODE_ATTRIBUTES), EdgeSet(attributes=EDGE_ATTRIBUTES)
    )
    return node_set, name_to_curie, resource_to_curie


def _tool_graph(rows, monkeypatch):
    def query(sql):
        result = mock.MagicMock()
        result.asDataFrame.return_value = pandas.DataFrame(rows)
        return result

    monkeypatch.setattr(tools, "syn", mock.MagicMock(tableQuery=query))
    node_set, edge_set, _, _ = get_tool_nodes(NodeSet(attributes=NODE_ATTRIBUTES), EdgeSet(attributes=EDGE_ATTRIBUTES))
    return node_set, edge_set


def test_tool_column_groups_do_not_overlap():
    groups = [set(NF_TOOL_PROPERTIES), NF_TOOL_ID_COLUMNS, NF_TOOL_EDGE_COLUMNS, NF_TOOL_DROPPED_COLUMNS]
    assert sum(map(len, groups)) == len(set().union(*groups))
    assert len(NODE_ATTRIBUTES) == len(set(NODE_ATTRIBUTES))


@pytest.mark.parametrize(
    "row, curie",
    [
        ({"resourceId": "u", "rrid": "rrid:CVCL_1150"}, "rrid:CVCL_1150"),
        ({"resourceId": "u", "rrid": "RRID:AB_123"}, "rrid:AB_123"),
        ({"resourceId": "u", "rrid": None}, "nfdataportal:tool_u"),
        ({"resourceId": "u", "rrid": float("nan")}, "nfdataportal:tool_u"),
    ],
)
def test_tool_curie(row, curie):
    assert tool_curie(row) == curie


def test_tool_nodes_ids_and_categories(monkeypatch):
    node_set, _, resource_to_curie = _tool_nodes([CELL_LINE, ANIMAL_MODEL, ANTIBODY], monkeypatch)
    assert resource_to_curie == {
        "uuid-1": "rrid:CVCL_1150",
        "uuid-2": "nfdataportal:tool_uuid-2",
        "uuid-3": "rrid:AB_123",
    }
    assert node_set["rrid:CVCL_1150"][":LABEL"] == "biolink:CellLine"
    assert node_set["rrid:CVCL_1150"]["iri"] == "https://bioregistry.io/rrid:CVCL_1150"
    assert node_set["nfdataportal:tool_uuid-2"][":LABEL"] == "biolink:OrganismTaxon"
    assert node_set["nfdataportal:tool_uuid-2"]["iri"] in ("", None)
    assert node_set["rrid:AB_123"][":LABEL"] == "biolink:NamedThing"
    for curie in resource_to_curie.values():
        node = node_set[curie]
        assert node["raw_label"] == "tool"
        assert node["source:string[]"] == {"tools"}


def test_tool_properties(monkeypatch):
    node_set, _, _ = _tool_nodes([CELL_LINE, ANIMAL_MODEL, ANTIBODY], monkeypatch)
    cell_line = node_set["rrid:CVCL_1150"]
    assert cell_line["tool_type"] == "Cell Line"
    assert cell_line["synonyms:string[]"] == {"CTV1"}
    assert cell_line["age"] == "56"
    assert cell_line["sex"] == "Male"
    assert cell_line["tissue:string[]"] == {"Blood"}
    assert node_set["nfdataportal:tool_uuid-2"]["backgroundStrain"] == "C57BL/6"
    antibody = node_set["rrid:AB_123"]
    assert antibody["targetAntigen"] == "NF1 (aa 2760 C-term)"
    assert antibody["reactiveSpecies:string[]"] == {"Human", "Mouse"}
    ## raw disease values are kept, including the "no disease" placeholder
    assert cell_line["geneticDisorder:string[]"] == {"Neurofibromatosis type 1"}
    ## dropped and edge-only columns are not attributes
    for column in ("aiSummary", "completenessCategory", "species"):
        assert column not in cell_line and f"{column}:string[]" not in cell_line


def test_tool_name_lookup_includes_synonyms(monkeypatch):
    _, name_to_curie, _ = _tool_nodes([CELL_LINE, ANIMAL_MODEL, ANTIBODY], monkeypatch)
    assert name_to_curie["CTV-1"] == name_to_curie["CTV1"] == "rrid:CVCL_1150"
    assert "" not in name_to_curie


def test_unknown_tool_columns_are_flagged(monkeypatch, caplog):
    with caplog.at_level(logging.WARNING):
        node_set, _, _ = _tool_nodes([{**CELL_LINE, "brandNewColumn": "x"}], monkeypatch)
    assert "brandNewColumn" in caplog.text
    assert "brandNewColumn" not in node_set["rrid:CVCL_1150"]


## --- tool -> disease edges ---------------------------------------------------

NF1 = "mesh:D009456"


def test_models_are_model_of_their_diseases(monkeypatch):
    node_set, edge_set = _tool_graph(
        [{**CELL_LINE, "manifestation": ["Malignant Peripheral Nerve Sheath Tumor"], "tumorType": None}],
        monkeypatch,
    )
    edge = edge_set[f"rrid:CVCL_1150_{NF1}:biolink:model_of"]
    assert edge["raw_type:string[]"] == {"geneticDisorder"}
    assert edge["source:string[]"] == {"tools"}
    assert f"rrid:CVCL_1150_mesh:D018319:biolink:model_of" in edge_set.edges
    assert node_set[NF1][":LABEL"] == "biolink:Disease"
    assert node_set[NF1]["grounded:boolean"] == "true"


def test_other_tools_are_only_related_to_diseases(monkeypatch):
    biobank = {"resourceId": "uuid-4", "rrid": None, "resourceName": "NF1 biobank",
               "resourceType": "Biobank", "synonyms": [], "geneticDisorder": ["Neurofibromatosis type 1"]}
    _, edge_set = _tool_graph([biobank], monkeypatch)
    assert set(edge_set.edges) == {f"nfdataportal:tool_uuid-4_{NF1}:biolink:related_to_at_instance_level"}


@pytest.mark.parametrize(
    "field, value",
    [
        ("geneticDisorder", "No known genetic disorder"),  ## grounds to "Genetic Diseases, Inborn"
        ("manifestation", "Unaffected Nerve"),  ## grounds to HPO "Unaffected"
        ("manifestation", "Clinically Affected"),
    ],
)
def test_no_disease_values_add_no_edge(field, value, monkeypatch):
    node_set, edge_set = _tool_graph([{**CELL_LINE, "geneticDisorder": None, field: [value]}], monkeypatch)
    assert len(edge_set) == 0
    assert set(node_set.nodes) == {"rrid:CVCL_1150"}


def test_tumor_type_grounds_to_disease(monkeypatch):
    _, edge_set = _tool_graph([{**CELL_LINE, "geneticDisorder": None, "tumorType": ["plexiform neurofibroma"]}], monkeypatch)
    assert set(edge_set.edges) == {"rrid:CVCL_1150_mesh:D018318:biolink:model_of"}


## --- tool -> species and gene edges ---------------------------------------------

HUMAN, MOUSE = "ncbitaxon:9606", "ncbitaxon:10090"


def test_cell_line_is_in_taxon(monkeypatch):
    node_set, edge_set = _tool_graph([{**CELL_LINE, "geneticDisorder": None, "species": ["Homo sapiens"]}], monkeypatch)
    assert set(edge_set.edges) == {f"rrid:CVCL_1150_{HUMAN}:biolink:in_taxon"}
    taxon = node_set[HUMAN]
    assert (taxon[":LABEL"], taxon["name"], taxon["grounded:boolean"]) == ("biolink:OrganismTaxon", "Homo sapiens", "true")


def test_animal_model_strain_is_subclass_of_species(monkeypatch):
    _, edge_set = _tool_graph([{**ANIMAL_MODEL, "species": ["Mus musculus"]}], monkeypatch)
    assert set(edge_set.edges) == {f"nfdataportal:tool_uuid-2_{MOUSE}:biolink:subclass_of"}


def test_common_species_name_maps_to_the_same_taxon(monkeypatch):
    _, edge_set = _tool_graph([{**CELL_LINE, "geneticDisorder": None, "species": ["Human"]}], monkeypatch)
    edge = edge_set[f"rrid:CVCL_1150_{HUMAN}:biolink:in_taxon"]
    assert edge["raw_texts:string[]"] == {"Human"}


def test_unknown_species_is_skipped(monkeypatch, caplog):
    with caplog.at_level(logging.WARNING):
        _, edge_set = _tool_graph([{**CELL_LINE, "geneticDisorder": None, "species": ["Felis catus"]}], monkeypatch)
    assert len(edge_set) == 0
    assert "Felis catus" in caplog.text


def test_antibody_target_grounds_to_human_gene(monkeypatch):
    ## the epitope note is kept on the tool and the edge, the gene is the symbol
    node_set, edge_set = _tool_graph([ANTIBODY], monkeypatch)
    edge = edge_set["rrid:AB_123_hgnc:7765:biolink:related_to_at_instance_level"]
    assert edge["raw_type:string[]"] == {"targetAntigen"}
    assert edge["raw_texts:string[]"] == {"NF1 (aa 2760 C-term)"}
    assert node_set["hgnc:7765"][":LABEL"] == "biolink:Gene"


@pytest.mark.parametrize(
    "insert, species, curie, category",
    [
        ("KRAS", ["Homo sapiens"], "hgnc:6407", "biolink:Gene"),
        ("KRAS4b", ["Homo sapiens"], "hgnc:6407", "biolink:Gene"),
        ("NF1 type 2 mini-gene", ["Homo sapiens"], "hgnc:7765", "biolink:Gene"),
        ("sgNf1.4 for Nf1 deletion", ["Mus musculus"], "uniprot:Q04690", "biolink:Protein"),
        ("NF1", ["Rattus norvegicus"], "uniprot:P97526", "biolink:Protein"),
    ],
)
def test_plasmid_insert_grounds_for_its_species(insert, species, curie, category, monkeypatch):
    plasmid = {"resourceId": "uuid-5", "rrid": "rrid:Addgene_1", "resourceName": "plasmid",
               "resourceType": "Genetic Reagent", "synonyms": [], "insertName": insert, "insertSpecies": species}
    node_set, edge_set = _tool_graph([plasmid], monkeypatch)
    assert set(edge_set.edges) == {f"rrid:Addgene_1_{curie}:biolink:related_to_at_instance_level"}
    assert node_set[curie][":LABEL"] == category


def test_insert_for_several_species_links_each_gene(monkeypatch):
    plasmid = {"resourceId": "uuid-6", "rrid": None, "resourceName": "shRNA", "resourceType": "Genetic Reagent",
               "synonyms": [], "insertName": "sh1miR targeting NF1", "insertSpecies": ["Homo sapiens", "Mus musculus"]}
    _, edge_set = _tool_graph([plasmid], monkeypatch)
    assert {e[":END_ID"] for e in edge_set.edges.values()} == {"hgnc:7765", "uniprot:Q04690"}


## --- tool -> investigator / institution edges -----------------------------------

PREDICATE_RTAIL = "biolink:related_to_at_instance_level"


def test_investigator_with_orcid_gets_orcid_id(monkeypatch, investigator_orcids):
    investigator_orcids["christine_a_pratilas"] = "orcid:0000-0002-7116-0605"
    row = {**CELL_LINE, "geneticDisorder": None, "investigatorName": "Christine A. Pratilas",
           "institution": "Department of Oncology, Johns Hopkins University School of Medicine"}
    node_set, edge_set = _tool_graph([row], monkeypatch)
    person = node_set["orcid:0000-0002-7116-0605"]
    assert (person[":LABEL"], person["name"], person["raw_label"]) == ("biolink:Agent", "Christine A. Pratilas", "investigatorName")
    assert person["orcid_source"] == "nf_tools_investigator_name_match"
    edge = edge_set[f"rrid:CVCL_1150_orcid:0000-0002-7116-0605:{PREDICATE_RTAIL}"]
    assert edge["raw_type:string[]"] == {"investigatorName"}
    ## the institution is one Agent, not split on its comma
    institution = "nfdataportal:agent_department_of_oncology_johns_hopkins_university_school_of_medicine"
    assert edge_set[f"rrid:CVCL_1150_{institution}:{PREDICATE_RTAIL}"]["raw_type:string[]"] == {"institution"}
    assert len(edge_set) == 2


def test_investigator_merges_with_publication_author(monkeypatch):
    ## no ORCID known: the investigator shares the author_ id a portal author of that name gets
    row = {**CELL_LINE, "geneticDisorder": None, "investigatorName": "Robert A. Kesterson"}
    _, edge_set = _tool_graph([row], monkeypatch)
    assert f"rrid:CVCL_1150_nfdataportal:author_robert_a_kesterson:{PREDICATE_RTAIL}" in edge_set.edges


def test_institution_merges_with_study_agents(monkeypatch):
    ## a study funder / institution of the same name is the same agent_ node
    row = {**CELL_LINE, "geneticDisorder": None, "institution": "Children's Tumor Foundation"}
    node_set, _ = _tool_graph([row], monkeypatch)
    assert "nfdataportal:agent_children_s_tumor_foundation" in node_set.nodes


## --- study -> tool edges ------------------------------------------------------


def test_names_shared_by_several_tools_are_not_matched(monkeypatch):
    ## "NF1" names two antibodies, so it cannot say which one a file used
    other_antibody = {**ANTIBODY, "resourceId": "uuid-7", "rrid": "RRID:AB_456", "resourceName": "NF1"}
    _, name_to_curie, _ = _tool_nodes([{**ANTIBODY, "synonyms": ["NF1"]}, other_antibody], monkeypatch)
    assert "NF1" not in name_to_curie
    assert name_to_curie["NF1 antibody"] == "rrid:AB_123"


FILES = pandas.DataFrame(
    {
        "studyId": ["syn1", "syn1", "syn2", "syn9", None],
        "modelSystemName": ["CTV-1", "90-8TL,CTV1", None, "CTV-1", "CTV-1"],
        "specimenID": [["CTV1", "S1"], [], ["CTV-1"], [], []],
        "individualID": [None, None, "pt_04", None, None],
    }
)


def _study_edges(monkeypatch, project_ids=("syn1", "syn2")):
    def query(sql):
        assert "syn16858331" in sql and "GROUP BY" in sql
        result = mock.MagicMock()
        result.asDataFrame.return_value = FILES
        return result

    monkeypatch.setattr(tools, "syn", mock.MagicMock(tableQuery=query))
    return get_tool_edges(list(project_ids), {"CTV-1": "rrid:CVCL_1150", "CTV1": "rrid:CVCL_1150"}, EdgeSet(attributes=EDGE_ATTRIBUTES))


def test_study_tool_edges_from_file_annotations(monkeypatch):
    edge_set = _study_edges(monkeypatch)
    ## syn9 is not a requested project and the last file has no study
    assert set(edge_set.edges) == {
        f"syn1_rrid:CVCL_1150:{PREDICATE_RTAIL}",
        f"syn2_rrid:CVCL_1150:{PREDICATE_RTAIL}",
    }
    ## both annotation fields and every matching spelling are kept; "90-8TL,CTV1" is split
    edge = edge_set[f"syn1_rrid:CVCL_1150:{PREDICATE_RTAIL}"]
    assert edge["raw_type:string[]"] == {"modelSystemName", "specimenID"}
    assert edge["raw_texts:string[]"] == {"CTV-1", "CTV1"}
    assert edge["source:string[]"] == {"tools"}


## --- tool -> publication edges ------------------------------------------------

PUBLICATIONS = pandas.DataFrame(
    {
        "publicationId": ["p1", "p2", "p3", "p4"],
        "pmid": ["PMID:111", None, "PMID:333", None],
        "doi": ["https://www.doi.org/10.1000/a", "https://www.doi.org/10.1000/b", None, None],
    }
)
USAGE = pandas.DataFrame(
    {"resourceId": ["r1", "r1", "r2", "r9", "r1"], "publicationId": ["p1", "p2", "p3", "p1", "p4"]}
)
DEVELOPMENT = pandas.DataFrame({"resourceId": ["r1", "r2"], "publicationId": ["p1", None]})
TABLES = {
    TOOLS_PUBLICATIONS_TABLE: PUBLICATIONS,
    TOOL_PUBLICATION_TABLES["usage"]: USAGE,
    TOOL_PUBLICATION_TABLES["development"]: DEVELOPMENT,
}
RESOURCE_TO_RID = {"r1": "rrid:CVCL_0001", "r2": "rrid:IMSR_0002"}
PREDICATE = "biolink:mentions"


def _query(sql):
    table_id = next(t for t in TABLES if t in sql)
    result = mock.MagicMock()
    result.asDataFrame.return_value = TABLES[table_id]
    return result


def _run(pub_curies, monkeypatch):
    monkeypatch.setattr(tools, "syn", mock.MagicMock(tableQuery=_query))
    node_set = NodeSet(attributes=NODE_ATTRIBUTES)
    for curie in pub_curies:
        node_set.update_nodes({"curie:ID": curie, ":LABEL": "biolink:Publication"})
    edge_set = EdgeSet(attributes=EDGE_ATTRIBUTES)
    return get_tool_publication_edges(node_set, edge_set, RESOURCE_TO_RID)


def test_links_only_publications_in_the_graph(monkeypatch):
    ## p3 (pubmed:333) is in the tools db but not the portal, so r2 gets no edge
    edge_set = _run(["pubmed:111", "doi:10.1000/b"], monkeypatch)
    assert set(edge_set.edges) == {
        f"pubmed:111_rrid:CVCL_0001:{PREDICATE}",
        f"doi:10.1000/b_rrid:CVCL_0001:{PREDICATE}",
    }


def test_publication_ids_match_publication_nodes(monkeypatch):
    ## PMID first, DOI fallback, as in parse_publication_nodes
    edge_set = _run(["doi:10.1000/a", "doi:10.1000/b"], monkeypatch)
    assert f"doi:10.1000/a_rrid:CVCL_0001:{PREDICATE}" not in edge_set.edges
    assert f"doi:10.1000/b_rrid:CVCL_0001:{PREDICATE}" in edge_set.edges


def test_used_and_developed_in_same_paper_is_one_edge(monkeypatch):
    edge_set = _run(["pubmed:111"], monkeypatch)
    edge = edge_set[f"pubmed:111_rrid:CVCL_0001:{PREDICATE}"]
    assert edge["raw_type:string[]"] == {"usage", "development"}
    assert edge["source:string[]"] == {"tools"}


def test_unknown_tools_and_unidentifiable_publications_are_skipped(monkeypatch):
    ## r9 is not a tool node, p4 has neither PMID nor DOI, a null publicationId never matches
    edge_set = _run(["pubmed:111", "doi:10.1000/b", "pubmed:333"], monkeypatch)
    assert {e[":START_ID"] for e in edge_set.edges.values()} == {"pubmed:111", "doi:10.1000/b", "pubmed:333"}
    assert len(edge_set) == 3
