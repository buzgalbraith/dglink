from .constants import syn, NF_DATA_PORTAL_CACHE_DIR, NF_CURIE_PREFIX, NF_PLACEHOLDER_VALUES, NF_LABEL_TO_BIOLINK, \
    NF_GROUND_FIELD_CATEGORIES, NF_GROUNDING_MIN_SPAN_FRACTION, NF_UNGROUNDED_CATEGORY, \
    NF_KG_SCHEMA, NF_STUDIES_BASE_URL, NF_OWN_NAMESPACE_FIELDS, NF_TOOLS_TABLE, NF_PERSON_FIELDS, \
    NF_STUDIES_TABLE, NF_TABULAR_FILE_TYPES, NF_TXT_EXCLUDE_NAME_TERMS, NF_DOWNLOAD_TIMEOUT_SECONDS, \
    NF_FILES_VIEW, NF_FILES_VIEW_COLUMNS, NF_CRAWL_MAX_AGE_DAYS
from dglink.core.constants import DGLINK_CACHE, REPORT_PATH
from dglink.core.tabular_data import select_tabular_file_names
from dglink.core import _is_empty
from dglink.core.utils import call_with_timeout
from dglink import NodeSet, EdgeSet
from dglink.core.grounding import ground_entity, slugify
from dglink.core.timing import TIMER

from bioregistry import normalize_curie, get_bioregistry_iri


import polars as pl
import pandas
from synapseutils import walk
from synapseclient.models import File

import os
import re
import shutil
import json
from datetime import datetime, timezone
from pathlib import Path
import asyncio
from typing import Iterator, Union, Tuple
from functools import lru_cache
import tqdm
import logging 

logger = logging.getLogger(__name__)

SYNAPSE_ID = re.compile(r"syn\d+")
SOURCE_TO_HEAD = {
    'metadata' : 'Project',
    'publications' : 'publication',
    'tools' : 'tool',
}


NF_STUDIES_LATEST = "all_nf_studies.tsv"
# The version_tag of the last get_all_nf_studies call, so _studies_table reads the same table
_ACTIVE_STUDIES_TAG: dict = {"tag": None}


def _studies_file(version_tag: str | None = None) -> str:
    """Return the cache path of the NF studies table, pinned under ``version_tag`` if given."""
    name = f"all_nf_studies_{version_tag}.tsv" if version_tag else NF_STUDIES_LATEST
    return os.path.join(DGLINK_CACHE, name)


def download_all_nf_studies(path: str | None = None) -> str:
    """Query the NF Data Portal studies table and save it as a TSV; return its path."""
    path = path or _studies_file()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    df = syn.tableQuery(f"SELECT * FROM {NF_STUDIES_TABLE}").asDataFrame()
    df.to_csv(path, sep="\t", index=False)
    logger.info(f"Pulled {len(df)} NF studies from {NF_STUDIES_TABLE} to {path}")
    return path


@lru_cache(maxsize=None)
def _nf_studies_path(version_tag: str | None = None) -> str:
    """Return the path of the NF studies table to use in this process.

    The table is queried fresh once per process (cached here, so every caller in one build
    sees the same pull); the portal adds and withdraws studies, and a cached copy that was
    never refreshed once left 65 studies out of the graph. With ``version_tag`` the table is
    pinned: an existing ``all_nf_studies_<tag>.tsv`` is reused as is, otherwise the fresh pull
    is saved under that name. If the query fails, the last saved copy is used with a warning.
    """
    if version_tag and os.path.exists(_studies_file(version_tag)):
        logger.info(f"Using pinned NF studies table {_studies_file(version_tag)}")
        return _studies_file(version_tag)
    try:
        path = download_all_nf_studies()
    except Exception as e:
        path = _studies_file()
        if not os.path.exists(path):
            raise
        logger.warning(
            f"Could not query {NF_STUDIES_TABLE} ({e}); falling back to the saved copy {path} "
            f"from {datetime.fromtimestamp(os.path.getmtime(path)):%Y-%m-%d}, which may be stale."
        )
        return path
    if version_tag:
        shutil.copyfile(path, _studies_file(version_tag))
        return _studies_file(version_tag)
    return path


