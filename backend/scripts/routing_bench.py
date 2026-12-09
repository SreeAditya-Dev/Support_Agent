#!/usr/bin/env python
r"""Routing benchmark against the golden dataset.

Usage (from backend/):
    .\.venv\Scripts\python.exe scripts\routing_bench.py
    .\.venv\Scripts\python.exe scripts\routing_bench.py --limit 10
    .\.venv\Scripts\python.exe scripts\routing_bench.py --data data/routing_golden.jsonl

Runs every ticket through the routing *service* (no HTTP, no DB writes) with
the default 'fake' providers and prints a table + summary including:
  accuracy, macro_f1, low_confidence_rate, p95_latency_ms, cost_per_1k,
  and a confusion matrix.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import sys
import time
from pathlib import Path
from typing import NamedTuple

# Ensure the backend package is importable when run from the backend/ directory.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.domain.schemas import RouteRequest, RouteResponse
from app.services.routing import DEFAULT_TEAMS, route_ticket


class BenchRow(NamedTuple):
    subject: str
    body: str
    expected: str
    predicted: str
    confidence: float
    band: str
    margin: float
    latency_ms: int
    cost_usd: float
    correct: bool


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = math.ceil(0.95 * len(s)) - 1
    return s[max(idx, 0)]


def _macro_f1(labels: list[str], preds: list[str], classes: list[str]) -> float:
    f1s = []
    for cls in classes:
        tp = sum(1 for y, p in zip(labels, preds) if y == cls and p == cls)
        fp = sum(1 for y, p in zip(labels, preds) if y != cls and p == cls)
        fn = sum(1 for y, p in zip(labels, preds) if y == cls and p != cls)
        prec = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        rec = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        f1 = 2 * prec * rec / (prec + rec) if (prec + rec) > 0 else 0.0
        f1s.append(f1)
    return sum(f1s) / len(f1s) if f1s else 0.0


def _confusion_matrix(
    labels: list[str], preds: list[str], classes: list[str]
) -> list[list[int]]:
    idx = {c: i for i, c in enumerate(classes)}
    n = len(classes)
    matrix = [[0] * n for _ in range(n)]
    for y, p in zip(labels, preds):
        if y in idx and p in idx:
            matrix[idx[y]][idx[p]] += 1
    return matrix


async def run_bench(data_path: Path, limit: int | None) -> None:
    lines = data_path.read_text(encoding="utf-8").splitlines()
    items = [json.loads(line) for line in lines if line.strip()]
    if limit is not None:
        items = items[:limit]

    print(f"Benchmarking {len(items)} tickets from {data_path.name}...\n")

    rows: list[BenchRow] = []
    for item in items:
        req = RouteRequest(subject=item["subject"], body=item["body"])
        t0 = time.perf_counter()
        result: RouteResponse = await route_ticket(req)
        elapsed_ms = int((time.perf_counter() - t0) * 1000)

        rows.append(
            BenchRow(
                subject=item["subject"][:60],
                body=item["body"][:40],
                expected=item["expected_team"],
                predicted=result.team,
                confidence=result.confidence,
                band=result.decision,
                margin=result.margin,
                latency_ms=result.latency_ms or elapsed_ms,
                cost_usd=result.cost_usd,
                correct=(result.team == item["expected_team"]),
            )
        )

    # --- Per-row table ---
    hdr = f"{'#':>3}  {'Subject':<42}  {'Expected':<12}  {'Predicted':<12}  {'Conf':>5}  {'Band':>6}  {'Margin':>6}  {'OK':>3}"
    print(hdr)
    print("-" * len(hdr))
    for i, row in enumerate(rows, 1):
        ok = "OK" if row.correct else "--"
        print(
            f"{i:>3}  {row.subject:<42}  {row.expected:<12}  {row.predicted:<12}  "
            f"{row.confidence:>5.3f}  {row.band:>6}  {row.margin:>6.3f}  {ok:>3}"
        )

    # --- Summary ---
    total = len(rows)
    correct = sum(1 for r in rows if r.correct)
    accuracy = correct / total if total else 0.0
    low_conf = sum(1 for r in rows if r.confidence < 0.70)
    low_conf_rate = low_conf / total if total else 0.0
    latencies = [float(r.latency_ms) for r in rows]
    p95_ms = _p95(latencies)
    total_cost = sum(r.cost_usd for r in rows)
    cost_per_1k = (total_cost / total * 1000) if total else 0.0

    expected_labels = [r.expected for r in rows]
    pred_labels = [r.predicted for r in rows]
    all_classes = sorted(set(expected_labels) | set(pred_labels))
    macro_f1 = _macro_f1(expected_labels, pred_labels, all_classes)

    band_counts = {b: sum(1 for r in rows if r.band == b) for b in ("auto", "review", "human")}

    print()
    print("=" * 60)
    print("SUMMARY")
    print("=" * 60)
    print(f"  Total tickets    : {total}")
    print(f"  Correct          : {correct} / {total}")
    print(f"  Accuracy         : {accuracy:.1%}")
    print(f"  Macro-F1         : {macro_f1:.4f}")
    print(f"  Low-conf rate    : {low_conf_rate:.1%}  (conf < 0.70)")
    print(f"  Band distribution: auto={band_counts['auto']} review={band_counts['review']} human={band_counts['human']}")
    print(f"  p95 latency      : {p95_ms:.1f} ms")
    print(f"  Total cost       : ${total_cost:.6f}")
    print(f"  Cost per 1k      : ${cost_per_1k:.4f}")

    # --- Confusion matrix ---
    print()
    print("CONFUSION MATRIX  (rows=expected, cols=predicted)")
    cm = _confusion_matrix(expected_labels, pred_labels, all_classes)
    col_w = max(len(c) for c in all_classes) + 2
    header_row = " " * col_w + "".join(f"{c:>{col_w}}" for c in all_classes)
    print(header_row)
    for i, cls in enumerate(all_classes):
        row_str = f"{cls:>{col_w}}" + "".join(f"{cm[i][j]:>{col_w}}" for j in range(len(all_classes)))
        print(row_str)
    print()


def main() -> None:
    parser = argparse.ArgumentParser(description="Routing golden-set benchmark")
    default_data = Path(__file__).resolve().parent.parent / "data" / "routing_golden.jsonl"
    parser.add_argument(
        "--data",
        type=Path,
        default=default_data,
        help=f"Path to JSONL golden set (default: {default_data})",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Limit number of rows to process (default: all)",
    )
    args = parser.parse_args()

    if not args.data.exists():
        print(f"ERROR: golden data file not found: {args.data}", file=sys.stderr)
        sys.exit(1)

    asyncio.run(run_bench(args.data, args.limit))


if __name__ == "__main__":
    main()
