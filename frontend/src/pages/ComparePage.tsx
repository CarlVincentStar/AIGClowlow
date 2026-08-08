// 对比视图（C-04）+ 导出（C-05）+ 结果页常驻诚信提示（C-06）。
// 左原文右改写，逐段 diff 高亮；每段支持 接受 / 拒绝 / 手动编辑，编辑后 POST /api/segments/...。

import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api";
import { activeTaskIdFromConflict, isActiveTaskConflict } from "../api/client";
import { pollTaskUntilTerminal } from "../api/taskPolling";
import { stripLegacyMockPrefix } from "../api/textCleanup";
import { canBulkAcceptSegment, isLockedProtectedSegment } from "../api/segmentRules";
import { DiffView } from "../components/DiffView";
import { EvaluationPanel } from "../components/EvaluationPanel";
import { IntegrityBanner } from "../components/IntegrityNotice";
import { SegmentBulkToolbar } from "../components/SegmentBulkToolbar";
import type { SegmentFilter } from "../components/SegmentBulkToolbar";
import { QualitySummaryPanel } from "../components/QualitySummaryPanel";
import { Badge, Button, Panel, Textarea, cx } from "../components/ui";
import { SEGMENT_TYPE_LABEL } from "../api/labels";
import type {
  DocumentEvaluation,
  DocumentModel,
  DocumentQualitySummary,
  Segment,
  UploadResponse,
} from "../types";
import type { RewriteConfig } from "../App";

interface Props {
  upload: UploadResponse;
  config: RewriteConfig;
  onRestart: () => void;
}

type ActivityStatus = "checking" | "idle" | "active" | "unknown";
type PollOptions = NonNullable<Parameters<typeof pollTaskUntilTerminal>[2]>;

interface PollOwner {
  generation: number;
  taskId: string | null;
  promise: Promise<boolean> | null;
}

