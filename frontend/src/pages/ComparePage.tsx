// 对比视图（C-04）+ 导出（C-05）+ 结果页常驻诚信提示（C-06）。
// 左原文右改写，逐段 diff 高亮；每段支持 接受 / 拒绝 / 手动编辑，编辑后 POST /api/segments/...。

import { useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { DiffView } from "../components/DiffView";
import { IntegrityBanner } from "../components/IntegrityNotice";
import { SEGMENT_TYPE_LABEL } from "../api/labels";
import type { DocumentModel, Segment, Strength, UploadResponse } from "../types";

interface Props {
  upload: UploadResponse;
  strength: Strength;
  onRestart: () => void;
}

export function ComparePage({ upload, strength, onRestart }: Props) {
  const [doc, setDoc] = useState<DocumentModel | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);
  const [retryingId, setRetryingId] = useState<number | null>(null);

  useEffect(() => {
    api
      .getResult(upload.doc_id)
      .then(setDoc)
      .catch((e) => setError(e instanceof Error ? e.message : "加载结果失败"));
  }, [upload.doc_id]);

  const stats = useMemo(() => {
    if (!doc) return { done: 0, failed: 0, skipped: 0 };
    return {
      done: doc.segments.filter((s) => s.status === "done").length,
      failed: doc.segments.filter((s) => s.status === "failed").length,
      skipped: doc.segments.filter((s) => s.status === "skipped").length,
    };
  }, [doc]);

  function patchSegment(segId: number, patch: Partial<Segment>) {
    setDoc((prev) =>
      prev
        ? { ...prev, segments: prev.segments.map((s) => (s.seg_id === segId ? { ...s, ...patch } : s)) }
        : prev,
    );
  }

  async function persist(seg: Segment, rewritten: string, accepted: boolean) {
    patchSegment(seg.seg_id, { rewritten, accepted });
    try {
      await api.updateSegment(upload.doc_id, seg.seg_id, { rewritten, accepted });
    } catch (e) {
      setError(e instanceof Error ? e.message : "保存段落失败");
    }
  }

  async function handleRetry(seg: Segment) {
    // 真正的单段重试：仅对该失败段调用 /api/segments/{doc}/{seg}/retry，
    // 轮询任务到终态后刷新结果。沿用用户上传时选择的强度与文档语言。
    setError(null);
    setRetryingId(seg.seg_id);
    try {
      const { task_id } = await api.retrySegment(upload.doc_id, seg.seg_id, {
        language: doc?.language ?? "zh",
        strength,
      });

      // 轮询直到终态（completed / completed_with_errors / failed）。
      const deadline = Date.now() + 60_000;
      // eslint-disable-next-line no-constant-condition
      while (true) {
        const t = await api.getTask(task_id);
        if (t.status === "failed") {
          throw new Error("该段重试失败，请稍后再试。");
        }
        if (t.status === "completed" || t.status === "completed_with_errors") {
          break;
        }
        if (Date.now() > deadline) {
          throw new Error("重试超时，请稍后再试。");
        }
        await new Promise((r) => setTimeout(r, 600));
      }

      const refreshed = await api.getResult(upload.doc_id);
      setDoc(refreshed);
    } catch (e) {
      setError(e instanceof Error ? e.message : "重试失败");
    } finally {
      setRetryingId(null);
    }
  }

  async function handleExport(format: "docx" | "txt") {
    setExporting(true);
    setError(null);
    try {
      const blob = await api.exportDoc(upload.doc_id, format);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      const base = upload.filename.replace(/\.[^.]+$/, "");
      a.download = `${base}_润色.${format}`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (e) {
      setError(e instanceof Error ? e.message : "导出失败");
    } finally {
      setExporting(false);
    }
  }

  if (error && !doc) {
    return <p className="rounded-lg bg-red-50 px-4 py-3 text-sm text-red-700">{error}</p>;
  }
  if (!doc) {
    return <p className="text-sm text-slate-500">加载结果中…</p>;
  }

  return (
    <div className="space-y-5">
      <IntegrityBanner />

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="text-sm text-slate-600">
          「{doc.filename}」· 共 {doc.segments.length} 段 · 已改写 {stats.done} · 保护 {stats.skipped}
          {stats.failed > 0 && <span className="text-red-600"> · 失败 {stats.failed}</span>}
        </div>
        <div className="flex gap-2">
          <button
            onClick={() => handleExport("docx")}
            disabled={exporting}
            className="rounded-lg bg-brand-600 px-4 py-2 text-sm font-medium text-white hover:bg-brand-700 disabled:opacity-50"
          >
            {exporting ? "导出中…" : "导出 .docx"}
          </button>
          <button
            onClick={() => handleExport("txt")}
            disabled={exporting}
            className="rounded-lg border border-slate-300 px-4 py-2 text-sm text-slate-600 hover:bg-slate-50 disabled:opacity-50"
          >
            导出 .txt
          </button>
          <button
            onClick={onRestart}
            className="rounded-lg border border-slate-300 px-4 py-2 text-sm text-slate-600 hover:bg-slate-50"
          >
            处理新文档
          </button>
        </div>
      </div>

      {error && <p className="rounded-lg bg-red-50 px-4 py-3 text-sm text-red-700">{error}</p>}

      <div className="space-y-3">
        {doc.segments.map((seg) => (
          <SegmentCard
            key={seg.seg_id}
            seg={seg}
            retrying={retryingId === seg.seg_id}
            onPersist={persist}
            onRetry={handleRetry}
          />
        ))}
      </div>
    </div>
  );
}

function SegmentCard({
  seg,
  retrying,
  onPersist,
  onRetry,
}: {
  seg: Segment;
  retrying: boolean;
  onPersist: (seg: Segment, rewritten: string, accepted: boolean) => void;
  onRetry: (seg: Segment) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(seg.rewritten ?? seg.text);

  const typeLabel = SEGMENT_TYPE_LABEL[seg.type] ?? seg.type;

  const statusBadge = () => {
    if (seg.status === "skipped")
      return <span className="rounded bg-slate-100 px-2 py-0.5 text-xs text-slate-500">保护区 · 未改写</span>;
    if (seg.status === "failed")
      return <span className="rounded bg-red-100 px-2 py-0.5 text-xs text-red-700">改写失败</span>;
    if (seg.accepted === true)
      return <span className="rounded bg-green-100 px-2 py-0.5 text-xs text-green-700">已接受</span>;
    if (seg.accepted === false)
      return <span className="rounded bg-amber-100 px-2 py-0.5 text-xs text-amber-700">已拒绝（保留原文）</span>;
    return null;
  };

  return (
    <div
      className={`rounded-xl border bg-white p-4 ${
        seg.status === "failed" ? "border-red-300" : "border-slate-200"
      }`}
    >
      <div className="mb-3 flex items-center gap-2">
        <span className="rounded bg-slate-100 px-1.5 py-0.5 text-xs text-slate-500">#{seg.seg_id}</span>
        <span className="rounded bg-slate-100 px-1.5 py-0.5 text-xs text-slate-500">{typeLabel}</span>
        {statusBadge()}
      </div>

      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        <div>
          <div className="mb-1 text-xs font-medium text-slate-400">原文</div>
          <p className="text-sm leading-relaxed text-slate-600">{seg.text}</p>
        </div>
        <div>
          <div className="mb-1 text-xs font-medium text-slate-400">改写（diff 高亮）</div>
          {seg.status === "skipped" ? (
            <p className="text-sm italic text-slate-400">该段为保护区，与原文一致。</p>
          ) : seg.status === "failed" ? (
            <div className="flex items-center gap-3">
              <p className="text-sm text-red-600">{seg.error ?? "改写失败"}</p>
              <button
                onClick={() => onRetry(seg)}
                disabled={retrying}
                className="rounded border border-red-300 px-2 py-1 text-xs text-red-700 hover:bg-red-50 disabled:opacity-50"
              >
                {retrying ? "重试中…" : "重试"}
              </button>
            </div>
          ) : editing ? (
            <textarea
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              rows={4}
              className="w-full rounded-lg border border-slate-300 p-2 text-sm"
            />
          ) : (
            <DiffView original={seg.text} rewritten={seg.rewritten ?? seg.text} />
          )}
        </div>
      </div>

      {seg.status !== "skipped" && seg.status !== "failed" && (
        <div className="mt-3 flex gap-2">
          {editing ? (
            <>
              <button
                onClick={() => {
                  onPersist(seg, draft, true);
                  setEditing(false);
                }}
                className="rounded-lg bg-brand-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-brand-700"
              >
                保存编辑
              </button>
              <button
                onClick={() => {
                  setDraft(seg.rewritten ?? seg.text);
                  setEditing(false);
                }}
                className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs text-slate-600 hover:bg-slate-50"
              >
                取消
              </button>
            </>
          ) : (
            <>
              <button
                onClick={() => onPersist(seg, seg.rewritten ?? seg.text, true)}
                className="rounded-lg border border-green-300 px-3 py-1.5 text-xs text-green-700 hover:bg-green-50"
              >
                接受
              </button>
              <button
                onClick={() => onPersist(seg, seg.text, false)}
                className="rounded-lg border border-amber-300 px-3 py-1.5 text-xs text-amber-700 hover:bg-amber-50"
              >
                拒绝（保留原文）
              </button>
              <button
                onClick={() => {
                  setDraft(seg.rewritten ?? seg.text);
                  setEditing(true);
                }}
                className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs text-slate-600 hover:bg-slate-50"
              >
                手动编辑
              </button>
            </>
          )}
        </div>
      )}
    </div>
  );
}
