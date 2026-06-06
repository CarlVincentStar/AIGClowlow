// 处理页（C-03）：轮询 /api/tasks/{task_id}，显示进度条（已处理 X/Y 段），完成后进入对比视图。

import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { ProgressBar } from "../components/ProgressBar";
import type { TaskStatusResponse, UploadResponse } from "../types";

interface Props {
  upload: UploadResponse;
  taskId: string;
  onDone: () => void;
  onCancel: () => void;
}

export function ProcessingPage({ upload, taskId, onDone, onCancel }: Props) {
  const [task, setTask] = useState<TaskStatusResponse>({
    status: "queued",
    processed: 0,
    total: upload.segment_count,
  });
  const [error, setError] = useState<string | null>(null);
  const doneRef = useRef(false);

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout>;
    let cancelled = false;

    async function poll() {
      try {
        const t = await api.getTask(taskId);
        if (cancelled) return;
        setTask(t);
        if (t.status === "completed" || t.status === "completed_with_errors") {
          // 部分段失败（completed_with_errors）同样是终态：进入对比视图，失败段可单独重试。
          if (!doneRef.current) {
            doneRef.current = true;
            setTimeout(onDone, 400); // 让用户看到 100%
          }
          return;
        }
        if (t.status === "failed") {
          setError("任务处理失败，请返回重试。");
          return;
        }
        timer = setTimeout(poll, 700);
      } catch (e) {
        if (cancelled) return;
        setError(e instanceof Error ? e.message : "轮询任务失败");
      }
    }

    poll();
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [taskId, onDone]);

  return (
    <div className="space-y-6">
      <h2 className="text-base font-semibold text-slate-800">正在改写「{upload.filename}」</h2>

      <div className="rounded-2xl border border-slate-200 bg-white p-6">
        <ProgressBar processed={task.processed} total={task.total} />
        <p className="mt-4 text-sm text-slate-500">
          长文档采用异步并发处理，单段失败不影响整体；完成后将进入逐段对比视图。
        </p>
      </div>

      {error && (
        <div className="space-y-3">
          <p className="rounded-lg bg-red-50 px-4 py-3 text-sm text-red-700">{error}</p>
          <button
            onClick={onCancel}
            className="rounded-lg border border-slate-300 px-4 py-2 text-sm text-slate-600 hover:bg-slate-50"
          >
            返回重新上传
          </button>
        </div>
      )}
    </div>
  );
}