export function ComparePage({ upload, config, onRestart }: Props) {
  const strength = config.strength;
  const [doc, setDoc] = useState<DocumentModel | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [retryingId, setRetryingId] = useState<number | null>(null);
  const [acceptingAll, setAcceptingAll] = useState(false);
  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set());
  const [filter, setFilter] = useState<SegmentFilter>("all");
  const [bulkBusy, setBulkBusy] = useState(false);
  const [summary, setSummary] = useState<DocumentQualitySummary | null>(null);
  const [evaluation, setEvaluation] = useState<DocumentEvaluation | null>(null);
  const [riskRetryBusy, setRiskRetryBusy] = useState(false);
  const [activeTaskId, setActiveTaskId] = useState<string | null>(null);
  const [activityStatus, setActivityStatus] = useState<ActivityStatus>("checking");
  const mountedRef = useRef(true);
  const pollOwnerRef = useRef<PollOwner>({ generation: 0, taskId: null, promise: null });

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      const current = pollOwnerRef.current;
      pollOwnerRef.current = {
        generation: current.generation + 1,
        taskId: null,
        promise: null,
      };
    };
  }, []);

  useEffect(() => {
    api
      .getResult(upload.doc_id)
      .then(setDoc)
      .catch((e) => setError(e instanceof Error ? e.message : "加载结果失败"));
  }, [upload.doc_id]);

  useEffect(() => {
    void checkDocumentActivity();
  }, [upload.doc_id]);

  // 文档级质量摘要与本地评估随结果与每次复核操作刷新；失败不阻断主流程。
  useEffect(() => {
    if (!doc) return;
    api
      .getSummary(upload.doc_id)
      .then(setSummary)
      .catch(() => setSummary(null));
    api
      .getEvaluation(upload.doc_id)
      .then(setEvaluation)
      .catch(() => setEvaluation(null));
  }, [doc, upload.doc_id]);

  // 重试 / 批量操作 / 一键接受 / 结果刷新后，剔除已不可勾选的段，避免选择集漂移。
  useEffect(() => {
    if (!doc) return;
    setSelectedIds((prev) => {
      const validIds = new Set(
        doc.segments
          .filter((segment) => !isLockedProtectedSegment(segment))
          .map((segment) => segment.seg_id),
      );
      const next = new Set([...prev].filter((segId) => validIds.has(segId)));
      return next.size === prev.size ? prev : next;
    });
  }, [doc]);

  // 仅未锁定段（非保护/非 skipped）可被勾选参与批量操作。
  const visibleSegments = useMemo(() => {
    if (!doc) return [];
    return doc.segments.filter((seg) => matchesFilter(seg, filter));
  }, [doc, filter]);

  const stats = useMemo(() => {
    if (!doc) return { done: 0, failed: 0, skipped: 0 };
    return {
      done: doc.segments.filter((s) => s.status === "done").length,
      failed: doc.segments.filter((s) => s.status === "failed").length,
      skipped: doc.segments.filter((s) => s.status === "skipped").length,
    };
  }, [doc]);

  const acceptAllCount = useMemo(() => {
    if (!doc) return 0;
    // 与后端 accept-all 语义一致（共享规则 canBulkAcceptSegment）。
    return doc.segments.filter(canBulkAcceptSegment).length;
  }, [doc]);

  // Fail closed until the backend has positively confirmed the document idle.
  const taskActive = activityStatus !== "idle";

  function newPollOwner(taskId: string | null): PollOwner {
    const owner: PollOwner = {
      generation: pollOwnerRef.current.generation + 1,
      taskId,
      promise: null,
    };
    pollOwnerRef.current = owner;
    return owner;
  }

  function ownsPolling(owner: PollOwner): boolean {
    return mountedRef.current && pollOwnerRef.current === owner;
  }

  async function checkDocumentActivity() {
    const owner = newPollOwner(null);
    setActivityStatus("checking");
    try {
      const { active_task_id: taskId } = await api.getActiveTask(upload.doc_id);
      if (!ownsPolling(owner)) return;
      if (taskId) {
        observeConflictingTask(taskId);
      } else {
        const refreshed = await api.getResult(upload.doc_id);
        if (!ownsPolling(owner)) return;
        setDoc(refreshed);
        setActiveTaskId(null);
        setActivityStatus("idle");
        owner.promise = null;
      }
    } catch {
      if (ownsPolling(owner)) setActivityStatus("unknown");
    }
  }

  async function waitForQueuedTask(
    taskId: string,
    options: PollOptions,
  ): Promise<boolean> {
    if (!mountedRef.current) return false;
    const existing = pollOwnerRef.current;
    if (existing.taskId === taskId && existing.promise) return existing.promise;

    const owner = newPollOwner(taskId);
    setActiveTaskId(taskId);
    setActivityStatus("active");
    const monitor = (async () => {
      let terminalError: string | null = null;
      try {
        const pending = await api.getResult(upload.doc_id);
        if (ownsPolling(owner)) setDoc(pending);
      } catch {
        // Polling can still establish whether the task is terminal.
      }

      try {
        await pollTaskUntilTerminal(api, taskId, {
          ...options,
          isCancelled: () => !ownsPolling(owner) || Boolean(options.isCancelled?.()),
        });
      } catch {
        if (!ownsPolling(owner)) return false;
        try {
          const snapshot = await api.getTask(taskId);
          if (!ownsPolling(owner)) return false;
          if (!isTerminalTaskStatus(snapshot.status)) {
            owner.promise = null;
            setActivityStatus("unknown");
            setError(null);
            return false;
          }
          if (snapshot.status === "failed") {
            terminalError = snapshot.error
              ? `后台任务失败：${snapshot.error}`
              : "后台任务失败，请稍后再试。";
          }
        } catch {
          if (!ownsPolling(owner)) return false;
          owner.promise = null;
          setActivityStatus("unknown");
          setError(null);
          return false;
        }
      }

      try {
        const refreshed = await api.getResult(upload.doc_id);
        if (!ownsPolling(owner)) return false;
        setDoc(refreshed);
      } catch {
        if (!ownsPolling(owner)) return false;
        owner.promise = null;
        setActivityStatus("unknown");
        setError(null);
        return false;
      }

      if (!ownsPolling(owner)) return false;
      pollOwnerRef.current = { generation: owner.generation, taskId: null, promise: null };
      setActiveTaskId(null);
      setActivityStatus("idle");
      if (terminalError) setError(terminalError);
      return true;
    })();
    owner.promise = monitor;
    return monitor;
  }

  function observeConflictingTask(taskId: string) {
    void waitForQueuedTask(taskId, {
      timeoutMs: 90_000,
      intervalMs: 600,
      failedMessage: "后台任务失败",
      timeoutMessage: "后台任务仍在处理中，请稍后刷新。",
    });
  }

  function reportActionError(e: unknown, fallback: string) {
    const conflictingTaskId = activeTaskIdFromConflict(e);
    if (conflictingTaskId) {
      setError(null);
      observeConflictingTask(conflictingTaskId);
      return;
    }
    setError(describeActionError(e, fallback));
  }

  async function handleAcceptAll() {
    if (!doc || taskActive || acceptAllCount === 0) return;
    setAcceptingAll(true);
    setError(null);
    try {
      const { segments } = await api.acceptAllSegments(upload.doc_id);
      setDoc((prev) => (prev ? { ...prev, segments } : prev));
    } catch (e) {
      reportActionError(e, "一键接受失败");
    } finally {
      setAcceptingAll(false);
    }
  }

  function toggleSelected(segId: number) {
    if (taskActive) return;
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(segId)) next.delete(segId);
      else next.add(segId);
      return next;
    });
  }

  async function handleBulkAction(action: "accept" | "reject") {
    if (!doc || taskActive || selectedIds.size === 0) return;
    setBulkBusy(true);
    setError(null);
    try {
      const { segments } = await api.bulkUpdateSegments(upload.doc_id, {
        action,
        seg_ids: [...selectedIds],
      });
      setDoc((prev) => (prev ? { ...prev, segments } : prev));
      setSelectedIds(new Set());
    } catch (e) {
      reportActionError(e, "批量操作失败");
    } finally {
      setBulkBusy(false);
    }
  }

  async function handleBulkRetry() {
    if (!doc || taskActive || selectedIds.size === 0) return;
    setBulkBusy(true);
    setError(null);
    try {
      const { task_id } = await api.retrySegmentsBatch(upload.doc_id, {
        seg_ids: [...selectedIds],
        language: doc.language ?? config.language,
        strength,
        preset: config.preset,
        protected_terms: config.protectedTerms,
        style_profile: config.styleProfile,
        change_density: config.changeDensity,
      });
      const terminal = await waitForQueuedTask(task_id, {
        timeoutMs: 90_000,
        intervalMs: 600,
        failedMessage: "批量重试失败",
        timeoutMessage: "批量重试超时，请稍后再试。",
      });
      if (!terminal) return;
      if (!mountedRef.current) return;
      setSelectedIds(new Set());
    } catch (e) {
      reportActionError(e, "批量重试失败");
    } finally {
      setBulkBusy(false);
    }
  }

  // 表达提示定向重试：对本地启发式建议重试的可改写段，
  // 复用现有 retry-batch。受保护/失败段不会进入候选（评估层已排除）。
  async function handleRetryRisky(segIds: number[]) {
    if (!doc || taskActive || segIds.length === 0) return;
    setRiskRetryBusy(true);
    setError(null);
    try {
      const { task_id } = await api.retrySegmentsBatch(upload.doc_id, {
        seg_ids: segIds,
        language: doc.language ?? config.language,
        strength,
        preset: config.preset,
        protected_terms: config.protectedTerms,
        style_profile: config.styleProfile,
        change_density: config.changeDensity,
      });
      const terminal = await waitForQueuedTask(task_id, {
        timeoutMs: 90_000,
        intervalMs: 600,
        failedMessage: "风险定向重试失败",
        timeoutMessage: "风险定向重试超时，请稍后再试。",
      });
      if (!terminal) return;
      if (!mountedRef.current) return;
      setSelectedIds(new Set());
    } catch (e) {
      reportActionError(e, "风险定向重试失败");
    } finally {
      setRiskRetryBusy(false);
    }
  }

  function patchSegment(segId: number, patch: Partial<Segment>) {
    setDoc((prev) =>
      prev
        ? { ...prev, segments: prev.segments.map((s) => (s.seg_id === segId ? { ...s, ...patch } : s)) }
        : prev,
    );
  }

  async function persist(seg: Segment, rewritten: string, accepted: boolean) {
    if (taskActive) return;
    const before = { ...seg };
    const cleaned = accepted ? stripLegacyMockPrefix(rewritten) : seg.text;
    patchSegment(seg.seg_id, { rewritten: cleaned, accepted });
    try {
      const { segment } = await api.updateSegment(upload.doc_id, seg.seg_id, { rewritten: cleaned, accepted });
      patchSegment(seg.seg_id, segment);
    } catch (e) {
      patchSegment(seg.seg_id, before);
      reportActionError(e, "保存段落失败");
    }
  }

  async function handleRetry(seg: Segment) {
    // 真正的单段重试：仅对该失败段调用 /api/segments/{doc}/{seg}/retry，
    // 轮询任务到终态后刷新结果。沿用用户上传时选择的语言、强度、场景预设与术语保护。
    if (taskActive) return;
    setError(null);
    setRetryingId(seg.seg_id);
    try {
      const { task_id } = await api.retrySegment(upload.doc_id, seg.seg_id, {
        language: doc?.language ?? config.language,
        strength,
        preset: config.preset,
        protected_terms: config.protectedTerms,
        style_profile: config.styleProfile,
        change_density: config.changeDensity,
      });

      // 轮询直到终态（completed / completed_with_errors / failed）。
      const terminal = await waitForQueuedTask(task_id, {
        timeoutMs: 60_000,
        intervalMs: 600,
        failedMessage: "该段重试失败",
        timeoutMessage: "重试超时，请稍后再试。",
      });
      if (!terminal) return;
    } catch (e) {
      reportActionError(e, "重试失败");
    } finally {
      setRetryingId(null);
    }
  }

  async function handleExport(format: "docx" | "txt", deleteAfterExport = false) {
    if (taskActive) return;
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

      if (deleteAfterExport) {
        await api.deleteDocument(upload.doc_id);
        onRestart();
      }
    } catch (e) {
      reportActionError(e, "导出失败");
    } finally {
      setExporting(false);
    }
  }

  async function handleExportPackage() {
    if (taskActive) return;
    setExporting(true);
    setError(null);
    try {
      const blob = await api.exportPackage(upload.doc_id);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      const base = upload.filename.replace(/\.[^.]+$/, "");
      a.download = `${base}_复核包.zip`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (e) {
      reportActionError(e, "导出复核包失败");
    } finally {
      setExporting(false);
    }
  }

  async function handleDelete() {
    if (taskActive) return;
    const confirmed = window.confirm("删除后将清除本次上传文档、改写结果和相关任务记录。确认删除？");
    if (!confirmed) return;

    setDeleting(true);
    setError(null);
    try {
      await api.deleteDocument(upload.doc_id);
      onRestart();
    } catch (e) {
      reportActionError(e, "删除失败");
    } finally {
      setDeleting(false);
    }
  }

  if (error && !doc) {
    return <p className="rounded-lg bg-rose-50 px-4 py-3 text-sm text-rose-700">{error}</p>;
  }
  if (!doc) {
    return <p className="text-sm text-slate-500">加载结果中…</p>;
  }

  const meta = doc.meta?.rewrite;

  return (
    <div className="space-y-5">
      <IntegrityBanner />

      <Panel className="space-y-4">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0 space-y-2">
            <h2 className="truncate text-lg font-semibold text-slate-900">{doc.filename}</h2>
            <div className="flex flex-wrap items-center gap-1.5">
              <Badge tone="neutral">共 {doc.segments.length} 段</Badge>
              <Badge tone="success">已改写 {stats.done}</Badge>
              <Badge tone="neutral">保护 {stats.skipped}</Badge>
              {stats.failed > 0 && <Badge tone="danger">失败 {stats.failed}</Badge>}
            </div>
            {meta && (
              <p className="text-xs text-slate-400" title={`策略来源：${meta.system_prompt_source}`}>
                {meta.provider === "provider_a" ? "第三方 API" : "Mock 演示"} · 强度 {meta.strength} · 策略{" "}
                {meta.prompt_profile}
              </p>
            )}
          </div>

          <div className="flex flex-col items-stretch gap-2 sm:items-end">
            <div className="flex flex-wrap gap-2 sm:justify-end">
              <Button
                tone="success"
                variant="soft"
                onClick={handleAcceptAll}
                disabled={taskActive || acceptingAll || exporting || deleting || acceptAllCount === 0}
                title={acceptAllCount > 0 ? `接受 ${acceptAllCount} 个已改写段落` : "没有可接受的改写段落"}
              >
                {acceptingAll ? "接受中…" : `一键接受${acceptAllCount > 0 ? ` ${acceptAllCount}` : ""}`}
              </Button>
              <Button
                tone="brand"
                variant="solid"
                onClick={() => handleExport("docx")}
                disabled={taskActive || exporting || deleting}
              >
                {exporting ? "导出中…" : "导出 .docx"}
              </Button>
            </div>
            <div className="flex flex-wrap gap-2 sm:justify-end">
              <Button size="sm" onClick={() => handleExport("txt")} disabled={taskActive || exporting || deleting}>
                导出 .txt
              </Button>
              <Button size="sm" onClick={handleExportPackage} disabled={taskActive || exporting || deleting}>
                导出复核包 .zip
              </Button>
              <Button size="sm" onClick={() => handleExport("docx", true)} disabled={taskActive || exporting || deleting}>
                导出并删除
              </Button>
              <Button size="sm" onClick={onRestart} disabled={deleting}>
                处理新文档
              </Button>
              <Button tone="danger" size="sm" onClick={handleDelete} disabled={taskActive || exporting || deleting}>
                {deleting ? "删除中…" : "删除本次数据"}
              </Button>
            </div>
          </div>
        </div>
      </Panel>

      {taskActive && (
        <div
          className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-800"
          title={activeTaskId ? `当前任务：${activeTaskId}` : undefined}
        >
          <span>{activityMessage(activityStatus)}</span>
          {activityStatus === "unknown" && (
            <Button size="sm" variant="soft" onClick={() => void checkDocumentActivity()}>
              重新检查任务状态
            </Button>
          )}
        </div>
      )}

      {summary && <QualitySummaryPanel summary={summary} />}

      {evaluation && (
        <EvaluationPanel
          evaluation={evaluation}
          onRetryRisky={handleRetryRisky}
          busy={taskActive || riskRetryBusy || bulkBusy}
        />
      )}

      {error && <p className="rounded-lg bg-rose-50 px-4 py-3 text-sm text-rose-700">{error}</p>}

      <SegmentBulkToolbar
        selectedCount={selectedIds.size}
        filter={filter}
        onFilterChange={setFilter}
        onAccept={() => handleBulkAction("accept")}
        onReject={() => handleBulkAction("reject")}
        onRetry={handleBulkRetry}
        busy={taskActive || bulkBusy}
      />

      {config.styleSampleConfigured && (
        <p className="text-xs text-slate-400">
          单段 / 批量重试会沿用上传时选择的风格档位与改写密度，但出于隐私不会复用自定义风格样文原文。
        </p>
      )}

      <div className="space-y-3">
        {visibleSegments.length === 0 && (
          <p className="rounded-lg bg-slate-50 px-4 py-3 text-sm text-slate-500">
            当前筛选条件下没有段落。
          </p>
        )}
        {visibleSegments.map((seg) => (
          <SegmentCard
            key={seg.seg_id}
            seg={seg}
            retrying={retryingId === seg.seg_id}
            selectable={!isLockedProtectedSegment(seg)}
            actionsDisabled={taskActive}
            selected={selectedIds.has(seg.seg_id)}
            onToggleSelected={toggleSelected}
            onPersist={persist}
            onRetry={handleRetry}
          />
        ))}
      </div>
    </div>
  );
}

