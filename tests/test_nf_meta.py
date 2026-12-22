import pytest

from dglink import EdgeSet, NodeSet, get_projects
from dglink.portals.nf_data_portal.constants import (
    EDGE_ATTRIBUTES,
    GROUND_FIELDS,
    METADATA_NODES,
    NODE_ATTRIBUTES,
    NF_STUDIES_BASE_URL,
)
from dglink.portals.nf_data_portal.meta import parse_project_attrs
from dglink.portals.nf_data_portal.utils import (
    _process_grounded_field,
    parse_dict_fields,
    parse_related_studies,
)

PREDICATE = "biolink:related_to_at_instance_level"


def _graph(project_ids=()):
    node_set = NodeSet(attributes=NODE_ATTRIBUTES)
    edge_set = EdgeSet(attributes=EDGE_ATTRIBUTES)
    return get_projects(list(project_ids), node_set, edge_set, studies_base_url=NF_STUDIES_BASE_URL)


def _parse(project_metadata, project_ids=()):
    node_set, edge_set = _graph(project_ids)
    return parse_dict_fields(
        meta_curie="synA",
        meta=project_metadata,
        node_types=METADATA_NODES + GROUND_FIELDS,
        source="metadata",
        node_set=node_set,
        edge_set=edge_set,
    )


def _parse_related(project_metadata, project_ids=()):
    node_set, edge_set = _graph(project_ids)
    return parse_related_studies(
        meta_curie="synA",
        meta=project_metadata,
        key="relatedStudies",
        source="metadata",
        node_set=node_set,
        edge_set=edge_set,
    )


def test_edges_keep_raw_type():
    _, edge_set = _parse({"fundingAgency": ["NTAP"]})
    edge = edge_set[f"synA_nfdataportal:agent_ntap:{PREDICATE}"]
    assert edge["raw_type:string[]"] == {"fundingAgency"}
    assert edge["source:string[]"] == {"metadata"}


def test_missing_and_empty_fields_add_nothing():
    node_set, edge_set = _parse(
        {"fundingAgency": [], "institutions": [""], "initiative": None, "diseaseFocus": [""]}
    )
    assert len(node_set) == 0
    assert len(edge_set) == 0


def test_placeholders_add_nothing():
    node_set, edge_set = _parse(
        {
            "fundingAgency": ["Other"],
            "diseaseFocus": ["Multiple"],
            "manifestation": ["Not Reported", "unknown"],
        }
    )
    assert len(node_set) == 0
    assert len(edge_set) == 0


def test_boolean_annotations_add_nothing():
    node_set, edge_set = _parse({"diseaseFocus": [True, "true", "False"]})
    assert len(node_set) == 0
    assert len(edge_set) == 0


def test_study_name_and_summary_from_studies_table(studies_table):
    studies_table["synA"] = {"name": "Synodos NF2", "summary": "A consortium\nstudying NF2."}
    node_set, _ = _graph(["synA"])
    parse_project_attrs("synA", {}, node_set)
    node = node_set["synA"]
    assert node["name"] == "Synodos NF2"
    ## kept as-is in memory; cleaned when the TSV is written
    assert node["summary"] == "A consortium\nstudying NF2."


def test_study_name_falls_back_to_id(studies_table):
    ## pandas gives NaN for a missing cell
    studies_table["synA"] = {"name": float("nan"), "summary": float("nan")}
    node_set, _ = _graph(["synA", "synB"])
    parse_project_attrs("synA", {}, node_set)
    parse_project_attrs("synB", {}, node_set)  ## not in the table at all
    assert (node_set["synA"]["name"], node_set["synA"]["summary"]) == ("synA", "")
    assert node_set["synB"]["name"] == "synB"


def test_related_study_stub_gets_name_and_summary(studies_table):
    studies_table["syn333"] = {"name": "Other study", "summary": "About it."}
    node_set, _ = _parse_related({"relatedStudies": ["syn333"]}, project_ids=["synA"])
    assert node_set["syn333"]["name"] == "Other study"
    assert node_set["syn333"]["summary"] == "About it."


def test_raw_values_are_study_attributes():
    ## placeholders are kept as attributes, booleans are dropped
    node_set, _ = _graph(["synA"])
    parse_project_attrs(
        "synA",
        {"diseaseFocus": ["Neurofibromatosis type 1", True], "manifestation": ["Not Reported"]},
        node_set,
    )
    node = node_set["synA"]
    assert node["diseaseFocus:string[]"] == {"Neurofibromatosis type 1"}
    assert node["manifestation:string[]"] == {"Not Reported"}


@pytest.mark.parametrize(
    "field, value, curie, category",
    [
        ("diseaseFocus", "Neurofibromatosis type 1", "mesh:D009456", "biolink:Disease"),
        ("manifestation", "Vision Loss", "hp:0000572", "biolink:PhenotypicFeature"),
        ("manifestation", "Cognition", "go:0050890", "biolink:BiologicalProcess"),
    ],
)
def test_grounded_nodes_use_grounded_category(field, value, curie, category):
    node_set, edge_set = _parse({field: [value]})
    node = node_set[curie]
    assert node[":LABEL"] == category
    assert node["grounded:boolean"] == "true"
    assert node["raw_texts:string[]"] == {value}
    assert edge_set[f"synA_{curie}:{PREDICATE}"]["raw_type:string[]"] == {field}


