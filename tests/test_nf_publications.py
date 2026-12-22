from unittest import mock

import pandas
import pytest

from dglink import EdgeSet, NodeSet
from dglink.portals.nf_data_portal import publications
from dglink.portals.nf_data_portal.constants import EDGE_ATTRIBUTES, NODE_ATTRIBUTES
from dglink.portals.nf_data_portal.utils import _investigator_orcids as REAL_INVESTIGATOR_ORCIDS
from dglink.portals.nf_data_portal.publications import (
    _normalize_publication_id,
    get_publications,
    parse_publication_nodes,
)

PUB = {
    "pmid": "12345",
    "doi": "https://dx.doi.org/10.1038/nature123",
    "title": "A study of NF1",
    "year": 2020,
    "studyId": ["syn111"],
    "author": ["Jane Smith", "Other"],
    "journal": ["Nature"],
    "fundingAgency": ["CTF"],
    "diseaseFocus": ["Neurofibromatosis type 1"],
    "manifestation": [],
}


def _sets():
    return NodeSet(attributes=NODE_ATTRIBUTES), EdgeSet(attributes=EDGE_ATTRIBUTES)


@pytest.mark.parametrize(
    "value, namespace, curie",
    [
        ("12345", "pmid", "pubmed:12345"),
        ("PMID: 12345", "pmid", "pubmed:12345"),
        (12345, "pmid", "pubmed:12345"),  ## numeric PMIDs used to crash
        ("10.1038/nature123", "doi", "doi:10.1038/nature123"),
        ("https://doi.org/10.1038/nature123", "doi", "doi:10.1038/nature123"),
        ("https://dx.doi.org/10.1038/nature123", "doi", "doi:10.1038/nature123"),  ## used to be rejected
        ("doi: 10.1038/nature123", "doi", "doi:10.1038/nature123"),
    ],
)
def test_normalize_publication_id(value, namespace, curie):
    got_curie, iri = _normalize_publication_id(value, namespace)
    assert got_curie == curie
    assert iri == f"https://bioregistry.io/{curie}"


@pytest.mark.parametrize("value", [None, "", "No DOI", "not a pmid"])
def test_normalize_publication_id_rejects_bad_values(value):
    assert _normalize_publication_id(value, "doi") == (None, None)


def test_normalize_publication_id_unknown_namespace():
    with pytest.raises(ValueError):
        _normalize_publication_id("12345", "pubmed")


def test_publication_node_prefers_pmid():
    node_set, _ = _sets()
    node_set, curie = parse_publication_nodes(PUB, node_set)
    assert curie == "pubmed:12345"
    node = node_set[curie]
    assert node[":LABEL"] == "biolink:Publication"
    assert node["raw_label"] == "publication"
    assert node["doi"] == "https://bioregistry.io/doi:10.1038/nature123"
    assert node["diseaseFocus:string[]"] == {"Neurofibromatosis type 1"}


def test_publication_without_ids_is_skipped():
    node_set, _ = _sets()
    node_set, curie = parse_publication_nodes({**PUB, "pmid": None, "doi": "No DOI"}, node_set)
    assert curie is None
    assert len(node_set) == 0


## tools db publications use their own field names
TOOLS_PUB = {
    "pmid": "PMID:777",
    "doi": "https://www.doi.org/10.1000/tools",
    "publicationTitle": "A cell line paper",
    "year": None,
    "publicationDate": "1999-06-08",
    "authors": ["Harada M"],
    "journal": "Acta Medica Okayama",
}


def _run(rows, project_ids=None, tools_rows=()):
    tables = {
        publications.PORTAL_PUBLICATIONS_TABLE: pandas.DataFrame(rows),
        publications.TOOLS_PUBLICATIONS_TABLE: pandas.DataFrame(list(tools_rows), columns=list(TOOLS_PUB)),
    }

    def query(sql):
        result = mock.MagicMock()
        result.asDataFrame.return_value = next(df for t, df in tables.items() if t in sql)
        return result

    with mock.patch.object(publications.syn, "tableQuery", side_effect=query):
        return get_publications(*_sets(), project_ids=project_ids, write_set=False)


def test_get_publications_edges():
    node_set, edge_set = _run([PUB])
    pub = "pubmed:12345"
    ## study -> publication edge comes from the publications source
    edge = edge_set["syn111_pubmed:12345:biolink:has_part"]
    assert edge["source:string[]"] == {"publications"}
    assert edge["raw_type:string[]"] == {"studyId"}
    assert f"{pub}_nfdataportal:author_jane_smith:biolink:has_author" in edge_set.edges
    ## journal is a property, not a node
    assert node_set[pub]["journal"] == "Nature"
    assert not any(n[":LABEL"] == "biolink:Agent" and n["name"] == "Nature" for n in node_set.nodes.values())
    assert f"{pub}_nfdataportal:agent_ctf:biolink:related_to_at_instance_level" in edge_set.edges
    assert f"{pub}_mesh:D009456:biolink:related_to_at_instance_level" in edge_set.edges
    ## placeholder author is not a node
    assert "nfdataportal:author_other" not in node_set.nodes