// 改写 / 重试 / 删除入口收到 409（active task guard）时给出统一、克制的提示，
// 保留当前页面状态；其余错误回退到后端 detail 或给定文案。
const ACTIVE_TASK_MESSAGE = "当前文档已有任务处理中，请等待任务完成后再操作。";
const ACTIVITY_UNKNOWN_MESSAGE =
  "暂时无法确认任务是否结束。为避免覆盖结果，编辑、接受、拒绝、重试、导出和删除仍保持停用。";

function activityMessage(status: ActivityStatus): string {
  if (status === "checking") return "正在确认文档任务状态，相关操作暂时停用。";
  if (status === "unknown") return ACTIVITY_UNKNOWN_MESSAGE;
  return `${ACTIVE_TASK_MESSAGE} 编辑、接受、拒绝、重试、导出和删除已暂时停用。`;
}

function isTerminalTaskStatus(status: string): boolean {
  return status === "completed" || status === "completed_with_errors" || status === "failed";
}

function describeActionError(e: unknown, fallback: string): string {
  if (isActiveTaskConflict(e)) return ACTIVE_TASK_MESSAGE;
  return e instanceof Error ? e.message : fallback;
}

function matchesFilter(seg: Segment, filter: SegmentFilter): boolean {
  switch (filter) {
    case "review":
      return seg.quality_report?.action === "review" || seg.quality_report?.action === "retry";
    case "failed":
      return seg.status === "failed";
    case "unreviewed":
      return (
        !isLockedProtectedSegment(seg) &&
        seg.status === "done" &&
        seg.accepted !== true &&
        seg.accepted !== false
      );
    case "accepted":
      return seg.accepted === true;
    case "rejected":
      return seg.accepted === false;
    case "all":
    default:
      return true;
  }
}