def get_all_nf_studies(version_tag: str | None = None):
    """Return the ids of all studies on the NF Data Portal.

    The studies table is queried fresh (once per process); see _nf_studies_path for
    pinning a version with ``version_tag`` and for the offline fallback.
    """
    _ACTIVE_STUDIES_TAG["tag"] = version_tag
    return pandas.read_csv(_nf_studies_path(version_tag), sep="\t")["studyId"].to_list()


def save_nf_studies_snapshot(out_dir: str, version_tag: str | None = None) -> str:
    """Copy the studies table this process used next to a graph build, so the build's study
    list is on record (benchmark gold should be built from the same file)."""
    src = _nf_studies_path(version_tag)
    os.makedirs(out_dir, exist_ok=True)
    dst = os.path.join(out_dir, "studies_snapshot.tsv")
    shutil.copyfile(src, dst)
    n = len(pandas.read_csv(src, sep="\t"))
    meta = {
        "table": NF_STUDIES_TABLE,
        "source_file": src,
        "pulled_at": datetime.fromtimestamp(os.path.getmtime(src), timezone.utc).isoformat(),
        "n_studies": n,
        "version_tag": version_tag,
    }
    with open(os.path.join(out_dir, "studies_snapshot.meta.json"), "w") as f:
        json.dump(meta, f, indent=2)
    return dst


@lru_cache(maxsize=1)
def _studies_table() -> dict:
    """Return the rows of the NF studies table by studyId.

    Names and summaries are not in the project metadata. The table is loaded
    on first use, from the same table as the last get_all_nf_studies call.
    """
    df = pandas.read_csv(_nf_studies_path(_ACTIVE_STUDIES_TAG["tag"]), sep="\t")
    return {row["studyId"]: row for row in df.to_dict("records")}


def safe_download(syn_id:str, timeout_seconds:float=NF_DOWNLOAD_TIMEOUT_SECONDS)->str|None:
    """Download a file from the NF Data Portal, returning None on failure.

    A download that has not finished after ``timeout_seconds`` counts as a
    failure: synapseclient can hang forever on connections the server has
    closed, which would otherwise stall the whole crawl.
    """
    try:
        with TIMER.stage("download"):
            entity = call_with_timeout(
                syn.get, timeout_seconds, syn_id, ifcollision="keep.local"
            ) # Keep local file if already downloaded ie do not re-download.
        # syn.get can return no path, e.g. when its cache index points at a copy
        # outside the Synapse cache ("Found existing file at ..., skipping download")
        if not entity.path or not os.path.exists(entity.path):
            TIMER.add("download", failed=1, no_path=1)
            logger.warning(f"Could not download file {syn_id}: syn.get returned no local path ({entity.path})")
            return None
        try:
            TIMER.add("download", files=1, bytes=os.path.getsize(entity.path))
        except OSError:
            TIMER.add("download", files=1)
        return entity.path
    except TimeoutError:
        TIMER.add("download", failed=1, timed_out=1)
        logger.warning(f"Gave up on file {syn_id}: download did not finish in {timeout_seconds}s")
        return None
    except Exception:
        TIMER.add("download", failed=1)
        logger.warning(f"Could not download file {syn_id}", exc_info=True)
        return None

