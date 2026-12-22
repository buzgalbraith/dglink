"""
Benchmark the column-wise selectors (heuristic, LLM, hierarchical) on an
annotated benchmark from `scripts/assemble_benchmark.py` or
`scripts/assemble_diverse_benchmark.py`.

Examples
--------
    uv run python scripts/benchmark_accuracy.py --models openai:gpt-5-mini openai:gpt-5
    uv run python scripts/benchmark_accuracy.py --models ollama:gpt-oss:20b
    uv run python scripts/benchmark_accuracy.py --summary-only

Saved runs are reused, so adding a model only runs that model. The
hierarchical vote (heuristic AND llm) is derived from saved runs, not re-run.
"""

import logging

import polars as pl

from benchmark_common import (
    VOTE_SUFFIX,
    load_benchmark,
    load_runs,
    method_name,
    parse_args,
    parse_model,
    run_methods,
    runs_dir,
    summarize,
)
from dglink.core.column_selectors import HeuristicSelector, LLMSelector

logger = logging.getLogger(__name__)

HEURISTIC = method_name("heuristic")


def column_votes(selector):
    def fn(table, rows: pl.DataFrame) -> list[bool]:
        return [selector.check_column(table=table, col=c, verbose=True) for c in rows["column"]]

    return fn


def main() -> None:
    args = parse_args(" ".join(__doc__.strip().split("\n\n")[0].split()))
    benchmark = load_benchmark(args.benchmark)

    if not args.summary_only:
        methods = {HEURISTIC: column_votes(HeuristicSelector())}
        for spec in args.models:
            provider, model = parse_model(spec)
            selector = LLMSelector(provider=provider, model=model)
            methods[method_name("llm", provider, model)] = column_votes(selector)
        run_methods(benchmark, args.benchmark, methods, overwrite=args.overwrite)

    evaluated = load_runs(benchmark, args.benchmark, prefixes=("heuristic", "llm"))
    heuristic_col = f"{HEURISTIC}{VOTE_SUFFIX}"
    if heuristic_col in evaluated.columns:
        llm_cols = [c for c in evaluated.columns if c.startswith("llm[")]
        evaluated = evaluated.with_columns(
            (pl.col(heuristic_col) & pl.col(c)).alias("hierarchical" + c.removeprefix("llm")) for c in llm_cols
        )
    summary = summarize(
        evaluated,
        runs_dir(args.benchmark) / "column_wise_summary.tsv",
        n_boot=args.n_boot,
        seed=args.seed,
        resample=args.resample,
    )
    if summary.is_empty():
        print("No completed runs to summarize yet.")
        return
    with pl.Config(tbl_rows=-1, tbl_cols=-1, tbl_width_chars=200):
        print(summary)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
