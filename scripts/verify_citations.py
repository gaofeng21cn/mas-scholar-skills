#!/usr/bin/env python3
"""Deterministic citation & BibTeX integrity verifier for MAS and MAG.

Prevents LLM reference hallucination and retracted-paper citation by:
1. Auditing `.bib` or JSON citation lists for required fields, valid DOI/PMID/arXiv syntax,
   duplicate keys, placeholder tokens, and retraction markers.
2. Optionally querying Crossref / OpenAlex public APIs (`--online`) to verify exact DOI
   existence, title similarity, and `is_retracted` status, or deterministically generating
   canonical BibTeX from a verified DOI (`fetch-bibtex`).
"""
from __future__ import annotations

import argparse
from difflib import SequenceMatcher
import json
from pathlib import Path
import re
import urllib.parse
import urllib.request
from typing import Any

DOI_RE = re.compile(r"^10\.\d{4,9}/[-._;()/:A-Za-z0-9]+$")
PMID_RE = re.compile(r"^\d{6,9}$")
ARXIV_RE = re.compile(r"^(?:arXiv:)?\d{4}\.\d{4,5}(?:v\d+)?$", re.IGNORECASE)
BIB_ENTRY_RE = re.compile(r"@(\w+)\s*\{\s*([^,\s]+)\s*,([\s\S]*?)\n\}", re.MULTILINE)
BIB_FIELD_RE = re.compile(r"(\w+)\s*=\s*(?:\{((?:[^{}]|\{[^{}]*\})*)\}|\"([^\"]*)\"|(\d+))")

RETRACTION_MARKERS = (
    "retracted",
    "retraction notice",
    "withdrawn:",
    "[retracted]",
)
SUSPICIOUS_PLACEHOLDERS = (
    "10.1000/",
    "10.1234/",
    "10.9999/",
    "author et al",
    "todo",
    "tbd",
    "placeholder",
)


def parse_bibtex(text: str) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    # Normalize trailing braces on single-line or compact entries
    padded = text.strip() + "\n"
    for m in BIB_ENTRY_RE.finditer(padded):
        etype, key, body = m.group(1).lower(), m.group(2).strip(), m.group(3)
        fields: dict[str, str] = {}
        for fm in BIB_FIELD_RE.finditer(body):
            fname = fm.group(1).lower()
            fval = fm.group(2) if fm.group(2) is not None else (fm.group(3) if fm.group(3) is not None else fm.group(4) or "")
            fields[fname] = re.sub(r"\s+", " ", fval).strip()
        entries.append({"entry_type": etype, "key": key, "fields": fields})
    return entries


def _normalize_doi(raw: str) -> str:
    s = raw.strip()
    for prefix in ("https://doi.org/", "http://doi.org/", "https://dx.doi.org/", "doi:"):
        if s.lower().startswith(prefix):
            s = s[len(prefix) :].strip()
    return s


