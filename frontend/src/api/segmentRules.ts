// 前端共享段级规则（v1.1）：与后端 app/services/segment_state.py 语义对齐。
// ComparePage / Mock / UploadPage 不再各自手写判断，避免 Mock 与真实后端漂移。

import type { Segment } from "../types";

/** 与后端 can_bulk_accept 一致：跳过保护/未完成/已接受/显式拒绝的段。 */
export function canBulkAcceptSegment(segment: Segment): boolean {
  return (
    !segment.protected &&
    segment.status === "done" &&
    segment.rewritten !== null &&
    segment.accepted !== true &&
    segment.accepted !== false
  );
}

/** 保护区（含 skipped）：UI 中不可编辑、不可重试。 */
export function isLockedProtectedSegment(segment: Segment): boolean {
  return segment.protected || segment.status === "skipped";
}

/** 与后端 export_text 一致：保护/跳过/被拒段导出原文，否则优先改写文本。 */
export function exportPreviewText(segment: Segment): string {
  if (segment.protected || segment.status === "skipped" || segment.accepted === false) {
    return segment.text;
  }
  return segment.rewritten ?? segment.text;
}

/** 解析期已保护段的 ID 集合（标题/公式/参考文献等）。 */
export function parseProtectedIdSet(segments: Segment[]): Set<number> {
  return new Set(segments.filter((segment) => segment.protected).map((segment) => segment.seg_id));
}

/** Mock rewrite planning mirrors backend mark_skipped(): original text wins and stale decisions are cleared. */
export function markMockSkippedSegment(segment: Segment): void {
  segment.protected = true;
  segment.rewritten = segment.text;
  segment.status = "skipped";
  segment.error = null;
  segment.accepted = null;
  segment.quality_report = null;
}

/** Mock rewrite planning mirrors backend mark_rewrite_started(): invalidate the previous result immediately. */
export function prepareMockRewriteSegment(segment: Segment): void {
  segment.status = "pending";
  segment.rewritten = null;
  segment.error = null;
  segment.accepted = null;
  segment.quality_report = null;
}

/** Mock rewrite completion mirrors backend mark_rewrite_done(). */
export function markMockRewriteDone(segment: Segment, rewritten: string): void {
  segment.rewritten = rewritten;
  segment.status = "done";
  segment.error = null;
  segment.accepted = null;
}

/** Mock rewrite failure mirrors backend mark_rewrite_failed(). */
export function markMockRewriteFailed(segment: Segment, error: string): void {
  segment.status = "failed";
  segment.error = error;
}
