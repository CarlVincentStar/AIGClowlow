import type { AgentRunResponse, AgentRunStatus } from "../../types";
import { Button, Panel } from "../ui";

const STATUS_LABEL: Record<AgentRunStatus, string> = {
  queued: "排队中",
  planning: "规划中",
  executing: "执行中",
  awaiting_human: "等待确认",
  paused: "已暂停",
  completed: "已完成",
  completed_with_errors: "完成（含错误）",
  cancelled: "已取消",
  failed: "失败",
};

const TERMINAL = new Set<AgentRunStatus>([
  "completed",
  "completed_with_errors",
  "cancelled",
  "failed",
]);

export function AgentStatusHeader({
  run,
  onPause,
  onResume,
  onCancel,
}: {
  run: AgentRunResponse;
  onPause: () => void;
  onResume: () => void;
  onCancel: () => void;
}) {
  const canPause = run.status === "planning" || run.status === "executing";
  const canResume = run.status === "paused";
  const canCancel = !TERMINAL.has(run.status);

  return (
    <Panel className="space-y-3">
      <h2 id="agent-status-heading" tabIndex={-1} className="text-sm font-semibold text-slate-800">
        {STATUS_LABEL[run.status]}
      </h2>
      <p className="text-xs leading-5 text-slate-500">{run.goal}</p>
      <div className="flex flex-wrap gap-2">
        {canPause && (
          <Button size="sm" onClick={onPause}>
            暂停
          </Button>
        )}
        {canResume && (
          <Button size="sm" tone="brand" variant="solid" onClick={onResume}>
            继续
          </Button>
        )}
        {canCancel && (
          <Button size="sm" tone="danger" onClick={onCancel}>
            取消
          </Button>
        )}
      </div>
    </Panel>
  );
}
