// 处理页（C-03）：轮询 /api/tasks/{task_id}，显示进度条（已处理 X/Y 段），完成后进入对比视图。

import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { TaskPollingCancelled, pollTaskUntilTerminal } from "../api/taskPolling";
import { ProgressBar } from "../components/ProgressBar";
import { Badge, Button, Panel } from "../components/ui";
import type { TaskStatus, TaskStatusResponse, UploadResponse } from "../types";

interface Props {
  upload: UploadResponse;
  taskId: string;
  onDone: () => void;
  onCancel: () => void;
}

const STATUS_META: Record<TaskStatus, { label: string; tone: "neutral" | "brand" | "success" | "warning" | "danger" }> = {
  queued: { label: "排队中", tone: "neutral" },
  processing: { label: "处理中", tone: "brand" },
  completed: { label: "已完成", tone: "success" },
  completed_with_errors: { label: "部分完成", tone: "warning" },
  failed: { label: "任务失败", tone: "danger" },
};

export function ProcessingPage({ upload, taskId, onDone, onCancel }: Props) {
  const [task, setTask] = useState<TaskStatusResponse>({
    status: "queued",
    processed: 0,
    total: upload.segment_count,
  });
  const [error, setError] = useState<string | null>(null);
  const doneRef = useRef(false);

  useEffect(() => {
    let cancelled = false;

    pollTaskUntilTerminal(api, taskId, {
      intervalMs: 700,
      retryIntervalMs: 1200,
      timeoutMs: 120_000,
      isCancelled: () => cancelled,
      onUpdate: setTask,
      failedMessage: "任务处理失败",
    })
      .then(() => {
        if (cancelled || doneRef.current) return;
        doneRef.current = true;
        setTimeout(onDone, 400);
      })
      .catch((e) => {
        if (cancelled || e instanceof TaskPollingCancelled) return;
        setError(e instanceof Error ? e.message : "轮询任务失败");
      });

    return () => {
      cancelled = true;
    };
  }, [taskId, onDone]);

  const statusMeta = STATUS_META[task.status] ?? STATUS_META.processing;

  return (
    <div className="mx-auto max-w-2xl space-y-5 py-4">
      <Panel className="space-y-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <p className="text-xs font-semibold uppercase tracking-wide text-brand-600">改写处理中</p>
            <h2 className="truncate text-lg font-semibold text-slate-900">{upload.filename}</h2>
            <p className="mt-1 text-xs text-slate-400">任务 #{taskId.slice(-8)}</p>
          </div>
          <Badge tone={statusMeta.tone}>{statusMeta.label}</Badge>
        </div>

        <ProgressBar processed={task.processed} total={task.total} />

        <p className="text-sm leading-6 text-slate-500">
          长文档采用异步并发处理，单段失败不影响整体；完成后将自动进入逐段对比视图。
        </p>
      </Panel>

      {error && (
        <Panel className="space-y-3 border-rose-200">
          <p className="text-sm text-rose-700">{error}</p>
          <Button onClick={onCancel}>返回重新上传</Button>
        </Panel>
      )}
    </div>
  );
}