def fetch_nf_tabular_files(download: bool = True, retry_failed: bool = False,
                           refresh_walks: bool = True) -> pl.DataFrame:
    """Return all tabular files from the NF Data Portal, downloading the new ones.

    The listing is rebuilt on every call (list_nf_study_files). Downloads are
    incremental against the previous ``tabular_file_paths.tsv``: a file keeps its
    local copy unless its Synapse version or modifiedOn changed, or the copy is
    gone. Files that are new to the listing are downloaded.

    Parameters
    ----------
    download :
        If False, a dry run: nothing is downloaded and the cache is not written;
        the returned frame has a ``needs_download`` column.
    retry_failed :
        Also retry files whose earlier download failed (no file_path in the
        previous cache). Off by default: most are access-restricted, and each
        timed-out retry costs up to NF_DOWNLOAD_TIMEOUT_SECONDS.
    refresh_walks :
        Redo stale folder walks before listing (list_nf_study_files). False uses
        the cached walks as they are.

    Returns
    -------
    pl.DataFrame
        The tabular files of all projects, with the paths they were downloaded
        to: project_syn_id, file_syn_id, file_name, file_path, version,
        modified_on, synapse_project_id, source.
    """
    output_path: str = os.path.join(NF_DATA_PORTAL_CACHE_DIR, 'tabular_file_paths.tsv')
    with TIMER.stage("crawl_file_listing"):
        files = list_nf_study_files(project_ids=get_all_nf_studies(), refresh_walks=refresh_walks)
    # .txt is kept too, except pipeline log/QC output (matched by file name)
    tab = select_tabular_file_names(
        files,
        file_types=NF_TABULAR_FILE_TYPES,
        txt_exclude_terms=NF_TXT_EXCLUDE_NAME_TERMS,
    )
    if os.path.exists(output_path):
        prev = pl.read_csv(output_path, separator='\t', infer_schema_length=0)
    else:
        prev = pl.DataFrame(schema={"file_syn_id": pl.String})
    tab = _plan_downloads(tab, prev, retry_failed=retry_failed)
    n_new = int(tab["needs_download"].sum())
    TIMER.add("download", reused=len(tab) - n_new, to_download=n_new)
    logger.info(f"{len(tab)} tabular files: {len(tab) - n_new} kept from cache, {n_new} to download")
    if not download:
        return tab
    paths = [safe_download(f) if need else p for f, need, p in
             zip(tab["file_syn_id"], tab["needs_download"], tab["file_path"])]
    tab = tab.with_columns(file_path=pl.Series(paths, dtype=pl.String)).drop("needs_download")
    os.makedirs(NF_DATA_PORTAL_CACHE_DIR, exist_ok=True)
    if os.path.exists(output_path):
        shutil.copy(output_path, f"{output_path}.prev")
    tab.write_csv(output_path, separator='\t')
    return tab


def _plan_downloads(tab: pl.DataFrame, prev: pl.DataFrame, retry_failed: bool = False) -> pl.DataFrame:
    """Join the listing with the previous download cache and decide what to fetch.

    Adds ``file_path`` (the kept local copy, or null) and ``needs_download``.
    A cached copy is kept when it still exists and neither the version nor
    modifiedOn changed (a cache without those columns counts as unchanged).
    """
    keep = [c for c in ("file_syn_id", "file_path", "version", "modified_on") if c in prev.columns]
    prev = (prev.select(keep).unique(subset="file_syn_id", keep="last")
            .rename({c: f"prev_{c}" for c in keep if c != "file_syn_id"}))
    for c in ("prev_file_path", "prev_version", "prev_modified_on"):
        if c not in prev.columns:
            prev = prev.with_columns(pl.lit(None, dtype=pl.String).alias(c))
    out = tab.join(prev, on="file_syn_id", how="left")
    seen = set(prev["file_syn_id"].to_list())
    on_disk = [bool(p) and os.path.exists(p) for p in out["prev_file_path"]]
    rows = zip(out["file_syn_id"], on_disk, out["version"].cast(pl.String), out["prev_version"],
               out["modified_on"].cast(pl.String), out["prev_modified_on"])
    paths, need = [], []
    for (fid, exists, ver, pver, mod, pmod), ppath in zip(rows, out["prev_file_path"]):
        changed = bool(ver and pver and ver != pver) or bool(mod and pmod and mod != pmod)
        if exists and not changed:
            paths.append(ppath); need.append(False)
        else:
            paths.append(None)
            need.append(fid not in seen or bool(ppath) or retry_failed)
    return (out.drop(["prev_file_path", "prev_version", "prev_modified_on"])
            .with_columns(file_path=pl.Series(paths, dtype=pl.String),
                          needs_download=pl.Series(need, dtype=pl.Boolean))
            .select(["project_syn_id", "file_syn_id", "file_name", "file_path", "version",
                     "modified_on", "synapse_project_id", "source", "needs_download"]))


def get_tabular_iterator(project_list: list, refresh_walks: bool = True) -> Iterator:
    """Return a 2D iterator of project ids and their associated file paths.

    ``refresh_walks`` is passed to fetch_nf_tabular_files (False: list from the files
    view and the cached folder walks, without redoing stale walks).
    """
    # Get a list of tabular files and download if need be
    tabular_files = fetch_nf_tabular_files(refresh_walks=refresh_walks)
    # Filter for files that could be downloaded and format the col names
    tabular_files = tabular_files.filter(pl.col("file_path").is_not_null()).select(
        ['project_syn_id','file_path', 'file_syn_id', ]
    ).rename(
        {'file_syn_id':'file_id', 'file_path':'file_paths'}
    )
    # Group by project id.
    project_files = tabular_files.group_by("project_syn_id", maintain_order=True).agg(
    [pl.col("file_paths"), pl.col("file_id")]
    )
    # Filter for only desired project id.
    project_files = project_files.filter(pl.col('project_syn_id').is_in(project_list))
    return project_files.iter_rows()


