from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def test_verify_citations_catches_fake_and_retracted_entries(tmp_path: Path) -> None:
    bib = tmp_path / "refs.bib"
    bib.write_text(
        """@article{good2025,
  title = {Cohort Validation of Biomarker X in Heart Failure},
  author = {Zhang, Wei and Li, Ming},
  year = {2025},
  doi = {10.1056/NEJMoa2401234}
}

@article{bad2026,
  title = {[RETRACTED] Miracle Cure Study},
  author = {Author et al},
  year = {2026},
  doi = {10.1234/fake-doi}
}
""",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts/verify_citations.py"), "audit", "--bib", str(bib)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 1
    report = json.loads(proc.stdout)
    assert report["entry_count"] == 2
    codes = {item["code"] for item in report["issues"]}
    assert "retracted_work_title_marker" in codes
    assert "placeholder_or_fake_identifier" in codes


def test_verify_manuscript_numbers_data_chaining(tmp_path: Path) -> None:
    results = tmp_path / "results.json"
    results.write_text(json.dumps({"cohort": {"n": 1240}, "primary": {"hr": 0.72, "p": 0.003}}), encoding="utf-8")

    good_md = tmp_path / "good.md"
    good_md.write_text(
        "Among N = 1240 patients, treatment reduced risk (HR = 0.72 <!-- ref:primary.hr -->, p = 0.003).\n",
        encoding="utf-8",
    )
    p_ok = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/verify_manuscript_numbers.py"),
            "--manuscript",
            str(good_md),
            "--results",
            str(results),
        ],
        capture_output=True,
        text=True,
    )
    assert p_ok.returncode == 0, p_ok.stdout

    bad_md = tmp_path / "bad.md"
    bad_md.write_text(
        "Among N = 1240 patients, HR = 0.51 <!-- ref:primary.hr --> and OR = 3.88.\n",
        encoding="utf-8",
    )
    p_bad = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/verify_manuscript_numbers.py"),
            "--manuscript",
            str(bad_md),
            "--results",
            str(results),
        ],
        capture_output=True,
        text=True,
    )
    assert p_bad.returncode == 1
    rep = json.loads(p_bad.stdout)
    assert len(rep["tagged_mismatches"]) == 1
    assert len(rep["ungrounded_stat_mentions"]) == 1


def test_blind_panel_review_enforces_verbatim_quotes(tmp_path: Path) -> None:
    draft = tmp_path / "proposal.md"
    draft.write_text(
        "立项依据：当前临床模型在基层队列中的预测准确率为78%，本研究拟采集300例回顾性样本验证新指标。\n",
        encoding="utf-8",
    )
    reviews = tmp_path / "reviews.json"
    reviews.write_text(
        json.dumps(
            [
                {
                    "severity": "major",
                    "section": "立项依据",
                    "verbatim_quote": "本研究拟采集300例回顾性样本验证新指标",
                    "defect": "未给出样本量功效估算依据",
                    "actionable_fix": "补充预期事件数与 Power 计算参数",
                },
                {
                    "severity": "minor",
                    "section": "预算",
                    "verbatim_quote": "本段原文根本不存在的虚构引文内容",
                    "defect": "空泛套话批评",
                    "actionable_fix": "无",
                },
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    proc = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/run_blind_panel_review.py"),
            "verify-reviews",
            "--draft",
            str(draft),
            "--reviews",
            str(reviews),
        ],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 1
    rep = json.loads(proc.stdout)
    assert rep["accepted_count"] == 1
    assert rep["rejected_unanchored_count"] == 1
