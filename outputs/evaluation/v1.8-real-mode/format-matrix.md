# Real HTTP format matrix

Date: 2026-08-09

Endpoint: `http://127.0.0.1:8000`

Provider: backend `mock`

Reproduction script: `backend/tools/acceptance_format_matrix.py`

Machine-readable observed result: [format-matrix-results.json](format-matrix-results.json)

Each valid row exercised upload → diagnostics → rewrite → poll → result →
accept-all → DOCX/TXT/ZIP export → delete against the running FastAPI process.
The corrupt row stops at the expected upload error.

| Case | Upload / diagnostics / rewrite | Terminal result | Exports | Delete |
| --- | --- | --- | --- | --- |
| English DOCX | 200 / 200 / 200 | `completed_with_errors`; 0 done, 1 protected, 1 failed | DOCX/TXT/ZIP 200; ZIP 4 members and `testzip=None` | 200 |
| Chinese TXT | 200 / 200 / 200 | `completed`; 2 done, 2 accepted | DOCX/TXT/ZIP 200; ZIP valid | 200 |
| English PDF | 200 / 200 / 200 | `completed_with_errors`; 0 done, 1 failed | DOCX/TXT/ZIP 200; ZIP valid | 200 |
| Chinese filename DOCX | 200 / 200 / 200 | `completed`; 2 done, 2 accepted | DOCX/TXT/ZIP 200; ZIP valid | 200 |
| Corrupted DOCX | 400 | `无法读取 DOCX 文件，请确认文件未损坏。` | not attempted | not created |

The format and filename plumbing passes this matrix. English DOCX/PDF rewrite
quality does not pass: every editable English sample failed or was protected,
even though original-content exports remained available. This is an explicit
rewrite-quality gap, not an export failure.

The provided Chinese DOCX separately completed the desktop browser journey with
92 accepted / 1 rejected, all three exports, and deletion. The 390×844 run
reached the same result counts, exported with 0 accepted / 0 rejected, and then
deleted the document; it did not repeat the desktop decisions. The auxiliary
format rows above are real HTTP journeys, not claims that every format was
manually repeated in both viewports.

The script generates all five small inputs in a temporary directory, refuses to
run against a non-Mock provider, removes each created backend document through
the public delete endpoint, and deletes the temporary input directory on exit.

Exact matrix command, with the backend already listening on port 8000:

```bash
ACCEPTANCE_PY=/path/to/python-with-backend-requirements
SMOKE_API=http://127.0.0.1:8000 \
  "$ACCEPTANCE_PY" backend/tools/acceptance_format_matrix.py \
  --json-output outputs/evaluation/v1.8-real-mode/format-matrix-results.json
```

Observed result: `FORMAT MATRIX PASS`. The pass means supported-format HTTP and
cleanup contracts passed; the per-row terminal counts above still expose the
English rewrite-quality failure.

Reusable main-path smoke command:

```bash
ACCEPTANCE_PY=/path/to/python-with-backend-requirements
SMOKE_API=http://127.0.0.1:8000 \
  "$ACCEPTANCE_PY" backend/tools/http_smoke.py
```

Observed result: `SMOKE PASS`; 7 segments, 6 done, active-task repeat rewrite
returned 409, TXT/DOCX/ZIP exports passed, and delete returned 200.