# ---------------------------------------------------------------------- file listing
# The files view is the index (one query; files attributed to their study by the studyId
# annotation, so files kept in another Synapse project are found). Folder walks of each
# study's own project add the unannotated files the view does not list; a walk is redone
# when stale (see _stale_projects).
WALK_SCHEMA = pl.Schema(
    [("project_syn_id", pl.String), ("file_syn_id", pl.String), ("file_name", pl.String)]
)
LISTING_SCHEMA = pl.Schema(
    [("project_syn_id", pl.String), ("file_syn_id", pl.String), ("file_name", pl.String),
     ("synapse_project_id", pl.String), ("version", pl.String), ("modified_on", pl.String),
     ("size_bytes", pl.Int64), ("source", pl.String)]
)


def _walk_cache_path() -> str:
    return os.path.join(REPORT_PATH, "project_files.tsv")


def _crawl_state_path() -> str:
    return os.path.join(REPORT_PATH, "project_crawl_state.tsv")


def _view_cache_path() -> str:
    return os.path.join(REPORT_PATH, "nf_files_view.tsv")


def _str_or_none(x) -> str | None:
    """A view cell as a string; NaN, None and "" become None, 2.0 becomes "2"."""
    if x is None or (isinstance(x, float) and x != x) or x == "":
        return None
    if isinstance(x, float) and x.is_integer():
        return str(int(x))
    return str(x)


def _view_frame(df: pandas.DataFrame) -> pl.DataFrame:
    """Turn a files-view query result into the listing schema (source "view")."""
    rows = []
    for r in df.to_dict("records"):
        fid = _str_or_none(r.get("id"))
        if not fid:
            continue
        project = _str_or_none(r.get("projectId"))
        size = _str_or_none(r.get("dataFileSizeBytes"))
        rows.append({
            "project_syn_id": _str_or_none(r.get("studyId")) or project,
            "file_syn_id": fid,
            "file_name": _str_or_none(r.get("name")),
            "synapse_project_id": project,
            "version": _str_or_none(r.get("currentVersion")),
            "modified_on": _str_or_none(r.get("modifiedOn")),
            "size_bytes": int(size) if size and size.isdigit() else None,
            "source": "view",
        })
    return pl.from_dicts(rows, schema=LISTING_SCHEMA).unique(subset="file_syn_id", keep="first")


@lru_cache(maxsize=1)
def list_files_from_view() -> pl.DataFrame:
    """Return every file in the NF files view (NF_FILES_VIEW), queried once per process.

    The result is also written to reports/nf_files_view.tsv for inspection.
    """
    with TIMER.stage("list_files_view"):
        query = syn.tableQuery(
            f"SELECT {', '.join(NF_FILES_VIEW_COLUMNS)} FROM {NF_FILES_VIEW} WHERE type='file'"
        )
        view = _view_frame(query.asDataFrame())
    os.makedirs(REPORT_PATH, exist_ok=True)
    view.write_csv(_view_cache_path(), separator="\t")
    TIMER.add("list_files_view", files=len(view))
    return view


def load_known_files_df() -> pl.DataFrame:
    """Load the cached folder walks (project_files.tsv).

    Returns
    -------
    pl.DataFrame
        DataFrame with columns: project_syn_id, file_syn_id, file_name. An
        empty DataFrame with this schema if the cache file doesn't exist.
    """
    os.makedirs(REPORT_PATH, exist_ok=True)
    if os.path.exists(_walk_cache_path()):
        return pl.read_csv(_walk_cache_path(), schema=WALK_SCHEMA, separator="\t")
    return pl.DataFrame(schema=WALK_SCHEMA)


