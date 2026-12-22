"""NF file listing: files view as the index, folder walks to fill gaps (utils.list_nf_study_files)."""
from datetime import datetime, timedelta, timezone
from unittest import mock

import pandas
import polars as pl
import pytest

from dglink.portals.nf_data_portal import utils

NOW = datetime(2026, 12, 16, tzinfo=timezone.utc)


def view_df(rows):
    """A files-view query result (pandas, as syn.tableQuery(...).asDataFrame() returns it)."""
    cols = ["id", "name", "studyId", "projectId", "parentId", "fileFormat", "dataType",
            "dataFileSizeBytes", "modifiedOn", "currentVersion"]
    return pandas.DataFrame([{c: r.get(c) for c in cols} for r in rows], columns=cols)


def walk_df(rows):
    return pl.DataFrame(rows, schema=utils.WALK_SCHEMA, orient="row")


@pytest.fixture
def reports(tmp_path, monkeypatch):
    """Point the listing caches at a temp dir; clear the per-process view memo."""
    monkeypatch.setattr(utils, "REPORT_PATH", str(tmp_path))
    utils.list_files_from_view.cache_clear()
    yield tmp_path
    utils.list_files_from_view.cache_clear()


## --- view frame ----------------------------------------------------------------

def test_view_frame_attributes_by_study_and_falls_back_to_project():
    v = utils._view_frame(view_df([
        # kept in another Synapse project, linked to its study only by studyId
        {"id": "syn5714965", "name": "matrix.txt", "studyId": "syn4939874", "projectId": "syn4940963",
         "currentVersion": 2.0, "modifiedOn": 1777507200000, "dataFileSizeBytes": 2496784.0},
        {"id": "syn2", "name": "b.csv", "studyId": None, "projectId": "syn100"},
    ]))
    rows = {r["file_syn_id"]: r for r in v.iter_rows(named=True)}
    assert rows["syn5714965"]["project_syn_id"] == "syn4939874"
    assert rows["syn5714965"]["synapse_project_id"] == "syn4940963"
    assert rows["syn5714965"]["version"] == "2"
    assert rows["syn5714965"]["size_bytes"] == 2496784
    assert rows["syn2"]["project_syn_id"] == "syn100"
    assert set(v["source"]) == {"view"}


## --- merge ------------------------------------------------------------------------

def test_merge_keeps_walk_only_files_and_marks_both():
    view = utils._view_frame(view_df([
        {"id": "syn1", "name": "a.csv", "studyId": "syn100", "projectId": "syn100"},
        {"id": "syn9", "name": "x.txt", "studyId": "syn100", "projectId": "syn999"},
    ]))
    walk = walk_df([("syn100", "syn1", "a.csv"), ("syn100", "syn2", "unannotated.tsv"),
                    ("syn100", "syn2", "unannotated.tsv"), ("syn100", "", "")])
    m = utils._merge_listings(view, walk, ["syn100"])
    src = dict(zip(m["file_syn_id"], m["source"]))
    assert src == {"syn1": "both", "syn2": "walk", "syn9": "view"}
    assert m.height == 3  # duplicate walk rows and the empty locked-project row dropped


def test_merge_view_study_outside_request_falls_back_to_walk_project():
    view = utils._view_frame(view_df([{"id": "syn1", "name": "a.csv", "studyId": "synNotNF",
                                       "projectId": "syn100"}]))
    walk = walk_df([("syn100", "syn1", "a.csv")])
    m = utils._merge_listings(view, walk, ["syn100"])
    assert m.to_dicts()[0]["project_syn_id"] == "syn100"
    assert m.to_dicts()[0]["source"] == "walk"


## --- staleness ------------------------------------------------------------------

def test_stale_projects():
    view = utils._view_frame(view_df([
        {"id": "syn1", "name": "a.csv", "studyId": "syn100", "projectId": "syn100"},
        {"id": "syn3", "name": "new.csv", "studyId": "syn200", "projectId": "syn200"},
    ]))
    walk = walk_df([("syn100", "syn1", "a.csv"), ("syn200", "syn2", "b.csv"), ("syn300", "syn4", "c.csv")])
    state = {"syn100": NOW - timedelta(days=1), "syn200": NOW - timedelta(days=1),
             "syn300": NOW - timedelta(days=40)}
    stale = utils._stale_projects(["syn100", "syn200", "syn300", "syn400"], walk, view, state, NOW,
                                  max_age_days=30)
    # syn200: the view has a file its walk lacks; syn300: too old; syn400: never walked
    assert stale == ["syn200", "syn300", "syn400"]


