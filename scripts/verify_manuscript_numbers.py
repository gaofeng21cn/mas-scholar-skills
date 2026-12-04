#!/usr/bin/env python3
"""Data-Chaining Manuscript Number Verifier for MAS and MAG.

Inspired by data-to-paper: verifies that statistical claims in a Markdown/LaTeX manuscript
(HR, OR, RR, AUC, 95% CI, p-values, sample sizes N/n) match the deterministic JSON output
produced by the analysis stage, catching transcription drift and hallucinated numbers.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import re
from typing import Any

# Explicit inline tag syntax: `0.74 <!-- ref:primary_hr -->` or `\dataref{primary_hr}{0.74}`
TAGGED_MD_RE = re.compile(r"([+-]?\d+(?:\.\d+)?%?)\s*<!--\s*ref:([A-Za-z0-9_./-]+)\s*-->")
STAT_MENTION_RE = re.compile(
    r"\b(?P<kind>HR|OR|RR|AUC|C-index|p|P|N|n)\s*(?:=|:|was|of|<|>|≤|≥)\s*(?P<val>[+-]?\d+(?:\.\d+)?)\b"
)


def _flatten_numbers(obj: Any, prefix: str = "") -> dict[str, float]:
    flat: dict[str, float] = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            nxt = f"{prefix}.{k}" if prefix else str(k)
            flat.update(_flatten_numbers(v, nxt))
    elif isinstance(obj, list):
        for idx, v in enumerate(obj):
            nxt = f"{prefix}[{idx}]"
            flat.update(_flatten_numbers(v, nxt))
    elif isinstance(obj, (int, float)) and not isinstance(obj, bool):
        if math.isfinite(float(obj)):
            flat[prefix] = float(obj)
    return flat


def _parse_num(raw: str) -> float:
    s = raw.strip()
    if s.endswith("%"):
        return float(s[:-1]) / 100.0
    return float(s)


def _approx_matches(target: float, candidate: float, rel_tol: float = 0.015, abs_tol: float = 0.01) -> bool:
    if math.isclose(target, candidate, rel_tol=rel_tol, abs_tol=abs_tol):
        return True
    # Also allow percentage representation (e.g., 0.842 in JSON reported as 84.2 in text)
    if math.isclose(target, candidate * 100.0, rel_tol=rel_tol, abs_tol=abs_tol):
        return True
    return False


def verify_manuscript_numbers(manuscript_path: Path, results_path: Path) -> dict[str, Any]:
    text = manuscript_path.read_text(encoding="utf-8")
    results_data = json.loads(results_path.read_text(encoding="utf-8"))
    flat_truth = _flatten_numbers(results_data)
    truth_values = list(flat_truth.values())

    tagged_mismatches: list[dict[str, Any]] = []
    tagged_verified = 0
    tagged_ranges: list[tuple[int, int]] = []
    for m in TAGGED_MD_RE.finditer(text):
        tagged_ranges.append((max(0, m.start() - 12), m.end()))
        raw_val, ref_key = m.group(1), m.group(2)
        reported = _parse_num(raw_val)
        if ref_key not in flat_truth:
            tagged_mismatches.append(
                {
                    "ref_key": ref_key,
                    "reported": raw_val,
                    "error": "missing_key_in_analysis_results",
                }
            )
        elif not _approx_matches(reported, flat_truth[ref_key]):
            tagged_mismatches.append(
                {
                    "ref_key": ref_key,
                    "reported": raw_val,
                    "expected": flat_truth[ref_key],
                    "error": "value_mismatch_against_analysis_results",
                }
            )
        else:
            tagged_verified += 1

    ungrounded_stats: list[dict[str, Any]] = []
    matched_stats = 0
    for m in STAT_MENTION_RE.finditer(text):
        if any(s <= m.start() <= e for s, e in tagged_ranges):
            continue
        kind = m.group("kind")
        val = float(m.group("val"))
        # Common threshold constants like p < 0.05 or p < 0.001 are methodological thresholds
        if kind.lower() == "p" and val in {0.05, 0.01, 0.001, 0.0001}:
            continue
        if any(_approx_matches(val, tv) for tv in truth_values):
            matched_stats += 1
        else:
            line_no = text.count("\n", 0, m.start()) + 1
            ungrounded_stats.append(
                {
                    "line": line_no,
                    "stat": m.group(0),
                    "value": val,
                    "warning": "no_matching_number_in_analysis_results_json",
                }
            )

    ok = len(tagged_mismatches) == 0 and len(ungrounded_stats) == 0
    return {
        "schema": "mas.manuscript_number_reconciliation.v1",
        "ok": ok,
        "analysis_metric_count": len(flat_truth),
        "tagged_verified_count": tagged_verified,
        "tagged_mismatches": tagged_mismatches,
        "matched_stat_mentions": matched_stats,
        "ungrounded_stat_mentions": ungrounded_stats,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Reconcile manuscript statistical numbers against analysis JSON")
    parser.add_argument("--manuscript", required=True, type=Path)
    parser.add_argument("--results", required=True, type=Path)
    args = parser.parse_args(argv)
    report = verify_manuscript_numbers(args.manuscript, args.results)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