def _query_openalex_doi(doi: str, timeout: float = 6.0) -> dict[str, Any] | None:
    url = f"https://api.openalex.org/works/https://doi.org/{urllib.parse.quote(doi)}"
    req = urllib.request.Request(url, headers={"User-Agent": "OPL-MAS-CitationVerifier/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def audit_bibtex_file(bib_path: Path, *, online: bool = False) -> dict[str, Any]:
    raw = bib_path.read_text(encoding="utf-8")
    entries = parse_bibtex(raw)
    seen_keys: set[str] = set()
    issues: list[dict[str, Any]] = []

    for e in entries:
        key = e["key"]
        f = e["fields"]
        if key in seen_keys:
            issues.append({"key": key, "severity": "error", "code": "duplicate_citation_key", "detail": f"Duplicate BibTeX key '{key}'"})
        seen_keys.add(key)

        for req_field in ("title", "author", "year"):
            if not f.get(req_field):
                issues.append({"key": key, "severity": "error", "code": f"missing_{req_field}", "detail": f"Entry '{key}' is missing required field '{req_field}'"})

        title_lower = (f.get("title") or "").lower()
        author_lower = (f.get("author") or "").lower()
        doi_raw = _normalize_doi(f.get("doi") or "")
        pmid_raw = (f.get("pmid") or "").strip()
        eprint_raw = (f.get("eprint") or f.get("arxivid") or "").strip()

        for marker in RETRACTION_MARKERS:
            if marker in title_lower:
                issues.append({"key": key, "severity": "error", "code": "retracted_work_title_marker", "detail": f"Title contains retraction marker '{marker}'"})

        combined_check = f"{title_lower} {author_lower} {doi_raw.lower()}"
        for ph in SUSPICIOUS_PLACEHOLDERS:
            if ph in combined_check:
                issues.append({"key": key, "severity": "error", "code": "placeholder_or_fake_identifier", "detail": f"Detected placeholder pattern '{ph}'"})

        if doi_raw and not DOI_RE.match(doi_raw):
            issues.append({"key": key, "severity": "error", "code": "invalid_doi_syntax", "detail": f"Malformed DOI '{doi_raw}'"})
        if pmid_raw and not PMID_RE.match(pmid_raw):
            issues.append({"key": key, "severity": "error", "code": "invalid_pmid_syntax", "detail": f"Malformed PMID '{pmid_raw}'"})
        if eprint_raw and not ARXIV_RE.match(eprint_raw):
            issues.append({"key": key, "severity": "warning", "code": "unrecognized_eprint_syntax", "detail": f"Unusual arXiv/eprint id '{eprint_raw}'"})
        if not (doi_raw or pmid_raw or eprint_raw or f.get("url")):
            issues.append({"key": key, "severity": "warning", "code": "missing_verifiable_identifier", "detail": "No DOI, PMID, arXiv ID, or URL present for provenance audit"})

        if online and doi_raw and DOI_RE.match(doi_raw):
            work = _query_openalex_doi(doi_raw)
            if work is None:
                issues.append({"key": key, "severity": "error", "code": "doi_not_resolvable_in_openalex", "detail": f"DOI '{doi_raw}' could not be verified in OpenAlex"})
            else:
                if work.get("is_retracted") is True:
                    issues.append({"key": key, "severity": "error", "code": "retracted_in_openalex", "detail": f"DOI '{doi_raw}' is flagged as RETRACTED in OpenAlex"})
                oa_title = (work.get("title") or "").strip()
                if oa_title and f.get("title"):
                    sim = SequenceMatcher(None, oa_title.lower(), f["title"].lower()).ratio()
                    if sim < 0.55:
                        issues.append(
                            {
                                "key": key,
                                "severity": "error",
                                "code": "title_doi_mismatch",
                                "detail": f"BibTeX title does not match DOI metadata (similarity={sim:.2f}, canonical='{oa_title}')",
                            }
                        )

    error_count = sum(1 for i in issues if i["severity"] == "error")
    return {
        "schema": "mas.citation_verification_report.v1",
        "ok": error_count == 0,
        "entry_count": len(entries),
        "error_count": error_count,
        "warning_count": len(issues) - error_count,
        "online_checked": online,
        "issues": issues,
    }


def fetch_bibtex_by_doi(doi_input: str) -> str:
    doi = _normalize_doi(doi_input)
    if not DOI_RE.match(doi):
        raise ValueError(f"Invalid DOI syntax: {doi_input}")
    url = f"https://doi.org/{urllib.parse.quote(doi)}"
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/x-bibtex; charset=utf-8",
            "User-Agent": "OPL-MAS-CitationVerifier/1.0",
        },
    )
    with urllib.request.urlopen(req, timeout=8.0) as resp:
        return resp.read().decode("utf-8").strip()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Deterministic BibTeX & DOI/PMID Citation Auditor")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_aud = sub.add_parser("audit", help="Audit a .bib file for hallucinated, malformed, or retracted citations")
    p_aud.add_argument("--bib", required=True, type=Path)
    p_aud.add_argument("--online", action="store_true", help="Cross-check DOIs against OpenAlex API")

    p_fet = sub.add_parser("fetch-bibtex", help="Fetch canonical BibTeX deterministically from DOI")
    p_fet.add_argument("--doi", required=True)

    args = parser.parse_args(argv)
    if args.cmd == "audit":
        rep = audit_bibtex_file(args.bib, online=args.online)
        print(json.dumps(rep, indent=2, ensure_ascii=False))
        return 0 if rep["ok"] else 1
    print(fetch_bibtex_by_doi(args.doi))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
