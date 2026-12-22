from dglink import EdgeSet, NodeSet
from dglink.core.validate_biolink import is_valid_category
from dglink.portals.nf_data_portal.constants import EDGE_ATTRIBUTES, NODE_ATTRIBUTES
from dglink.portals.nf_data_portal.wiki import get_entities_from_wiki

WIKI = {
    "title": "NF1 Schwann cell study",
    "markdown": (
        "We study neurofibromatosis type 1 and test selumetinib in Schwann cells. "
        "Outcomes include quality of life. ![img](https://example.org/a.png)"
    ),
}


def _parse(wiki):
    node_set = NodeSet(attributes=NODE_ATTRIBUTES)
    edge_set = EdgeSet(attributes=EDGE_ATTRIBUTES)
    return get_entities_from_wiki("syn1", wiki, node_set, edge_set)


def test_mentions_link_straight_to_the_study():
    _, edge_set = _parse(WIKI)
    edge = edge_set["syn1_mesh:D009456:biolink:mentions"]
    assert edge["raw_type:string[]"] == {"markdown"}
    assert edge["raw_texts:string[]"] == {"neurofibromatosis type 1"}
    assert edge["source:string[]"] == {"wiki"}
    assert "syn1_chebi:90227:biolink:mentions" in edge_set.edges  ## selumetinib
    assert all(e[":START_ID"] == "syn1" for e in edge_set.edges.values())


def test_no_wiki_node():
    node_set, _ = _parse(WIKI)
    assert not any(n["raw_label"] == "Wiki" for n in node_set.nodes.values())


def test_mention_in_title_and_markdown_is_one_edge():
    _, edge_set = _parse(WIKI)
    edge = edge_set["syn1_mesh:D012583:biolink:mentions"]  ## Schwann cells
    assert edge["raw_type:string[]"] == {"markdown", "title"}


def test_generic_categories_are_dropped():
    ## "quality of life" grounds to mesh:D011788, INDRA type "other" -> NamedThing
    node_set, edge_set = _parse(WIKI)
    assert "mesh:D011788" not in node_set.nodes
    assert all(n[":LABEL"] != "biolink:NamedThing" for n in node_set.nodes.values())


def test_every_label_is_a_biolink_category():
    node_set, _ = _parse(WIKI)
    assert node_set.nodes
    assert all(is_valid_category(n[":LABEL"]) for n in node_set.nodes.values())


def test_missing_or_empty_fields_add_nothing():
    node_set, edge_set = _parse({"title": None, "markdown": ""})
    assert len(node_set) == 0
    assert len(edge_set) == 0


def test_wiki_nodes_are_marked_grounded():
    ## like every other grounded node, so a `grounded` filter does not drop wiki entities
    node_set, _ = _parse(WIKI)
    node = node_set["mesh:D009456"]
    assert node["grounded:boolean"] == "true"
    assert node["raw_label"] == "wiki_mention"


def test_wiki_text_disambiguates_acronyms():
    ## out of context "MRS" grounds to the gene MROS; the wiki says it is a scan, so no gene
    wiki = {"markdown": "We measure cortical GABA with Magnetic Resonance Spectroscopy (MRS) in children with NF1."}
    _, edge_set = _parse(wiki)
    assert not any(e[":END_ID"] == "hgnc:14595" for e in edge_set.edges.values())
    assert "syn1_chebi:16865:biolink:mentions" in edge_set.edges  ## GABA is still found
