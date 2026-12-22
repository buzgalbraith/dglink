"""
Shared code for the column selection benchmarks.

Used by `scripts/benchmark_accuracy.py` (column-wise selectors) and
`scripts/benchmark_whole_table.py` (table-wide selector).

Each (method, model) pair is saved to its own run file under
`REPORT_PATH/benchmark_runs/<benchmark name>/`. The file is rewritten after
every table, so an interrupted run resumes where it stopped, and adding a new
model never re-runs or overwrites the old ones. The summary merges every run
file for the benchmark.
"""

import argparse
import copy
import inspect
import logging
import os
from collections.abc import Callable, Iterator
from pathlib import Path

import numpy as np
import polars as pl
from tqdm import tqdm

from dglink.core.constants import REPORT_PATH
from dglink.core.tabular_data import load_file
from dglink.core.tabular_dataset import TabularDataset

logger = logging.getLogger(__name__)

DEFAULT_BENCHMARK = os.path.join(REPORT_PATH, "benchmarking_columns_diverse_annotated.tsv")
DEFAULT_MODELS = ["openai:gpt-5-mini"]
KEYS = ["fp", "sheet", "column"]
VOTE_SUFFIX = "__vote"
METRICS = ["accuracy", "precision", "recall", "f1_score"]


# CLI
def parse_args(description: str) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument(
        "--benchmark",
        default=DEFAULT_BENCHMARK,
        help="Annotated benchmark TSV (columns fp, sheet, column, group_identifier, is_entity_col).",
    )
    parser.add_argument(
        "--models",
        nargs="+",
        default=DEFAULT_MODELS,
        help="Models as provider:model, e.g. openai:gpt-5-mini ollama:gpt-oss:20b bedrock:global.openai.gpt-6-luna.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Discard saved runs for the requested models and start them over.",
    )
    parser.add_argument("--n-boot", type=int, default=2000, help="Bootstrap resamples for the CIs.")
    parser.add_argument("--seed", type=int, default=0, help="Bootstrap seed.")
    parser.add_argument(
        "--summary-only",
        action="store_true",
        help="Skip running; only summarize the saved runs.",
    )
    return parser.parse_args()


def parse_model(spec: str) -> tuple[str, str]:
    """Split `provider:model`. Only the first colon splits, so ollama tags like gpt-oss:20b work."""
    provider, sep, model = spec.partition(":")
    if not sep or not model:
        raise ValueError(f"Model {spec!r} must look like provider:model, e.g. openai:gpt-5-mini")
    return provider.lower(), model


def method_name(method: str, provider: str | None = None, model: str | None = None) -> str:
    """Name used for the run file and the summary row, e.g. `llm[openai:gpt-5-mini]`."""
    return f"{method}[{provider}:{model}]" if model else method


# Run files
def runs_dir(benchmark_path: str) -> Path:
    path = Path(REPORT_PATH) / "benchmark_runs" / Path(benchmark_path).stem
    path.mkdir(parents=True, exist_ok=True)
    return path


def run_path(benchmark_path: str, name: str) -> Path:
    safe = name.replace("/", "_").replace(":", "_").replace("[", "__").replace("]", "")
    return runs_dir(benchmark_path) / f"{safe}.tsv"


def load_benchmark(path: str) -> pl.DataFrame:
    benchmark = pl.read_csv(path, separator="\t")
    missing = [c for c in KEYS + ["group_identifier", "is_entity_col"] if c not in benchmark.columns]
    if missing:
        raise ValueError(f"{path} is missing columns {missing}")
    unlabeled = benchmark.filter(pl.col("is_entity_col").is_null())
    if len(unlabeled):
        logger.warning(f"Dropping {len(unlabeled)} unlabeled rows from {path}")
        benchmark = benchmark.filter(pl.col("is_entity_col").is_not_null())
    return benchmark.with_columns(pl.col("is_entity_col").cast(pl.Boolean))


# load_file(group_identifier, fp) returns (dfs, read_states); the newer load_file(fp)
# (PR #15) returns TabularDatasets, or an error string for an unreadable file.
# Remove the old branch once #15 is merged.
_OLD_LOAD_FILE = "group_identifier" in inspect.signature(load_file).parameters


def _load_sheet(group_id: str, fp: str, sheet) -> TabularDataset | None:
    """The `sheet` of `fp` as a TabularDataset, or None if the file has no such readable sheet."""
    if _OLD_LOAD_FILE:
        dfs, read_states = load_file(group_identifier=group_id, fp=fp)
        sheet_idx = next((i for i, s in enumerate(read_states) if s["sheet"] == sheet), None)
        if sheet_idx is None:
            return None
        return TabularDataset(dataset_path=Path(fp), sheet_name=sheet, table=dfs[sheet_idx])
    return next((s for s in load_file(fp) if not isinstance(s, str) and s.sheet_name == sheet), None)


def iter_tables(benchmark: pl.DataFrame, desc: str) -> Iterator[tuple[TabularDataset, pl.DataFrame]]:
    """Yield each benchmark table once, grounded, with its benchmark rows.

    Grounding is done once per table, not once per benchmark column.
    """
    groups = benchmark.group_by(["group_identifier", "fp", "sheet"], maintain_order=True)
    for (group_id, fp, sheet), rows in tqdm(list(groups), desc=desc, unit="table"):
        table = _load_sheet(group_id, fp, sheet)
        if table is None:
            raise ValueError(f"Sheet {sheet!r} not found in {fp}")
        table.ground_table()
        yield table, rows


