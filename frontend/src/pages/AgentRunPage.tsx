import { useEffect, useRef, useState } from "react";
import { api as defaultApi } from "../api";
import { subscribeToAgentRun } from "../api/agent";
import type { ApiClient } from "../api/client";
import { AgentBudgetPanel } from "../components/agent/AgentBudgetPanel";
import { AgentCheckpointPanel } from "../components/agent/AgentCheckpointPanel";
import { AgentStatusHeader } from "../components/agent/AgentStatusHeader";
import { AgentTimeline } from "../components/agent/AgentTimeline";
import type { AgentEvent, AgentRunResponse, AgentRunStatus } from "../types";

const TERMINAL = new Set<AgentRunStatus>([
  "completed",
  "completed_with_errors",
  "cancelled",
  "failed",
]);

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
    if (!run || handedOff.current || !TERMINAL.has(run.status)) return;
    handedOff.current = true;
    onDone();
  }, [onDone, run]);

  async function pause() {
    setRun(await api.pauseAgentRun(runId));
    document.getElementById("agent-status-heading")?.focus();
  }

  async function resume() {
    setRun(await api.resumeAgentRun(runId));
    document.getElementById("agent-status-heading")?.focus();
  }

  async function cancel() {
    if (!window.confirm("确定取消这次智能体运行？")) return;
    setRun(await api.cancelAgentRun(runId));
    onCancel?.();
  }

  async function resolve(resolution: string) {
    if (!run?.open_checkpoint) return;
    setRun(await api.resolveAgentCheckpoint(runId, run.open_checkpoint.checkpoint_id, resolution));
  }

  if (!run) {
    return <p className="text-sm text-slate-500">正在加载任务驾驶舱…</p>;
  }

  return (
    <main aria-labelledby="agent-run-title" className="space-y-4 lg:grid lg:grid-cols-[18rem_1fr] lg:gap-5 lg:space-y-0">
      <h1 id="agent-run-title" className="text-lg font-semibold text-slate-900 lg:col-span-2">
        智能体任务驾驶舱
      </h1>
      <aside className="space-y-4 lg:sticky lg:top-24 lg:self-start">
        <AgentStatusHeader run={run} onPause={() => void pause()} onResume={() => void resume()} onCancel={() => void cancel()} />
        <AgentBudgetPanel budget={run.budget} usage={run.usage} />
      </aside>
      <section className="space-y-4">
        {run.open_checkpoint && (
          <AgentCheckpointPanel checkpoint={run.open_checkpoint} onResolve={(value) => void resolve(value)} />
        )}
        <AgentTimeline events={events} />
      </section>
    </main>
  );
}