def _load_crawl_state() -> dict[str, datetime]:
    """Return {project id: time of its last walk}.

    Projects walked before the state file existed get the walk cache's
    modification time.
    """
    if os.path.exists(_crawl_state_path()):
        df = pl.read_csv(_crawl_state_path(), separator="\t", infer_schema_length=0)
        return {p: datetime.fromisoformat(t) for p, t in zip(df["project_syn_id"], df["crawled_at"])}
    if os.path.exists(_walk_cache_path()):
        seeded = datetime.fromtimestamp(os.path.getmtime(_walk_cache_path()), tz=timezone.utc)
        return {p: seeded for p in load_known_files_df()["project_syn_id"].unique().to_list() if p}
    return {}


def _save_crawl_state(state: dict[str, datetime]) -> None:
    os.makedirs(REPORT_PATH, exist_ok=True)
    pl.DataFrame({"project_syn_id": list(state), "crawled_at": [t.isoformat() for t in state.values()]},
                 schema={"project_syn_id": pl.String, "crawled_at": pl.String}
                 ).sort("project_syn_id").write_csv(_crawl_state_path(), separator="\t")


def _stale_projects(project_ids: list, walk: pl.DataFrame, view: pl.DataFrame,
                    state: dict[str, datetime], now: datetime,
                    max_age_days: float = NF_CRAWL_MAX_AGE_DAYS) -> list:
    """Return the projects whose folder walk must be redone.

    A project is stale if it was never walked, its walk is older than
    ``max_age_days``, or the view lists files in that Synapse project which the
    walks have not seen.
    """
    walked_files = set(walk["file_syn_id"].drop_nulls().to_list())
    missing_in = set(
        view.filter(~pl.col("file_syn_id").is_in(walked_files))["synapse_project_id"].drop_nulls().to_list()
    )
    stale = []
    for pid in project_ids:
        t = state.get(pid)
        if t is None or (now - t).total_seconds() > max_age_days * 86400 or pid in missing_in:
            stale.append(pid)
    return stale


def _merge_listings(view: pl.DataFrame, walk: pl.DataFrame, project_ids: list) -> pl.DataFrame:
    """Union of the view and the walks for the given studies, one row per file.

    A file in both keeps the view's study (studyId) and gets source "both"; a
    view file whose study is not among ``project_ids`` falls back to the walk's
    project, if the walk found it.
    """
    ids = list(project_ids)
    v = view.filter(pl.col("project_syn_id").is_in(ids))
    w = (walk.filter(pl.col("file_syn_id").is_not_null() & (pl.col("file_syn_id") != ""))
         .unique(subset="file_syn_id", keep="first")
         .with_columns(synapse_project_id=pl.col("project_syn_id"), version=pl.lit(None, pl.String),
                       modified_on=pl.lit(None, pl.String), size_bytes=pl.lit(None, pl.Int64),
                       source=pl.lit("walk"))
         .select(list(LISTING_SCHEMA)))
    walk_ids = set(w["file_syn_id"].to_list())
    v = v.with_columns(source=pl.when(pl.col("file_syn_id").is_in(walk_ids)).then(pl.lit("both"))
                       .otherwise(pl.col("source")))
    w = w.filter(~pl.col("file_syn_id").is_in(v["file_syn_id"].to_list()) & pl.col("project_syn_id").is_in(ids))
    return pl.concat([v, w]).sort(["project_syn_id", "file_syn_id"])


def list_nf_study_files(project_ids: list, refresh_walks: bool = True) -> pl.DataFrame:
    """Return every known file of the given NF studies.

    The files view is the index; folder walks of each study's project add the
    files it misses, and stale walks are redone first (unless
    ``refresh_walks`` is False).

    Returns
    -------
    pl.DataFrame
        One row per file, LISTING_SCHEMA: project_syn_id (the study),
        file_syn_id, file_name, synapse_project_id (where the file lives),
        version, modified_on, size_bytes, source ("view", "walk" or "both").
    """
    ids = list(dict.fromkeys(project_ids))
    view = list_files_from_view()
    walk = load_known_files_df()
    if refresh_walks:
        state = _load_crawl_state()
        stale = _stale_projects(ids, walk, view, state, datetime.now(timezone.utc))
        if stale:
            logger.info(f"walking {len(stale)} of {len(ids)} projects (new or stale)")
        for pid in tqdm.tqdm(stale):
            walk = crawl_project_files(project_syn_id=pid, known_files=walk)
    merged = _merge_listings(view, walk, ids)
    counts = merged["source"].value_counts()
    by_source = dict(zip(counts["source"].to_list(), counts["count"].to_list()))
    cross = merged.filter(pl.col("synapse_project_id").is_not_null()
                          & (pl.col("synapse_project_id") != pl.col("project_syn_id"))).height
    TIMER.add("crawl_file_listing", **{f"files_{k}": n for k, n in by_source.items()},
              cross_project_files=cross)
    logger.info(f"listed {len(merged)} files for {len(ids)} studies: {by_source}; "
                f"{cross} attributed to a study other than their Synapse project")
    return merged