class RunWriter:
    """Votes for one method/model, saved after every table so runs can resume."""

    def __init__(self, benchmark_path: str, name: str, overwrite: bool):
        self.name = name
        self.path = run_path(benchmark_path, name)
        self.records: list[dict] = []
        if self.path.exists():
            if overwrite:
                logger.warning(f"Overwriting saved run {self.path}")
            else:
                self.records = pl.read_csv(self.path, separator="\t").to_dicts()
                logger.info(f"Resuming {name}: {len(self.records)} columns already done")
        self.done = {tuple(r[k] for k in KEYS) for r in self.records}

    def todo(self, rows: pl.DataFrame) -> pl.DataFrame:
        return rows.filter(
            ~pl.struct(KEYS).map_elements(lambda r: tuple(r[k] for k in KEYS) in self.done, return_dtype=pl.Boolean)
        )

    def add(self, row: dict, vote: bool) -> None:
        self.records.append({"method": self.name, **{k: row[k] for k in KEYS}, "vote": bool(vote)})
        self.done.add(tuple(row[k] for k in KEYS))

    def save(self) -> None:
        if self.records:
            pl.from_dicts(self.records).write_csv(self.path, separator="\t")


def run_methods(
    benchmark: pl.DataFrame,
    benchmark_path: str,
    methods: dict[str, Callable[[TabularDataset, pl.DataFrame], list[bool]]],
    overwrite: bool,
) -> None:
    """Run every method over the benchmark, skipping columns already saved.

    `methods` maps a method name to a function that takes a grounded table and
    its benchmark rows and returns one vote per row. A function gets its own
    copy of the table, so selectors that mutate the table don't affect each
    other.
    """
    writers = {name: RunWriter(benchmark_path, name, overwrite) for name in methods}
    pending = pl.concat([w.todo(benchmark) for w in writers.values()]).unique(KEYS, maintain_order=True)
    if pending.is_empty():
        logger.info("All requested runs are already saved.")
        return
    for table, rows in iter_tables(pending, desc="benchmark tables"):
        for name, fn in methods.items():
            writer = writers[name]
            todo = writer.todo(rows)
            if todo.is_empty():
                continue
            votes = fn(copy.deepcopy(table), todo)
            for row, vote in zip(todo.iter_rows(named=True), votes, strict=True):
                writer.add(row, vote)
            writer.save()


# Metrics
def _metrics(pred: np.ndarray, gold: np.ndarray) -> dict[str, float]:
    tp = np.sum(pred & gold)
    fp = np.sum(pred & ~gold)
    fn = np.sum(~pred & gold)
    precision = tp / (tp + fp) if tp + fp else np.nan
    recall = tp / (tp + fn) if tp + fn else np.nan
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else np.nan
    return {
        "accuracy": float(np.mean(pred == gold)),
        "precision": float(precision),
        "recall": float(recall),
        "f1_score": float(f1),
    }


def evaluate(pred: np.ndarray, gold: np.ndarray, n_boot: int, rng: np.random.Generator) -> dict[str, float]:
    """Point estimates plus 95% percentile bootstrap CIs (columns resampled with replacement)."""
    point = _metrics(pred, gold)
    n = len(gold)
    boots = {m: [] for m in METRICS}
    for _ in range(n_boot):
        idx = rng.integers(0, n, n)
        for m, v in _metrics(pred[idx], gold[idx]).items():
            boots[m].append(v)
    out: dict[str, float] = {"n": n}
    for m in METRICS:
        out[m] = point[m]
        out[f"{m}_lo"] = float(np.nanpercentile(boots[m], 2.5))
        out[f"{m}_hi"] = float(np.nanpercentile(boots[m], 97.5))
    return out


def load_runs(benchmark: pl.DataFrame, benchmark_path: str, prefixes: tuple[str, ...]) -> pl.DataFrame:
    """Join the benchmark with the votes of every saved run whose file name starts with one of `prefixes`."""
    merged = benchmark.select(KEYS + ["is_entity_col"])
    paths = sorted(p for p in runs_dir(benchmark_path).glob("*.tsv") if p.name.startswith(prefixes))
    paths = [p for p in paths if not p.stem.endswith(("_summary", "_votes"))]
    for path in paths:
        run = pl.read_csv(path, separator="\t")
        name = run["method"][0] if len(run) else path.stem
        merged = merged.join(
            run.select(KEYS + [pl.col("vote").cast(pl.Boolean).alias(f"{name}{VOTE_SUFFIX}")]),
            on=KEYS,
            how="left",
        )
    return merged


def summarize(
    evaluated: pl.DataFrame,
    out_path: Path,
    n_boot: int,
    seed: int,
) -> pl.DataFrame:
    """Score every `*__vote` column against `is_entity_col`. Only fully-run methods are scored."""
    rng = np.random.default_rng(seed)
    gold_all = evaluated["is_entity_col"].to_numpy().astype(bool)
    rows = []
    for col in [c for c in evaluated.columns if c.endswith(VOTE_SUFFIX)]:
        vote = evaluated[col]
        if vote.null_count():
            logger.warning(f"{col}: {vote.null_count()}/{len(vote)} columns not run yet, skipping")
            continue
        rows.append(
            {
                "method_name": col.removesuffix(VOTE_SUFFIX),
                **evaluate(vote.to_numpy().astype(bool), gold_all, n_boot, rng),
            }
        )
    summary = pl.from_dicts(rows) if rows else pl.DataFrame()
    if rows:
        summary.write_csv(out_path, separator="\t")
        evaluated.write_csv(out_path.with_name(out_path.stem.replace("summary", "votes") + ".tsv"), separator="\t")
        logger.info(f"Wrote {out_path}")
    return summary