export function getQualityBadgePresentation(report: NonNullable<Segment["quality_report"]>) {
  const sourceLabel = {
    demo: "演示数据",
    local_heuristic: "本地提示",
    provider_review: "Provider 复核",
    external_detector: "外部检测结果",
  }[report.evidence_level];
  const meaningLabel = {
    not_checked: "语义未检查",
    needs_review: "语义待复核",
    passed: "语义检查通过",
    failed: "语义检查失败",
  }[report.meaning_check_status];
  const actionLabel =
    report.action === "fail"
      ? "未通过"
      : report.action === "retry" || report.action === "review"
        ? "需复核"
        : null;
  const label = [sourceLabel, meaningLabel, actionLabel].filter(Boolean).join(" · ");
  const tone: "success" | "danger" | "review" =
    report.action === "fail" || report.meaning_check_status === "failed"
      ? "danger"
      : report.action === "pass" && report.meaning_check_status === "passed"
        ? "success"
        : "review";
  const title = [
    sourceLabel,
    typeof report.overall_score === "number" ? `分数：${report.overall_score}` : null,
    `变化率：${Math.round(report.changed_ratio * 100)}%`,
    `尝试：${report.attempts}`,
    meaningLabel,
    ...report.issues.slice(0, 2),
  ].filter((item): item is string => Boolean(item)).join(" · ");

  return { label, tone, title };
}