def get_projects_files(project_ids: list) -> pl.DataFrame:
    """Return all files for multiple NF studies (list_nf_study_files)."""
    return list_nf_study_files(project_ids=project_ids)


def get_project_files(
    project_syn_id: str, file_types: list = None, as_list: bool = False
) -> Union[pl.DataFrame, list]:
    """Return all files of one NF study, optionally filtered by extension.

    Parameters
    ----------
    project_syn_id :
        Synapse id of the study (e.g., 'syn12345678').
    file_types :
        Optional list of file extensions to filter by (e.g., ['.vcf', '.bam']).
    as_list :
        If True, returns a list of file_syn_ids instead of a DataFrame.

    Returns
    -------
    :
        DataFrame in LISTING_SCHEMA, or a list of file_syn_ids if as_list=True.

    Examples
    --------
    >>> vcf_ids = get_project_files('syn12345678', file_types=['.vcf'],
    ...                             as_list=True)
    """
    project_files = list_nf_study_files(project_ids=[project_syn_id])
    if file_types is not None:
        file_types_pattern = f"({'|'.join(re.escape(s) for s in file_types)})$"
        project_files = project_files.filter(
            pl.col("file_name").str.contains(file_types_pattern)
        )
    if as_list:
        project_files = project_files["file_syn_id"].to_list()
    return project_files


def crawl_project_files(
    project_syn_id: str, known_files: pl.DataFrame = None
) -> pl.DataFrame:
    """Walk a Synapse project's folders and replace its rows in the walk cache.

    Parameters
    ----------
    project_syn_id :
        Synapse project ID (e.g., 'syn12345678').
    known_files :
        Existing walk cache. If None, loads it from disk.

    Returns
    -------
    :
        The updated walk cache (written to project_files.tsv); the project's
        walk time is recorded in project_crawl_state.tsv.

    Notes
    -----
    Handles locked projects gracefully by logging a warning and continuing.
    """
    if known_files is None:
        known_files = load_known_files_df()
    found_files = []
    try:
        # Will throw and error if try to lead wiki of locked project
        _ = syn.getWiki(project_syn_id)
        file_name_iter = walk(
            syn=syn,
            synId=project_syn_id,
            includeTypes=[
                "file",
            ],
        )
    except Exception:
        logger.warning(
            f"Could not read files for project with id {project_syn_id}", exc_info=True
        )
        file_name_iter = [
            [
                "",
                "",
                [("", "")],
            ]
        ]  # Give just empty syn_id and file_name
    for _, _, filenames in file_name_iter:
        for filename, file_syn_id in filenames:
            found_files.append(
                {
                    "project_syn_id": project_syn_id,
                    "file_syn_id": file_syn_id,
                    "file_name": filename,
                }
            )
    found_files = pl.from_dicts(found_files, schema=WALK_SCHEMA)
    known_files = known_files.filter(pl.col("project_syn_id") != project_syn_id).vstack(found_files)
    known_files.write_csv(_walk_cache_path(), separator="\t")
    state = _load_crawl_state()
    state[project_syn_id] = datetime.now(timezone.utc)
    _save_crawl_state(state)
    return known_files


def get_file_annotations(file_ids:list)->dict[str, dict]:
    """Return the annotations of a list of Synapse files.

    Uses the Synapse file object to pull the file annotations.

    Parameters
    ----------
    file_ids :
        A list of file Synapse ids.

    Returns
    -------
    dict[str, dict]
        A dictionary mapping Synapse ids to a dictionary of their annotations.
    """
    logger.info("pulling annotations...")
    async def _safe_get(fid):
        try:
            return fid, await File(id=fid, download_file=False).get_async()
        except Exception as e:
            logger.warning(f"Skipping {fid}: {e}")
            return fid, None

    async def fetch_open_annotations(file_ids, batch_size=50):
        results = {}
        for i in tqdm.tqdm(range(0, len(file_ids), batch_size)):
            batch = file_ids[i:i+batch_size]
            tasks = [_safe_get(fid) for fid in batch]
            outcomes = await asyncio.gather(*tasks)
            
            for fid, entity in outcomes:
                if entity is not None:
                    results[fid] = entity.annotations
        return results
    return asyncio.run(fetch_open_annotations(file_ids))