@pytest.mark.parametrize(
    "field, value, curie, category",
    [
        ("manifestation", "ANNUBP", "nfdataportal:diseaseorphenotypicfeature_annubp", "biolink:DiseaseOrPhenotypicFeature"),
        ## only a generic sub-token grounds, so it is treated as ungrounded
        ("diseaseFocus", "xyzzy unknown disease", "nfdataportal:disease_xyzzy_unknown_disease", "biolink:Disease"),
        ## grounds to a process, which is not allowed for diseaseFocus
        ("diseaseFocus", "Cognition", "nfdataportal:disease_cognition", "biolink:Disease"),
    ],
)
def test_ungrounded_nodes_use_field_fallback(field, value, curie, category):
    node_set, edge_set = _parse({field: [value]})
    node = node_set[curie]
    assert node[":LABEL"] == category
    assert node["grounded:boolean"] == "false"
    assert node["name"] == value
    assert node["raw_texts:string[]"] == {value}
    assert f"synA_{curie}:{PREDICATE}" in edge_set.edges


def test_process_grounded_field_never_returns_no_id():
    ## regression: the "false" string used to skip the fallback, giving curie None
    name, curie, iri, category, grounded = _process_grounded_field("ANNUBP", "synA", "manifestation")
    assert curie == "nfdataportal:diseaseorphenotypicfeature_annubp"
    assert (category, grounded) == ("biolink:DiseaseOrPhenotypicFeature", "false")


def test_shared_predicate_keeps_every_raw_type():
    ## CTF is both funder and institution: one Agent node, one Biolink edge, both native fields
    node_set, edge_set = _parse({"fundingAgency": ["CTF"], "institutions": ["CTF"]})
    assert len(node_set) == 1
    edge = edge_set[f"synA_nfdataportal:agent_ctf:{PREDICATE}"]
    assert edge["raw_type:string[]"] == {"fundingAgency", "institutions"}


def test_metadata_ids_are_prefixed_curies():
    node_set, _ = _parse(
        {"initiative": ["Gene Therapy Initiative"], "institutions": ["Children's Hospital of Philadelphia"]}
    )
    assert set(node_set.nodes) == {
        "nfdataportal:study_gene_therapy_initiative",
        "nfdataportal:agent_children_s_hospital_of_philadelphia",
    }
    node = node_set["nfdataportal:study_gene_therapy_initiative"]
    assert node["name"] == "Gene Therapy Initiative"
    assert node["raw_label"] == "initiative"


def test_same_name_in_different_categories_are_different_nodes():
    node_set, _ = _parse({"initiative": ["NTAP"], "fundingAgency": ["NTAP"]})
    assert set(node_set.nodes) == {"nfdataportal:study_ntap", "nfdataportal:agent_ntap"}


def test_unknown_field_is_an_error():
    node_set, edge_set = _graph()
    with pytest.raises(ValueError):
        parse_dict_fields("synA", {"notAField": ["x"]}, ["notAField"], "metadata", node_set, edge_set)


def test_related_studies_point_at_project_nodes():
    node_set, edge_set = _parse_related({"relatedStudies": ["syn222"]}, project_ids=["synA", "syn222"])
    assert len(node_set) == 2
    assert node_set["syn222"]["raw_label"] == "Project"
    assert node_set["syn222"]["source:string[]"] == {"projects"}
    assert edge_set[f"synA_syn222:{PREDICATE}"]["raw_type:string[]"] == {"relatedStudies"}


def test_related_studies_skip_non_synapse_ids():
    ## the old graph had relatedStudies values of "True"
    node_set, edge_set = _parse_related({"relatedStudies": ["True", "not-a-study", "syn123"]})
    assert set(node_set.nodes) == {"syn123"}
    assert len(edge_set) == 1


def test_unknown_related_study_becomes_a_study_node():
    ## a related study outside the crawled project list still gets a Study node, with its own URL
    node_set, edge_set = _parse_related({"relatedStudies": ["syn333"]}, project_ids=["synA"])
    node = node_set["syn333"]
    assert node[":LABEL"] == "biolink:Study"
    assert node["study_url"] == NF_STUDIES_BASE_URL.replace("{study_id}", "syn333")
    assert f"synA_syn333:{PREDICATE}" in edge_set.edges


def test_values_are_stripped():
    ## the portal has names like " Angela C Hirbe"; the stored name has no stray whitespace
    node_set, edge_set = _parse({"fundingAgency": ["  NTAP "]})
    assert node_set["nfdataportal:agent_ntap"]["name"] == "NTAP"
    assert node_set["nfdataportal:agent_ntap"]["raw_texts:string[]"] == {"NTAP"}