def test_authors_do_not_merge_with_funders():
    node_set, _ = _run([{**PUB, "author": ["CTF"], "fundingAgency": ["CTF"]}])
    assert node_set["nfdataportal:author_ctf"]["raw_label"] == "author"
    assert node_set["nfdataportal:agent_ctf"]["raw_label"] == "fundingAgency"


def test_project_ids_only_filter_study_links():
    ## every publication is kept, but only links to the requested studies are made
    other = {**PUB, "pmid": "999", "studyId": ["syn999"]}
    node_set, edge_set = _run([PUB, other], project_ids=["syn111"])
    assert {"pubmed:12345", "pubmed:999"} <= set(node_set.nodes)
    assert "syn999" not in node_set.nodes
    assert "syn111_pubmed:12345:biolink:has_part" in edge_set.edges
    assert not any(e[":END_ID"] == "pubmed:999" and e[":TYPE"] == "biolink:has_part" for e in edge_set.edges.values())


def test_tools_db_publication_is_added():
    node_set, edge_set = _run([], tools_rows=[TOOLS_PUB])
    node = node_set["pubmed:777"]
    assert node["name"] == "A cell line paper"
    assert node["year"] == "1999"  ## from the publication date
    assert node["source:string[]"] == {"publications", "tools"}
    assert node["journal"] == "Acta Medica Okayama"
    ## no author nodes from the tools db
    assert set(node_set.nodes) == {"pubmed:777"}
    assert len(edge_set) == 0


def test_paper_in_both_tables_is_one_node_with_portal_fields():
    in_both = {**TOOLS_PUB, "pmid": "PMID:12345", "publicationTitle": "Tools db title"}
    node_set, edge_set = _run([PUB], tools_rows=[in_both])
    node = node_set["pubmed:12345"]
    assert node["name"] == "A study of NF1"
    assert node["year"] == 2020
    assert node["journal"] == "Nature"
    ## the portal authors are kept
    assert "pubmed:12345_nfdataportal:author_jane_smith:biolink:has_author" in edge_set.edges
    assert node["source:string[]"] == {"publications", "tools"}


def test_tools_db_publication_without_ids_adds_nothing():
    ## used to make edges starting at None
    node_set, edge_set = _run([], tools_rows=[{**TOOLS_PUB, "pmid": None, "doi": None}])
    assert len(node_set) == 0
    assert len(edge_set) == 0


def test_author_with_known_orcid_gets_orcid_id(investigator_orcids):
    ## the tools db lists "Jane A. Smith"; the slug ignores punctuation, so "Jane A Smith" matches
    investigator_orcids["jane_a_smith"] = "orcid:0000-0002-1825-0097"
    node_set, edge_set = _run([{**PUB, "author": ["Jane A Smith", "John Doe"]}])
    node = node_set["orcid:0000-0002-1825-0097"]
    assert node["name"] == "Jane A Smith"
    assert node["iri"] == "https://bioregistry.io/orcid:0000-0002-1825-0097"
    assert node["orcid_source"] == "nf_tools_investigator_name_match"
    assert "pubmed:12345_orcid:0000-0002-1825-0097:biolink:has_author" in edge_set.edges
    ## no ORCID known: the usual author id, with no ORCID source
    assert node_set["nfdataportal:author_john_doe"]["orcid_source"] in ("", None)


def test_investigator_orcid_lookup(monkeypatch):
    from dglink.portals.nf_data_portal import utils

    rows = pandas.DataFrame(
        {
            "investigatorName": ["Christine A. Pratilas", "Ratner", None, "No Orcid Person"],
            "orcid": ["0000-0002-7116-0605", "0000-0001-5030-9354", "0000-0000-0000-0001", None],
        }
    )
    query = mock.MagicMock()
    query.asDataFrame.return_value = rows
    monkeypatch.setattr(utils, "syn", mock.MagicMock(tableQuery=mock.MagicMock(return_value=query)))
    ## the conftest fixture replaces the cached function; test the real (uncached) one
    orcids = REAL_INVESTIGATOR_ORCIDS.__wrapped__()
    ## single-token names and rows without a name or ORCID are skipped
    assert orcids == {"christine_a_pratilas": "orcid:0000-0002-7116-0605"}
