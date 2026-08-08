// 最近任务与用量（v1.7）：内存级、仅元数据。展示最近 5 个文档与本轮 provider 用量。
// 无原文预览、无密钥。后端接口失败时父组件不渲染本面板（静默隐藏）。

import type { HistoryItem, UsageSnapshot } from "../types";
import { Badge, Panel } from "./ui";

const TASK_STATUS_LABEL: Record<string, string> = {
  queued: "排队中",
  processing: "处理中",
  completed: "已完成",
  completed_with_errors: "部分失败",
  failed: "失败",
};

function formatTime(iso: string): string {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleString(undefined, {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function expiryLabel(iso: string | null | undefined): string {
  if (!iso) return "到期时间暂不可用";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "到期时间暂不可用";
  const absolute = date.toLocaleString(undefined, {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
  return date.getTime() <= Date.now()
    ? `保留期已到 · ${absolute}`
    : `预计到期 · ${absolute}`;
}

export function HistoryPanel({
  items,
  usage,
}: {
  items: HistoryItem[];
  usage: UsageSnapshot | null;
}) {
  if (items.length === 0 && !usage) return null;

  return (
    <Panel className="space-y-3">
      <div className="flex items-baseline justify-between gap-2">
        <h3 className="text-sm font-semibold text-slate-800">最近任务</h3>
        <span className="text-xs text-slate-400">内存级 · 仅本机本轮</span>
      </div>

      {items.length > 0 ? (
        <ul className="space-y-1.5">
          {items.slice(0, 5).map((item) => (
            <li
              key={item.doc_id}
              className="flex items-center justify-between gap-2 rounded-lg border border-slate-200 bg-slate-50/60 px-2.5 py-2"
            >
              <div className="min-w-0">
                <div className="truncate text-sm text-slate-700" title={item.filename}>
                  {item.filename}
                </div>
                <div className="mt-0.5 text-xs text-slate-400">
                  {item.segment_count} 段 · {formatTime(item.updated_at)}
                </div>
                <div className="mt-0.5 text-xs text-slate-400">
                  {expiryLabel(item.expires_at)}
                </div>
              </div>
              {item.task_status && (
                <Badge tone={item.task_status === "failed" ? "danger" : "neutral"}>
                  {TASK_STATUS_LABEL[item.task_status] ?? item.task_status}
                </Badge>
              )}
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-xs text-slate-400">暂无最近任务。</p>
      )}

      {usage && (
        <p className="border-t border-slate-100 pt-2 text-xs leading-5 text-slate-500">
          provider 调用 {usage.provider_calls} · 候选调用 {usage.candidate_calls} · 估算字数{" "}
          {usage.estimated_input_words}
        </p>
      )}
    </Panel>
  );
}
