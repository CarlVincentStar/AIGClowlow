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
    parser.add_argument("--detector-results", required=True, help="external_detector_results CSV")
    parser.add_argument("--blind-reviews", required=True, help="blind_review CSV")
    parser.add_argument("--json-output", required=True, help="output JSON path")
    parser.add_argument("--markdown-output", required=True, help="output Markdown path")
    args = parser.parse_args()

    try:
        report = evaluate_evidence(args.manifest, args.detector_results, args.blind_reviews)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    json_path = Path(args.json_output)
    markdown_path = Path(args.markdown_output)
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