def nf_curie(uuid: str) -> str:
    """Prefix a raw NF UUID as a `nfdataportal:` CURIE.

    Biolink requires CURIE node ids.
    """
    return f"{NF_CURIE_PREFIX}:{uuid}"

# Helper functions for parsing meta, publications and tools
def _is_placeholder(value: str) -> bool:
    return value.strip().lower() in NF_PLACEHOLDER_VALUES


def _unpack_dict_list(meta: dict, key: str) -> list:
    """Return the non-empty values of a dictionary metadata field.

    The metadata could be publication metadata as well. Values are returned as
    stripped strings, dropping leaked boolean annotations.
    """
    values = meta.get(key, "")
    values = values if isinstance(values, list) else [values]
    return [
        str(v).strip()
        for v in values
        if not _is_empty(v) and str(v).strip().lower() not in ("true", "false")
    ]

def meta_node_curie(key: str, entry: str) -> str:
    """Return the CURIE for an ungrounded metadata value.

    `key` is usually the Biolink category, so the same name under two fields
    of one category (e.g. a funder that is also an institution) is one node.
    Fields in NF_OWN_NAMESPACE_FIELDS pass their field name instead.
    """
    return nf_curie(f"{key.split(':')[-1].lower()}_{slugify(entry)}")

ORCID_SOURCE = "nf_tools_investigator_name_match"


@lru_cache(maxsize=1)
def _investigator_orcids() -> dict:
    """Return a mapping from slugified investigator names to ORCID CURIEs.

    The mapping comes from the NF tools db. Neither publications table has
    author ids, so a portal author whose full name matches an investigator gets
    that investigator's ORCID. Loaded on first use.
    """
    df = syn.tableQuery(f"SELECT investigatorName, orcid FROM {NF_TOOLS_TABLE}").asDataFrame()
    orcids = dict()
    for name, orcid in df.itertuples(index=False):
        # A single token (e.g. a surname) is too ambiguous to match on
        if _is_empty(name) or _is_empty(orcid) or len(str(name).split()) < 2:
            continue
        orcids[slugify(str(name))] = normalize_curie(f"orcid:{str(orcid).strip()}")
    return orcids


def author_curie(name: str) -> Tuple[str, str | None]:
    """Return the CURIE for a person and where its ORCID came from.

    A person is a publication author or tool investigator. Their CURIE is
    their ORCID when the tools db has one for that name, else an `author_` id.
    The source of the ORCID is None when there is no ORCID.
    """
    orcid = _investigator_orcids().get(slugify(name))
    if orcid:
        return orcid, ORCID_SOURCE
    return meta_node_curie("author", name), None


@lru_cache(maxsize=None)
def _ground(entry: str):
    # Tools repeat the same few values hundreds of times (e.g. "Neurofibromatosis type 1")
    return ground_entity(entry, min_span_fraction=NF_GROUNDING_MIN_SPAN_FRACTION)


def _process_grounded_field(entry:str, meta_curie:str, node_type:str):
    name, curie, iri, category = _ground(entry)
    if curie is not None and category not in NF_GROUND_FIELD_CATEGORIES[node_type]:
        logger.debug(
            f"{meta_curie}: {node_type} {entry!r} grounded to {curie} ({category}), treating as ungrounded"
        )
        curie = None
    grounded = curie is not None
    if not grounded:
        category = NF_UNGROUNDED_CATEGORY[node_type]
        name, iri = entry, None
        curie = meta_node_curie(category, entry)
    return name, curie, iri, category, "true" if grounded else "false"