function QualityBadge({ report }: { report?: Segment["quality_report"] }) {
  if (!report) return null;
  const presentation = getQualityBadgePresentation(report);

  return (
    <Badge tone={presentation.tone} title={presentation.title}>
      {presentation.label}
    </Badge>
  );
}

function SegmentCard({
  seg,
  retrying,
  selectable,
  actionsDisabled,
  selected,
  onToggleSelected,
  onPersist,
  onRetry,
}: {
  seg: Segment;
  retrying: boolean;
  selectable: boolean;
  actionsDisabled: boolean;
  selected: boolean;
  onToggleSelected: (segId: number) => void;
  onPersist: (seg: Segment, rewritten: string, accepted: boolean) => void;
  onRetry: (seg: Segment) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(seg.rewritten ?? seg.text);

  useEffect(() => {
    setDraft(seg.rewritten ?? seg.text);
  }, [seg.rewritten, seg.text]);

  const typeLabel = SEGMENT_TYPE_LABEL[seg.type] ?? seg.type;
  // 锁定段（保护或 skipped）：统一由共享规则判断，不再手写 status 检查。
  const locked = isLockedProtectedSegment(seg);
  const canRetry =
    !locked &&
    (seg.status === "failed" ||
      seg.quality_report?.action === "retry" ||
      seg.quality_report?.action === "review");

  const statusBadge = () => {
    if (seg.status === "skipped") return <Badge tone="neutral">保护区 · 未改写</Badge>;
    if (seg.status === "failed") return <Badge tone="danger">改写失败</Badge>;
    if (seg.accepted === true) return <Badge tone="success">已接受</Badge>;
    if (seg.accepted === false) return <Badge tone="warning">已拒绝（保留原文）</Badge>;
    return null;
  };

  return (
    <article
      className={cx(
        "rounded-xl border bg-white p-4 shadow-sm transition",
        seg.status === "failed" ? "border-rose-200" : "border-slate-200",
        selected && "ring-2 ring-brand-100",
      )}
    >
      <div className="mb-3 flex flex-wrap items-center gap-2">
        {selectable && (
          <input
            type="checkbox"
            checked={selected}
            onChange={() => onToggleSelected(seg.seg_id)}
            disabled={actionsDisabled}
            className="mr-1"
            title="选择此段以参与批量操作"
            aria-label={`选择第 ${seg.seg_id} 段`}
          />
        )}
        <Badge tone="neutral">#{seg.seg_id}</Badge>
        <Badge tone="neutral">{typeLabel}</Badge>
        {statusBadge()}
        <QualityBadge report={seg.quality_report} />
      </div>

      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        <div className="min-w-0">
          <div className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-slate-400">原文</div>
          <p className="whitespace-pre-wrap break-words text-sm leading-relaxed text-slate-600">{seg.text}</p>
        </div>
        <div className="min-w-0">
          <div className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-slate-400">
            改写（diff 高亮）
          </div>
          {locked ? (
            <p className="text-sm italic text-slate-400">该段为保护区，与原文一致。</p>
          ) : seg.status === "failed" ? (
            <div className="flex flex-wrap items-center gap-3">
              <p className="text-sm text-rose-600">{seg.error ?? "改写失败"}</p>
              <Button tone="danger" size="sm" onClick={() => onRetry(seg)} disabled={actionsDisabled || retrying}>
                {retrying ? "重试中…" : "重试"}
              </Button>
            </div>
          ) : editing ? (
            <Textarea value={draft} onChange={(e) => setDraft(e.target.value)} rows={4} disabled={actionsDisabled} />
          ) : (
            <DiffView original={seg.text} rewritten={seg.rewritten ?? seg.text} />
          )}
        </div>
      </div>

      {!locked && seg.status !== "failed" && (
        <div className="mt-3 flex flex-wrap gap-2">
          {editing ? (
            <>
              <Button
                tone="brand"
                variant="solid"
                size="sm"
                disabled={actionsDisabled}
                onClick={() => {
                  onPersist(seg, draft, true);
                  setEditing(false);
                }}
              >
                保存编辑
              </Button>
              <Button
                size="sm"
                disabled={actionsDisabled}
                onClick={() => {
                  setDraft(seg.rewritten ?? seg.text);
                  setEditing(false);
                }}
              >
                取消
              </Button>
            </>
          ) : (
            <>
              <Button tone="success" size="sm" disabled={actionsDisabled} onClick={() => onPersist(seg, seg.rewritten ?? seg.text, true)}>
                接受
              </Button>
              <Button tone="warning" size="sm" disabled={actionsDisabled} onClick={() => onPersist(seg, seg.text, false)}>
                拒绝（保留原文）
              </Button>
              <Button
                size="sm"
                disabled={actionsDisabled}
                onClick={() => {
                  setDraft(seg.rewritten ?? seg.text);
                  setEditing(true);
                }}
              >
                手动编辑
              </Button>
              {canRetry && (
                <Button tone="review" size="sm" onClick={() => onRetry(seg)} disabled={actionsDisabled || retrying}>
                  {retrying ? "重试中…" : "重试改写"}
                </Button>
              )}
            </>
          )}
        </div>
      )}
    </article>
  );
}
