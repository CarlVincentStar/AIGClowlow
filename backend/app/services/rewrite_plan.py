"""Pure rewrite run planning (v1.1).

Given a document plus the user's protected ids and an optional target set,
decide which segments are skipped (protected) and which are sent to the
provider, mutating segment state consistently via ``segment_state``.

Rules preserved from v1.0:
- Headings are always protected, even on a targeted retry.
- Protection flags are only (re)derived from ``protected_seg_ids`` on a full
  run; a targeted retry respects whatever protection was already decided.
- A (re)protected segment keeps the original text and drops any earlier
  accept/reject decision.
- A retried segment is reset to ``pending`` with its stale decision cleared.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.models.document import Document, Segment
from app.services.segment_state import mark_rewrite_started, mark_skipped


@dataclass
class RewriteRunPlan:
    skipped: list[Segment]
    targets: list[Segment]


def prepare_rewrite_run(
    document: Document,
    protected_seg_ids: list[int],
    target_seg_ids: list[int] | None = None,
) -> RewriteRunPlan:
    protected_ids = set(protected_seg_ids)
    target_id_set = set(target_seg_ids) if target_seg_ids is not None else None
    skipped: list[Segment] = []
    targets: list[Segment] = []

    for segment in document.segments:
        if target_id_set is not None and segment.seg_id not in target_id_set:
            continue

        if segment.type == "heading":
            segment.protected = True

        if target_id_set is None:
            segment.protected = segment.protected or segment.seg_id in protected_ids

        if segment.protected:
            mark_skipped(segment)
            skipped.append(segment)
        else:
            mark_rewrite_started(segment)
            targets.append(segment)

    return RewriteRunPlan(skipped=skipped, targets=targets)