def parse_dict_fields(meta_curie:str, meta:dict, node_types: list[str], source:str, node_set: NodeSet, edge_set : EdgeSet, head: str | None = None) -> Tuple[NodeSet, EdgeSet]:
    """Parse fields from dictionary metadata.

    The same procedure is used for publications and tools.

    Parameters
    ----------
    meta_curie :
        CURIE identifying the dictionary source, often a publication or
        project.
    meta :
        Dict with fields.
    node_types :
        A list of field names containing the nodes to extract.
    source :
        Where the information is being extracted from, often publications or
        metadata.
    node_set :
        Existing set of nodes to update.
    edge_set :
        Existing set of edges to update.
    head :
        NF_KG_SCHEMA subject name, if not the default for `source` (e.g.
        "tool_model").

    Returns
    -------
    node_set : NodeSet
        The updated node set.
    edge_set : EdgeSet
        The updated edge set.
    """
    head = head or SOURCE_TO_HEAD[source]
    # Prase simple non grounded node types
    for node_type in node_types:
        for entry in _unpack_dict_list(meta, node_type):
            if _is_placeholder(entry):
                continue
            orcid_source = None
            # Fields with a category allow-list are grounded
            if node_type in NF_GROUND_FIELD_CATEGORIES:
                name, curie, iri, category, grounded = _process_grounded_field(entry, meta_curie, node_type)
            else:
                category = NF_LABEL_TO_BIOLINK.get(node_type, None)
                if category is None:
                    raise ValueError(f"Node type {node_type} not recognized...")
                if node_type in NF_PERSON_FIELDS:
                    curie, orcid_source = author_curie(entry)
                else:
                    id_key = node_type if node_type in NF_OWN_NAMESPACE_FIELDS else category
                    curie = meta_node_curie(id_key, entry)
                iri = get_bioregistry_iri(*curie.split(":", 1)) if orcid_source else None
                grounded = None
                name = entry
            # fill_empty so a value seen again (e.g. a shared funder) never overwrites the existing node
            node_set.update_nodes(
                {
                    "curie:ID": curie,
                    ":LABEL": category,
                    "name": name,
                    "raw_label" : node_type,
                    "raw_texts:string[]": entry,
                    "source:string[]": source,
                    "iri": iri,
                    "grounded:boolean": grounded,
                    "orcid_source": orcid_source,
                },
                fill_empty=True,
            )
            edge_set.update_edges(
                {
                    ":START_ID": meta_curie,
                    ":END_ID": curie,
                    ":TYPE": NF_KG_SCHEMA[(head, node_type)],
                    "raw_type:string[]": node_type,
                    "source:string[]": source,
                }
            )
    return node_set, edge_set


def parse_related_studies(meta_curie:str, meta:dict, key:str, source:str, node_set: NodeSet, edge_set : EdgeSet ):
    """Parse related studies (for metadata) or StudyIDs for publications."""
    to_url = lambda x: NF_STUDIES_BASE_URL.replace("{study_id}", x)
    for entry in _unpack_dict_list(meta, key):
        curie = entry if SYNAPSE_ID.fullmatch(entry) else None
        if curie is None:
            logger.debug(f"{meta_curie}: skipping {key} value {entry!r}")
            continue
        # Add the related study as a project only if not present in other nodes
        if not curie in node_set.nodes:
            node_set.update_nodes(
                {
                    "curie:ID": curie,
                    ":LABEL": NF_LABEL_TO_BIOLINK.get("Project"),
                    "name" : get_project_name(curie),
                    "summary": get_project_summary(curie),
                    "raw_label": "Project",
                    "study_url": to_url(curie),
                    "source:string[]": source,
                }
            )
        if source == 'metadata':
            start = meta_curie
            end = curie
            edge_key = ("Project", "Project") 
        elif source == 'publications':
            start = curie 
            end = meta_curie
            edge_key =  ("Project", "publication")
        else:
            raise ValueError(f"bad source given {source}")
        edge_set.update_edges(
            {
                ":START_ID": start,
                ":END_ID": end,
                ":TYPE": NF_KG_SCHEMA[edge_key],
                "raw_type:string[]": key,
                "source:string[]": source,
            }
        )
    return node_set, edge_set

def get_project_name(study_id)->str:
    """Return the name of a project, or its CURIE if it has none."""
    name = _studies_table().get(study_id, {}).get("name")
    return study_id if _is_empty(name) else str(name)


def get_project_summary(study_id) -> str:
    """Return the study summary from the NF studies table, or "" if none."""
    summary = _studies_table().get(study_id, {}).get("summary")
    return "" if _is_empty(summary) else str(summary)