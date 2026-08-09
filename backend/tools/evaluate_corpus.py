#!/usr/bin/env python3
"""Create offline evidence reports from user-provided CSV exports."""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import unicodedata
from pathlib import Path

# Running a file under ``tools/`` makes that directory sys.path[0]; add the
# backend root so this works from the documented ``cd backend`` invocation.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.evidence import evaluate_evidence, render_markdown


def _normalized_path_text(path: Path) -> str:
    return unicodedata.normalize("NFC", os.path.normpath(str(path.resolve()))).casefold()


def _same_directory(left: Path, right: Path) -> bool:
    if _normalized_path_text(left) == _normalized_path_text(right):
        return True
    try:
        return left.samefile(right)
    except OSError:
        return False


def _filesystem_equivalent(left: Path, right: Path) -> bool:
    """Compare existing identity and conservative macOS-style path identity."""
    if left.resolve() == right.resolve():
        return True
    try:
        if left.samefile(right):
            return True
    except OSError:
        pass
    return _same_directory(left.parent, right.parent) and (
        unicodedata.normalize("NFC", left.name).casefold()
        == unicodedata.normalize("NFC", right.name).casefold()
    )


def _validate_report_paths(
    parser: argparse.ArgumentParser,
    json_path: Path,
    markdown_path: Path,
    input_paths: tuple[Path, ...],
) -> None:
    if json_path.resolve() == markdown_path.resolve():
        parser.error("JSON and Markdown outputs must be different files")
    resolved_inputs = {path.resolve() for path in input_paths}
    if json_path.resolve() in resolved_inputs or markdown_path.resolve() in resolved_inputs:
        parser.error("report outputs must not overwrite an input CSV")
    pairs = [(json_path, markdown_path)] + [
        (output_path, input_path)
        for output_path in (json_path, markdown_path)
        for input_path in input_paths
    ]
    if any(_filesystem_equivalent(left, right) for left, right in pairs):
        parser.error("filesystem-equivalent paths are not allowed for report outputs or inputs")


def _atomic_write_text(path: Path, content: str, protected_paths: tuple[Path, ...]) -> None:
    """Atomically replace one report file using a sibling temporary file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temporary_path = Path(handle.name)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        if any(_filesystem_equivalent(path, protected) for protected in protected_paths):
            raise ValueError("filesystem-equivalent path appeared before atomic replacement")
        temporary_path.replace(path)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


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
    input_paths = (
        Path(args.manifest),
        Path(args.detectors),
        Path(args.blind_review),
    )
    _validate_report_paths(parser, json_path, markdown_path, input_paths)

    try:
        report = evaluate_evidence(args.manifest, args.detectors, args.blind_review)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    _validate_report_paths(parser, json_path, markdown_path, input_paths)
    try:
        _atomic_write_text(
            json_path,
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            (markdown_path, *input_paths),
        )
        _atomic_write_text(
            markdown_path,
            render_markdown(report),
            (json_path, *input_paths),
        )
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(f"release_gate={report['release_gate']}")
    print(f"json={json_path}")
    print(f"markdown={markdown_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
