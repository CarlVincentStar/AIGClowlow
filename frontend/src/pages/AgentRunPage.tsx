import { useEffect, useRef, useState } from "react";
import { api as defaultApi } from "../api";
import { subscribeToAgentRun } from "../api/agent";
import type { ApiClient } from "../api/client";
import { AgentBudgetPanel } from "../components/agent/AgentBudgetPanel";
import { AgentCheckpointPanel } from "../components/agent/AgentCheckpointPanel";
import { AgentStatusHeader } from "../components/agent/AgentStatusHeader";
import { AgentTimeline } from "../components/agent/AgentTimeline";
import type { AgentEvent, AgentRunResponse, AgentRunStatus } from "../types";

const COMPLETED = new Set<AgentRunStatus>(["completed", "completed_with_errors"]);
const ABORTED = new Set<AgentRunStatus>(["cancelled", "failed"]);

export interface AgentRunPageProps {
  runId: string;
  initialRun?: AgentRunResponse;
  initialEvents?: AgentEvent[];
  api?: Pick<
    ApiClient,
    | "getAgentRun"
    | "getAgentEvents"
    | "pauseAgentRun"
    | "resumeAgentRun"
    | "cancelAgentRun"
    | "resolveAgentCheckpoint"
  >;
  subscribe?: typeof subscribeToAgentRun;
  onDone: () => void;
  onCancel?: () => void;
}

export function AgentRunPage({
  runId,
  initialRun,
  initialEvents = [],
  api = defaultApi,
  subscribe = subscribeToAgentRun,
  onDone,
  onCancel,
}: AgentRunPageProps) {
  const [run, setRun] = useState<AgentRunResponse | null>(initialRun ?? null);
  const [events, setEvents] = useState<AgentEvent[]>(initialEvents);
  const [error, setError] = useState<string | null>(null);
  const handedOff = useRef(false);
  const runRef = useRef(run);
  const lastSequence = useRef(initialEvents.reduce((max, event) => Math.max(max, event.sequence), 0));
  runRef.current = run;

  useEffect(() => {
    if (initialRun) setRun(initialRun);
  }, [initialRun]);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        if (!initialRun) {
          const snapshot = await api.getAgentRun(runId);
          if (!cancelled) setRun(snapshot);
        }
        if (initialEvents.length > 0) return;
        const page = await api.getAgentEvents(runId, 0);
        if (!cancelled) {
          setEvents(page.events);
          lastSequence.current = page.events.reduce((max, event) => Math.max(max, event.sequence), 0);
        }
      } catch (cause) {
        if (!cancelled) setError(cause instanceof Error ? cause.message : "加载任务失败");
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [api, initialEvents.length, initialRun, runId]);

  useEffect(() => {
    return subscribe({
      runId,
      after: lastSequence.current,
      getEvents: api.getAgentEvents.bind(api),
      getStatus: () => runRef.current?.status,
      onEvent: (event) => {
        setEvents((current) => {
          if (event.sequence <= lastSequence.current) return current;
          lastSequence.current = event.sequence;
          return [...current, event];
        });
        void api.getAgentRun(runId).then(setRun);
      },
    });
  }, [api, runId, subscribe]);

  useEffect(() => {
    if (!run || handedOff.current) return;
    if (COMPLETED.has(run.status)) {
      handedOff.current = true;
      onDone();
      return;
    }
    if (ABORTED.has(run.status)) {
      handedOff.current = true;
      onCancel?.();
    }
  }, [onCancel, onDone, run]);

  async function pause() {
    try {
      setError(null);
      setRun(await api.pauseAgentRun(runId));
      document.getElementById("agent-status-heading")?.focus();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "暂停失败");
    }
  }

  async function resume() {
    try {
      setError(null);
      setRun(await api.resumeAgentRun(runId));
      document.getElementById("agent-status-heading")?.focus();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "继续失败");
    }
  }

  async function cancel() {
    if (!window.confirm("确定取消这次智能体运行？")) return;
    try {
      setError(null);
      setRun(await api.cancelAgentRun(runId));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "取消失败");
    }
  }

  async function resolve(resolution: string) {
    if (!run?.open_checkpoint) return;
    try {
      setError(null);
      setRun(await api.resolveAgentCheckpoint(runId, run.open_checkpoint.checkpoint_id, resolution));
      document.getElementById("agent-status-heading")?.focus();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "确认失败");
    }
  }

  if (error && !run) {
    return (
      <p role="alert" className="rounded-lg bg-rose-50 px-4 py-3 text-sm text-rose-700">
        {error}
      </p>
    );
  }

  if (!run) {
    return <p className="text-sm text-slate-500">正在加载任务驾驶舱…</p>;
  }

  return (
    <main aria-labelledby="agent-run-title" className="flex flex-col gap-4 lg:grid lg:grid-cols-[18rem_1fr]">
      <h1 id="agent-run-title" className="text-lg font-semibold text-slate-900 lg:col-span-2">
        改写任务执行
      </h1>
      {error && (
        <p role="alert" className="rounded-lg bg-rose-50 px-4 py-3 text-sm text-rose-700 lg:col-span-2">
          {error}
        </p>
      )}
      <div className="order-1">
        <AgentStatusHeader
          run={run}
          onPause={() => void pause()}
          onResume={() => void resume()}
          onCancel={() => void cancel()}
        />
      </div>
      {run.open_checkpoint && (
        <div className="order-2">
          <AgentCheckpointPanel checkpoint={run.open_checkpoint} onResolve={(value) => void resolve(value)} />
        </div>
      )}
      <div className="order-3">
        <AgentBudgetPanel budget={run.budget} usage={run.usage} />
      </div>
      <div className="order-4">
        <AgentTimeline events={events} />
      </div>
    </main>
  );
}
