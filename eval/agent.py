"""Compare transcript, visual, and combined search with the research agent.

Runs the fixed questions in eval/agent-queries.json against a live local API and
worker, with identical video scope for every system. Search modes are scored on
their top five results; the agent is scored on its validated draft (at most five
items). Failed or cancelled agent runs are counted separately and are not scored
as answers. The JSON report goes to ignored data/eval/ by default.

Use --skip-agent to measure only the search modes (no model credentials needed).
"""

import argparse
import json
import platform
import statistics
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

from prism.evaluate import Interval, score_case, summarize, unsupported_count

ROOT = Path(__file__).resolve().parents[1]
QUERIES = ROOT / "eval" / "agent-queries.json"
DEFAULT_MAP = ROOT / "data" / "eval" / "video-map.json"
MODES = ("transcript", "visual", "combined")
WRITE = {"X-Prism-Request": "1"}


def _search(client: httpx.Client, query: str, video_ids: list[str], mode: str) -> dict:
    params = [("q", query), ("mode", mode)] + [("video_ids", vid) for vid in video_ids]
    started = time.perf_counter()
    response = client.get("/search", params=params)
    latency = round((time.perf_counter() - started) * 1000, 2)
    response.raise_for_status()
    rows = response.json()["results"]
    return {
        "status": "completed",
        "latency_ms": latency,
        "returned": [
            {"video_id": r["video_id"], "start_seconds": r["start_seconds"],
             "end_seconds": r["end_seconds"], "evidence": r["evidence"]}
            for r in rows[:5]
        ],
    }


def _agent(client: httpx.Client, query: str, video_ids: list[str], timeout: float) -> dict:
    started = time.perf_counter()
    created = client.post(
        "/research-runs", json={"question": query, "video_ids": video_ids}, headers=WRITE
    )
    created.raise_for_status()
    run = created.json()
    while run["status"] in ("queued", "running"):
        if time.perf_counter() - started > timeout:
            client.post(f"/research-runs/{run['id']}/cancel", headers=WRITE)
            break
        time.sleep(1.0)
        run = client.get(f"/research-runs/{run['id']}").json()
    return {
        "status": run["status"],
        "run_id": run["id"],
        "latency_ms": round((time.perf_counter() - started) * 1000, 2),
        "summary": run["summary"],
        "error": run["error"],
        "usage": run["usage"],
        "steps": run["steps"],
        "returned": [
            {"video_id": item["video_id"], "start_seconds": item["start_seconds"],
             "end_seconds": item["end_seconds"], "evidence": item["evidence"],
             "reason": item["reason"]}
            for item in run["items"]
        ],
    }


def _system_summary(name: str, outcomes: list[dict]) -> dict:
    scored = [o for o in outcomes if o["status"] in ("completed", "insufficient_evidence")]
    answerable = [o for o in scored if o["relevant"]]
    latencies = [o["latency_ms"] for o in outcomes]
    summary = {
        "system": name,
        "runs": len(outcomes),
        "scored_runs": len(scored),
        "status_counts": {
            status: sum(o["status"] == status for o in outcomes)
            for status in sorted({o["status"] for o in outcomes})
        },
        **summarize([o["score"] for o in scored]),
        "unsupported_items_on_answerable": sum(o["unsupported"] for o in answerable),
        "returned_items_on_answerable": sum(len(o["returned"]) for o in answerable),
        "latency_ms_median": statistics.median(latencies) if latencies else None,
        "latency_ms_max": max(latencies) if latencies else None,
    }
    usages = [o["usage"] for o in outcomes if o.get("usage")]
    if usages:
        costs = [u.get("estimated_cost_usd") for u in usages]
        summary["input_tokens"] = sum(u.get("input_tokens", 0) for u in usages)
        summary["output_tokens"] = sum(u.get("output_tokens", 0) for u in usages)
        summary["cache_read_input_tokens"] = sum(
            u.get("cache_read_input_tokens", 0) for u in usages
        )
        summary["estimated_cost_usd"] = (
            round(sum(costs), 6) if all(c is not None for c in costs) else None
        )
        summary["models"] = sorted({m for u in usages for m in u.get("models", [])})
    return summary


def run(api_origin: str, split: str, map_path: Path, output: Path, *, skip_agent: bool,
        agent_timeout: float, queries_path: Path = QUERIES) -> dict:
    query_set = json.loads(queries_path.read_text(encoding="utf-8"))
    mapping = json.loads(map_path.read_text(encoding="utf-8"))
    reverse = {mapping[name]: name for name in query_set["corpus_ids"]}
    systems = list(MODES) + ([] if skip_agent else ["agent"])
    outcomes: dict[str, list[dict]] = {name: [] for name in systems}
    cases = []
    with httpx.Client(base_url=api_origin, timeout=120.0) as client:
        # Load search models before timing anything.
        _search(client, "software tutorial",
                [mapping[n] for n in query_set["corpus_ids"]], "combined")
        for query in (q for q in query_set["queries"] if q["split"] == split):
            scope = [mapping[name] for name in query["video_filter_ids"] or query_set["corpus_ids"]]
            gold = [Interval(**item) for item in query["relevant"]]
            case = {"id": query["id"], "query": query["query"],
                    "relevant": query["relevant"], "systems": {}}
            for name in systems:
                outcome = (
                    _agent(client, query["query"], scope, agent_timeout)
                    if name == "agent" else _search(client, query["query"], scope, name)
                )
                returned = [
                    Interval(reverse[r["video_id"]], r["start_seconds"], r["end_seconds"])
                    for r in outcome["returned"]
                ]
                outcome["relevant"] = query["relevant"]
                outcome["score"] = score_case(returned, gold)
                outcome["unsupported"] = unsupported_count(returned, gold)
                outcomes[name].append(outcome)
                case["systems"][name] = {
                    **{k: v for k, v in outcome.items() if k not in ("score", "relevant")},
                    "score": vars(outcome["score"]),
                }
                print(f"{query['id']} {name}: {outcome['status']}, "
                      f"{len(returned)} returned, {outcome['latency_ms']} ms")
            cases.append(case)

    report = {
        "split": split,
        "queries_path": str(queries_path),
        "run_at_utc": datetime.now(UTC).isoformat(),
        "api_origin": api_origin,
        "platform": platform.platform(),
        "agent_measured": not skip_agent,
        "summaries": [_system_summary(name, outcomes[name]) for name in systems],
        "cases": cases,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")
    print(f"Wrote {output}")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("split", choices=["development", "held_out"])
    parser.add_argument("--api-origin", default="http://127.0.0.1:8000")
    parser.add_argument("--map-path", type=Path, default=DEFAULT_MAP)
    parser.add_argument("--skip-agent", action="store_true")
    parser.add_argument("--agent-timeout", type=float, default=300.0)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    suffix = "search-only" if args.skip_agent else "with-agent"
    output = args.output or ROOT / "data" / "eval" / f"agent-{args.split}-{suffix}.json"
    run(args.api_origin, args.split, args.map_path, output, skip_agent=args.skip_agent,
        agent_timeout=args.agent_timeout)


if __name__ == "__main__":
    main()
