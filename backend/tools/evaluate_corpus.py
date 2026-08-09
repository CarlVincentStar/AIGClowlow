#!/usr/bin/env python3
"""Create offline evidence reports from user-provided CSV exports."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Running a file under ``tools/`` makes that directory sys.path[0]; add the
# backend root so this works from the documented ``cd backend`` invocation.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.evidence import evaluate_evidence, render_markdown


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Summarize lawful external-detector CSV exports; never logs into or queries a detector."
    )
    parser.add_argument("--manifest", required=True, help="sample_manifest CSV")
    parser.add_argument("--detectors", "--detector-results", dest="detectors", required=True, help="external_detector_results CSV")
    parser.add_argument("--blind-review", "--blind-reviews", dest="blind_review", required=True, help="blind_review CSV")
    parser.add_argument("--out", help="directory for evidence_report.json and evidence_report.md")
    parser.add_argument("--json-output", help="legacy JSON output path")
    parser.add_argument("--markdown-output", help="legacy Markdown output path")
    args = parser.parse_args()

    try:
        report = evaluate_evidence(args.manifest, args.detectors, args.blind_review)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    if args.out:
        if args.json_output or args.markdown_output:
            parser.error("--out cannot be combined with --json-output or --markdown-output")
        output_directory = Path(args.out)
        json_path = output_directory / "evidence_report.json"
        markdown_path = output_directory / "evidence_report.md"
    elif args.json_output and args.markdown_output:
        json_path = Path(args.json_output)
        markdown_path = Path(args.markdown_output)
    else:
        parser.error("provide --out or both --json-output and --markdown-output")
    if json_path.resolve() == markdown_path.resolve():
        parser.error("JSON and Markdown outputs must be different files")
    json_path.parent.mkdir(parents=True, exist_ok=True)
    markdown_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    markdown_path.write_text(render_markdown(report), encoding="utf-8")
    print(f"release_gate={report['release_gate']}")
    print(f"json={json_path}")
    print(f"markdown={markdown_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
