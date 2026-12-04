#!/usr/bin/env python3
"""Context-Isolated Blind Panel Review Packet & Verbatim-Quote Verifier for MAS & MAG.

Addresses two empirically proven peer-review failure modes (PNAS 2026 / AgentReview / ClaudeR):
1. Herd collapse & self-preference when a single model or shared-context chat reviews its own draft.
2. Vague, ungrounded critiques that invent missing sections without quoting the text.

Provides:
- `prepare-packets`: Builds 3 strictly isolated reviewer prompts (Clinical/Hypothesis, Statistical
  Rigor & Power, Feasibility/Translation) tailored to `manuscript`, `nsfc_2026`, or `nih_srf`.
- `verify-reviews`: Deterministic Prosecutor+Verifier gate ensuring every critique item anchors an
  exact verbatim quote (`verbatim_quote`) present in the target draft before aggregation.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
from typing import Any


RUBRIC_SEATS: dict[str, list[dict[str, str]]] = {
    "manuscript": [
        {
            "seat_id": "reviewer_1_clinical_novelty",
            "role": "Primary Clinical & Scientific Hypothesis Reviewer",
            "recommended_model_family": "claude-or-distinct-from-author",
            "focus": "Clinical question relevance, novelty over neighbor literature, claim-to-evidence proportionality.",
        },
        {
            "seat_id": "reviewer_2_biostatistics_process",
            "role": "Biostatistics & Process-Audit Reviewer",
            "recommended_model_family": "gpt-codex-or-reasoning",
            "focus": "Inclusion/exclusion bias, sample size/power, post-hoc metric cherry-picking, table-to-text number consistency.",
        },
        {
            "seat_id": "reviewer_3_reproducibility_ethics",
            "role": "Reproducibility, Reporting Guideline & Reference Auditor",
            "recommended_model_family": "gemini-or-deepseek",
            "focus": "STROBE/CONSORT/TRIPOD-AI adherence, negative/sensitivity findings disclosure, citation accuracy.",
        },
    ],
    "nsfc_2026": [
        {
            "seat_id": "nsfc_seat_1_scientific_question",
            "role": "NSFC 2026 Primary Reviewer (立项依据与关键科学问题)",
            "recommended_model_family": "claude-or-deepseek",
            "focus": "Audit whether engineering metrics ('low accuracy') are misframed as scientific questions, and whether innovation claims merely restate research content.",
        },
        {
            "seat_id": "nsfc_seat_2_rigor_cohort_stats",
            "role": "NSFC 2026 Methodology Reviewer (研究内容、队列样本量与统计功效)",
            "recommended_model_family": "gpt-codex",
            "focus": "Verify clinical cohort source, ethics boundary, sample size calculation, control groups, and causal validation chain.",
        },
        {
            "seat_id": "nsfc_seat_3_feasibility_foundation",
            "role": "NSFC 2026 Feasibility Reviewer (研究基础、预实验与包干制合规)",
            "recommended_model_family": "gemini",
            "focus": "Check pilot data mapping to each research aim, contingency plans, and 2026 NSFC 3-section formatting rules (do not falsely penalize lump-sum grants for omitting itemized budget tables).",
        },
    ],
    "nih_srf": [
        {
            "seat_id": "nih_factor_1_importance",
            "role": "NIH SRF Factor 1 Reviewer (Importance of the Research, Score 1-9)",
            "recommended_model_family": "claude",
            "focus": "Evaluate significance and innovation (1=Exceptional to 9=Poor) with verbatim anchors.",
        },
        {
            "seat_id": "nih_factor_2_rigor_feasibility",
            "role": "NIH SRF Factor 2 Reviewer (Rigor and Feasibility, Score 1-9)",
            "recommended_model_family": "gpt-codex",
            "focus": "Evaluate scientific rigor, biological variables, power analysis, milestones, and Go/No-Go contingency plans.",
        },
        {
            "seat_id": "nih_factor_3_expertise_resources",
            "role": "NIH SRF Factor 3 Reviewer (Expertise and Resources, Binary Adequacy)",
            "recommended_model_family": "gemini",
            "focus": "Assess qualitative adequacy (Appropriate vs Needs Additional) without halo bias.",
        },
    ],
}


def _normalize_ws(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def prepare_blind_packets(draft_path: Path, rubric: str) -> dict[str, Any]:
    if rubric not in RUBRIC_SEATS:
        raise ValueError(f"Unsupported rubric: {rubric}")
    seats = RUBRIC_SEATS[rubric]
    return {
        "schema": "mas.blind_review_packets.v1",
        "rubric": rubric,
        "draft_path": str(draft_path),
        "isolation_rule": "DISPATCH_IN_SEPARATE_CONTEXT_WINDOWS_WITH_ZERO_INTER_REVIEWER_VISIBILITY",
        "required_critique_item_fields": [
            "severity",
            "section",
            "verbatim_quote",
            "defect",
            "actionable_fix",
        ],
        "seats": seats,
    }


def verify_blind_reviews(draft_path: Path, reviews_path: Path) -> dict[str, Any]:
    draft_norm = _normalize_ws(draft_path.read_text(encoding="utf-8"))
    reviews_payload = json.loads(reviews_path.read_text(encoding="utf-8"))
    raw_items = reviews_payload if isinstance(reviews_payload, list) else (reviews_payload.get("critiques") or [])

    accepted: list[dict[str, Any]] = []
    rejected_unanchored: list[dict[str, Any]] = []

    for idx, item in enumerate(raw_items):
        quote = _normalize_ws(str(item.get("verbatim_quote") or ""))
        if len(quote) < 8:
            rejected_unanchored.append({"index": idx, "reason": "missing_or_too_short_verbatim_quote", "item": item})
            continue
        if quote not in draft_norm:
            rejected_unanchored.append({"index": idx, "reason": "verbatim_quote_not_found_in_draft", "item": item})
            continue
        accepted.append(item)

    return {
        "schema": "mas.verified_blind_panel_summary.v1",
        "ok": len(rejected_unanchored) == 0,
        "accepted_count": len(accepted),
        "rejected_unanchored_count": len(rejected_unanchored),
        "accepted_critiques": accepted,
        "rejected_critiques": rejected_unanchored,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Blind Multi-Reviewer Packet Builder & Verbatim-Quote Verifier")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_prep = sub.add_parser("prepare-packets", help="Generate isolated blind-review seat specs")
    p_prep.add_argument("--draft", required=True, type=Path)
    p_prep.add_argument("--rubric", default="manuscript", choices=sorted(RUBRIC_SEATS.keys()))

    p_ver = sub.add_parser("verify-reviews", help="Filter/audit critiques for exact verbatim quote grounding")
    p_ver.add_argument("--draft", required=True, type=Path)
    p_ver.add_argument("--reviews", required=True, type=Path)

    args = parser.parse_args(argv)
    if args.cmd == "prepare-packets":
        print(json.dumps(prepare_blind_packets(args.draft, args.rubric), indent=2, ensure_ascii=False))
        return 0
    rep = verify_blind_reviews(args.draft, args.reviews)
    print(json.dumps(rep, indent=2, ensure_ascii=False))
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
