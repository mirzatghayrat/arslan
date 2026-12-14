"""Re-run specific bench cells (e.g. ones an environment fault invalidated).

    python -m scripts.kernel_bench.rerun T3:arslan:1 T2:hermes:1
    python -m scripts.kernel_bench.rerun --models arslan=claude-sonnet-5 T5:arslan:2

Uses runner.run_one unchanged; the new record is appended to results.jsonl and
supersedes the earlier one with the same run label (report: last record wins).
`--models` is the runner's (one model per entrant). BENCH_ROUND and
BENCH_FRESH_INSTANCE apply as in a full round.
"""
import json
import sys

from scripts.kernel_bench import runner


def parse_cell(cell: str) -> tuple[str, str, int]:
    """TASK:ENTRANT:REPEAT, e.g. T3:arslan:1; anything else stops before any run."""
    parts = cell.split(":")
    if len(parts) != 3 or not all(parts) or not parts[2].isdigit():
        raise SystemExit(f"bad cell {cell!r}: expected TASK:ENTRANT:REPEAT, e.g. T3:arslan:1; nothing was run")
    return parts[0], parts[1], int(parts[2])


def main(argv: list[str]) -> None:
    models = {}
    if argv[:1] == ["--models"]:
        models, argv = runner.parse_models(argv[1]), argv[2:]
    prompts = json.loads((runner.HERE / "prompts.json").read_text())
    sb = runner.sandbox_profile()
    cells = [parse_cell(cell) for cell in argv]
    runner.require_checkers([task for task, _, _ in cells])
    for task, who, n in cells:
        rec = runner.run_one(task, who, n, prompts, sb, models=models)
        print(json.dumps({k: rec[k] for k in ("run", "model", "passed", "rc")} | {
            "score": rec["check"].get("score"), "usd_peak": rec["usage"]["usd_peak"],
            "span_s": rec["usage"]["span_s"], "rerun": True}), flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
