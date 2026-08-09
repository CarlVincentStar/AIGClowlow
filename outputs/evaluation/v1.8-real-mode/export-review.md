# v1.8 real-mode export review

Date: 2026-08-09

Source fixture: `outputs/test-fixtures/light_field_control_ai_generated_v1.docx`

## Mode boundary

The browser used `VITE_USE_MOCK=false` and called the running FastAPI service at
`http://127.0.0.1:8000`. The backend setting was `rewrite_provider=mock`, with no
external base URL or API key and quality-check disabled. This is a real HTTP,
storage, decision, export, and delete journey; the rewrite content remains demo
output and is not evidence about a real model or any external detector.

## Exported artifacts

| Artifact | SHA-256 |
| --- | --- |
| Source DOCX | `e7fe5f55325d69115122b43d1900d97441bf98ee78e8935187836e1ad4e9510e` |
| Exported DOCX | `efcdbba910faf28a8c6a96f753ce6f4203ad07c9cc7fbab50b3ce314f5329287` |
| Exported TXT | `bde49c8efabdebed6fe76f9dde97753d9de352df643d802a09be7f76c7f1a3f2` |
| Review ZIP | `71103ccdb29217875b7898e8cccc5f9a1cf517911f4f59eb6b1364729191f7e2` |
| WPS-rendered PDF | `a4fd02c9bb47642d9a3213d049716b26c3d5960330efe2dae241957a9f984fe6` |

The ZIP passed `unzip -t` and contains exactly the exported DOCX, exported TXT,
`quality_report.md`, and `decisions.json`.

## Decision evidence

- 160 segments: 93 `done`, 61 `skipped`/protected, and 6 `failed`.
- Human decisions before export: 92 accepted, 1 rejected, 67 not applicable or
  unresolved (61 protected plus 6 failed).
- The six failures were retained as review items rather than silently exported
  as accepted rewrites. They include citation order, number order, negation,
  comparison direction/participants, and excessive expansion gates.
- The review report labels all available rewrite evidence as `demo`, leaves
  aggregate risk values null, and states that inline-style placement is an
  approximate mapping that requires export review.

## Structural comparison

| OOXML structure | Source | Export | Result |
| --- | ---: | ---: | --- |
| Paragraphs | 115 | 115 | equal |
| Tables | 2 | 2 | equal |
| Table rows | 13 | 13 | equal |
| Table cells | 45 | 45 | equal |
| OMML math nodes | 50 | 50 | equal |
| Inline shapes | 0 | 0 | equal |
| Hyperlinks | 0 | 0 | equal |
| Drawings/media parts | 0 | 0 | equal |
| Sections | 1 | 1 | equal |

This supports structural preservation for this fixture only. The fixture has no
actual image/media part or hyperlink, so it cannot establish those two claims.

## Visual review

- WPS opened the exported DOCX locally and produced an 18-page Letter PDF. All
  18 pages were inspected: Chinese text was readable and no page-edge clipping
  or overlapping blocks were observed.
- The exported tables remain structurally intact but are not editorially usable:
  the Mock repeatedly appends “这一表述已按学术语气重新梳理”, turning concise cells
  into paragraphs and spreading tables across roughly three pages.
- WPS renders parts of several equations and the `5.5` heading inconsistently.
  OOXML inspection shows the heading text is still `5.5` and both files contain
  50 OMML math nodes, but no source-side WPS render was archived. The evidence
  therefore cannot assign the anomaly to the renderer/source or to export layout;
  it remains a visual-review limitation.
- LibreOffice opened and converted the DOCX, but its bundled font configuration
  rendered Chinese as squares and collapsed the result to 7 pages. That render
  proves openability only and is not counted as a visual-layout pass.

## Acceptance conclusion

Export transport, archive integrity, decisions, and the structures present in
this fixture pass. Content quality does not pass: the exported TXT shows repeated
“这一表述已按学术语气重新梳理” boilerplate on headings and table cells, producing
destructive table verbosity. No external-detector effectiveness conclusion can
be drawn from these artifacts.

## Reproduction

```bash
shasum -a 256 \
  outputs/test-fixtures/light_field_control_ai_generated_v1.docx \
  outputs/evaluation/v1.8-real-mode/exports/*

unzip -t \
  outputs/evaluation/v1.8-real-mode/exports/light_field_control_ai_generated_v1_复核包.zip

pdfinfo \
  outputs/evaluation/v1.8-real-mode/exports/light_field_control_ai_generated_v1_润色.pdf
```

The structural counts can be reproduced with `python-docx` plus `lxml` by
counting paragraphs/tables/rows/cells from both DOCX files and XPath-counting
`m:oMath | m:oMathPara`, `w:hyperlink`, and `w:drawing` in
`word/document.xml`.
