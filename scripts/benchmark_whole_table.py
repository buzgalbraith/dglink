"""
Benchmark the table-wide LLM selector on an annotated benchmark from
`scripts/assemble_benchmark.py` or `scripts/assemble_diverse_benchmark.py`.

Examples
--------
    uv run python scripts/benchmark_whole_table.py --models openai:gpt-5-mini openai:gpt-5
    uv run python scripts/benchmark_whole_table.py --summary-only

The selector makes one call per table, and every benchmark column in that
table is scored from it. Saved runs are reused, so adding a model only runs
that model.
"""

import logging

import polars as pl

from benchmark_common import (
    load_benchmark,
    load_runs,
    method_name,
    parse_args,
    parse_model,
    run_methods,
    runs_dir,
    summarize,
)
from dglink.core.column_selectors.llm_selector_table_wide import LLMSelectorTableWide

logger = logging.getLogger(__name__)


def table_wide_votes(selector: LLMSelectorTableWide):
    def fn(table, rows: pl.DataFrame) -> list[bool]:
        selector.execute(table=table, verbose=True)
        return [c in table.entity_columns for c in rows["column"]]

    return fn


def main() -> None:
    args = parse_args(" ".join(__doc__.strip().split("\n\n")[0].split()))
    benchmark = load_benchmark(args.benchmark)

    if not args.summary_only:
        methods = {}
        for spec in args.models:
            provider, model = parse_model(spec)
            selector = LLMSelectorTableWide(provider=provider, model=model)
            methods[method_name("table_wide_llm", provider, model)] = table_wide_votes(selector)
        run_methods(benchmark, args.benchmark, methods, overwrite=args.overwrite)

    evaluated = load_runs(benchmark, args.benchmark, prefixes=("table_wide_llm",))
    summary = summarize(
        evaluated,
        runs_dir(args.benchmark) / "table_wide_summary.tsv",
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
