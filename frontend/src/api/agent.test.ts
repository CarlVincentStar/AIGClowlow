// @vitest-environment jsdom

import { describe, expect, it, vi } from "vitest";
import { initialAgentView, reduceAgentEvent, subscribeToAgentRun } from "./agent";
import type { AgentEvent } from "../types";

function event(sequence: number, eventType: string): AgentEvent {
  return {
    schema_version: "1",
    run_id: "run-1",
    sequence,
    step_id: `step-${sequence}`,
    event_type: eventType,
    created_at: "2026-08-24T00:00:00Z",
    summary: eventType,
    payload: {},
    evidence_refs: [],
    redaction_status: "clean",
  };
}

describe("agent event transport", () => {
  it("deduplicates SSE events and resumes polling from the last cursor", async () => {
    const events = [event(1, "run.created"), event(2, "plan.proposed")];
    const state = events.reduce(reduceAgentEvent, initialAgentView("run-1"));
    expect(state.lastSequence).toBe(2);
    expect(reduceAgentEvent(state, events[1])).toBe(state);

    const getEvents = vi.fn().mockResolvedValue({
      events: [event(3, "tool.completed")],
      next_cursor: 3,
    });
    const unsubscribe = subscribeToAgentRun({
      runId: "run-1",
      after: 2,
      getEvents,
      onEvent: vi.fn(),
      eventSourceFactory: () => {
        throw new Error("SSE unavailable");
      },
      pollIntervalMs: 1,
    });
    await vi.waitFor(() => expect(getEvents).toHaveBeenCalledWith("run-1", 2));
    unsubscribe();
  });

  it("keeps cursor polling even when EventSource connects", async () => {
    const getEvents = vi.fn().mockResolvedValue({ events: [], next_cursor: 2 });
    const source = {
      onmessage: null,
      onerror: null,
      addEventListener() {},
      close() {},
    };
    const unsubscribe = subscribeToAgentRun({
      runId: "run-1",
      after: 2,
      getEvents,
      onEvent: vi.fn(),
      eventSourceFactory: () => source as unknown as EventSource,
      pollIntervalMs: 1,
    });
    await vi.waitFor(() => expect(getEvents).toHaveBeenCalledWith("run-1", 2));
    unsubscribe();
  });
});