def test_recrawl_replaces_rows_and_records_time(reports, monkeypatch):
    old =walk_df([("syn100", "syn1", "gone.csv"), ("syn200", "syn5", "other.csv")])
    old.write_csv(reports / "project_files.tsv", separator="\t")
    monkeypatch.setattr(utils, "walk", lambda **kw: [("", "", [("a.csv", "syn1"), ("b.csv", "syn2")])])
    monkeypatch.setattr(utils.syn, "getWiki", lambda pid: None)
    out = utils.crawl_project_files("syn100")
    assert sorted(out.filter(pl.col("project_syn_id") == "syn100")["file_name"]) == ["a.csv", "b.csv"]
    assert out.filter(pl.col("project_syn_id") == "syn200").height == 1  # other projects untouched
    state = utils._load_crawl_state()
    assert set(state) == {"syn100", "syn200"}  # syn200 seeded from the old cache
    assert state["syn100"] > state["syn200"] - timedelta(seconds=1)


def test_list_nf_study_files_walks_only_stale(reports, monkeypatch):
    walk_df([("syn100", "syn1", "a.csv")]).write_csv(reports / "project_files.tsv", separator="\t")
    utils._save_crawl_state({"syn100": datetime.now(timezone.utc)})
    query = mock.MagicMock()
    query.asDataFrame.return_value = view_df([
        {"id": "syn1", "name": "a.csv", "studyId": "syn100", "projectId": "syn100"},
        {"id": "syn7", "name": "n.csv", "studyId": "syn200", "projectId": "syn200"},
    ])
    monkeypatch.setattr(utils.syn, "tableQuery", lambda q: query)
    monkeypatch.setattr(utils.syn, "getWiki", lambda pid: None)
    walked = []

    def fake_walk(syn, synId, includeTypes):
        walked.append(synId)
        return [("", "", [("n.csv", "syn7"), ("raw.tsv", "syn8")])]

    monkeypatch.setattr(utils, "walk", fake_walk)
    m = utils.list_nf_study_files(["syn100", "syn200"])
    assert walked == ["syn200"]  # syn100 is fresh and complete
    assert dict(zip(m["file_syn_id"], m["source"])) == {"syn1": "both", "syn7": "both", "syn8": "walk"}


## --- downloads -----------------------------------------------------------------

def test_plan_downloads(tmp_path):
    kept, stale_copy = tmp_path / "kept.csv", tmp_path / "changed.csv"
    kept.write_text("x")
    stale_copy.write_text("x")
    tab = pl.DataFrame({
        "project_syn_id": ["s"] * 5,
        "file_syn_id": ["syn1", "syn2", "syn3", "syn4", "syn5"],
        "file_name": ["a.csv"] * 5,
        "synapse_project_id": ["s"] * 5,
        "version": ["1", "3", "1", None, "1"],
        "modified_on": [None] * 5,
        "size_bytes": [None] * 5,
        "source": ["view"] * 5,
    }, schema=utils.LISTING_SCHEMA)
    prev = pl.DataFrame({
        "file_syn_id": ["syn1", "syn2", "syn3", "syn4"],
        "file_path": [str(kept), str(stale_copy), None, str(tmp_path / "deleted.csv")],
        "version": ["1", "2", "1", None],
    })
    out = {r["file_syn_id"]: r for r in utils._plan_downloads(tab, prev).iter_rows(named=True)}
    assert out["syn1"]["file_path"] == str(kept) and not out["syn1"]["needs_download"]  # unchanged
    assert out["syn2"]["needs_download"] and out["syn2"]["file_path"] is None  # new version
    assert not out["syn3"]["needs_download"]  # failed before: not retried by default
    assert out["syn4"]["needs_download"]  # local copy gone
    assert out["syn5"]["needs_download"]  # new file
    retry = {r["file_syn_id"]: r for r in utils._plan_downloads(tab, prev, retry_failed=True).iter_rows(named=True)}
    assert retry["syn3"]["needs_download"]


def test_plan_downloads_old_cache_without_versions(tmp_path):
    f = tmp_path / "a.csv"
    f.write_text("x")
    tab = pl.DataFrame({"project_syn_id": ["s"], "file_syn_id": ["syn1"], "file_name": ["a.csv"],
                        "synapse_project_id": ["s"], "version": ["4"], "modified_on": ["1"],
                        "size_bytes": [None], "source": ["view"]}, schema=utils.LISTING_SCHEMA)
    prev = pl.DataFrame({"project_syn_id": ["s"], "file_syn_id": ["syn1"], "file_name": ["a.csv"],
                         "file_path": [str(f)]})
    out = utils._plan_downloads(tab, prev).to_dicts()[0]
    assert out["file_path"] == str(f) and not out["needs_download"]
