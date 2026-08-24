import type { AgentEvent, AgentEventPage, AgentRunStatus, AgentRunView } from "../types";

const TERMINAL_STATUSES = new Set<AgentRunStatus>([
  "completed",
  "completed_with_errors",
  "cancelled",
  "failed",
]);

export function initialAgentView(runId: string): AgentRunView {
  return { runId, status: "queued", lastSequence: 0, events: [] };
}

export function reduceAgentEvent(state: AgentRunView, event: AgentEvent): AgentRunView {
  if (event.run_id !== state.runId || event.sequence <= state.lastSequence) return state;
  return {
    ...state,
    lastSequence: event.sequence,
    events: [...state.events, event],
  };
}

export interface SubscribeToAgentRunOptions {
  runId: string;
  after: number;
  getEvents: (runId: string, after: number) => Promise<AgentEventPage>;
  onEvent: (event: AgentEvent) => void;
  eventSourceFactory?: (url: string) => EventSource;
  pollIntervalMs?: number;
  getStatus?: () => AgentRunStatus | undefined;
}

export function subscribeToAgentRun(options: SubscribeToAgentRunOptions): () => void {
  let stopped = false;
  let last = options.after;
  let delayMs = Math.max(1, options.pollIntervalMs ?? 1000);
  let timer: ReturnType<typeof setTimeout> | null = null;
  let source: EventSource | null = null;

  const ingest = (event: AgentEvent) => {
    if (stopped || event.sequence <= last) return;
    last = event.sequence;
    options.onEvent(event);
  };

  const shouldStop = () => {
    const status = options.getStatus?.();
    return stopped || (status !== undefined && TERMINAL_STATUSES.has(status));
  };

  const poll = async () => {
    if (shouldStop()) return;
    try {
      const page = await options.getEvents(options.runId, last);
      for (const event of page.events) ingest(event);
      delayMs = Math.max(1, options.pollIntervalMs ?? 1000);
    } catch {
      delayMs = Math.min(delayMs * 2, 5000);
    }
    if (shouldStop()) return;
    timer = setTimeout(() => {
      void poll();
    }, delayMs);
  };

  const startPoll = () => {
    if (source) {
      source.close();
      source = null;
    }
    void poll();
  };

  try {
    const factory = options.eventSourceFactory ?? ((url: string) => new EventSource(url));
    source = factory(`/api/agent/runs/${options.runId}/stream?after=${last}`);
    const onMessage = (message: Event) => {
      const data = (message as MessageEvent).data;
      if (typeof data !== "string") return;
      try {
        ingest(JSON.parse(data) as AgentEvent);
      } catch {
        // Ignore malformed frames; the cursor poll will catch up.
      }
    };
    source.onmessage = onMessage;
    source.addEventListener("message", onMessage);
    [
      "run.created",
      "plan.proposed",
      "policy.approved",
      "policy.rejected",
      "tool.started",
      "tool.completed",
      "tool.failed",
      "checkpoint.requested",
      "checkpoint.resolved",
      "run.pause_requested",
      "run.paused",
      "run.resumed",
      "run.cancel_requested",
      "run.cancelled",
      "run.completed",
      "run.completed_with_errors",
      "run.failed",
    ].forEach((type) => source?.addEventListener(type, onMessage));
    source.onerror = () => startPoll();
  } catch {
    startPoll();
  }

  return () => {
    stopped = true;
    if (timer) clearTimeout(timer);
    source?.close();
  };
}
