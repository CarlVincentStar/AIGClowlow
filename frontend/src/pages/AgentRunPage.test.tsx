// @vitest-environment jsdom

import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AgentRunPage } from "./AgentRunPage";
import type { AgentEvent, AgentRunResponse, AgentRunStatus } from "../types";

function makeRun(status: AgentRunStatus, extras: Partial<AgentRunResponse> = {}): AgentRunResponse {
  return {
    run_id: "run-1",
    doc_id: "doc-1",
    goal: "在保持事实的前提下优化表达",
    status,
    constraints: {},
    budget: {
      max_steps: 40,
      max_planner_calls: 20,
      max_replans: 5,
      max_no_progress: 3,
      max_wall_seconds: 900,
      max_provider_calls: 8,
    },
    usage: {
      steps: 4,
      planner_calls: 1,
      replans: 0,
      provider_calls: 0,
      consecutive_no_progress: 0,
      elapsed_seconds: 12,
    },
    planner: "deterministic",
    last_sequence: 3,
    open_checkpoint:
      status === "awaiting_human"
        ? {
            checkpoint_id: "cp-1",
            kind: "final_review",
            reason: "请确认是否进入人工复核。",
            allowed_resolutions: ["keep_original", "enter_manual_review"],
          }
        : null,
    ...extras,
  };
}

function event(summary: string): AgentEvent {
  return {
    schema_version: "1",
    run_id: "run-1",
    sequence: 3,
    step_id: "step-3",
    event_type: "tool.completed",
    created_at: "2026-08-24T00:00:00Z",
    summary,
    payload: { tool_name: "quality.evaluate", status: "succeeded" },
    evidence_refs: ["ev-1"],
    redaction_status: "clean",
  };
}

function fixtureProps(
  partial: { status: AgentRunStatus },
  resolve?: (resolution: string) => Promise<void>,
  onDone = vi.fn(),
) {
  const run = makeRun(partial.status);
  return {
    runId: run.run_id,
    initialRun: run,
    initialEvents: [event("正在运行质量检查")],
    onDone,
    api: {
      getAgentRun: vi.fn().mockResolvedValue(run),
      getAgentEvents: vi.fn().mockResolvedValue({ events: [], next_cursor: 0 }),
      pauseAgentRun: vi.fn(),
      resumeAgentRun: vi.fn(),
      cancelAgentRun: vi.fn(),
      resolveAgentCheckpoint: async (_runId: string, _checkpointId: string, resolution: string) => {
        await resolve?.(resolution);
        return run;
      },
    },
    subscribe: () => () => undefined,
  };
}

describe("AgentRunPage", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("shows public execution evidence without hidden reasoning", () => {
    render(<AgentRunPage {...fixtureProps({ status: "executing" })} />);
    expect(screen.getByRole("heading", { name: "改写任务执行" })).toBeVisible();
    expect(screen.getByText("正在运行质量检查")).toBeVisible();
    expect(screen.getByText(/步骤 4\/40/)).toBeVisible();
    expect(screen.queryByText(/chain.of.thought|思维链/i)).not.toBeInTheDocument();
  });

  it("focuses a new checkpoint and submits only an allowed resolution", async () => {
    const resolve = vi.fn().mockResolvedValue(undefined);
    render(<AgentRunPage {...fixtureProps({ status: "awaiting_human" }, resolve)} />);
    const panel = await screen.findByRole("region", { name: "需要你的确认" });
    expect(panel).toHaveFocus();
    fireEvent.click(screen.getByRole("button", { name: "保留原文" }));
    expect(resolve).toHaveBeenCalledWith("keep_original");
  });

  it("hands completed runs to manual comparison", () => {
    const onDone = vi.fn();
    const { rerender } = render(
      <AgentRunPage {...fixtureProps({ status: "planning" }, undefined, onDone)} />,
    );
    rerender(<AgentRunPage {...fixtureProps({ status: "completed_with_errors" }, undefined, onDone)} />);
    expect(onDone).toHaveBeenCalledTimes(1);
  });

  it("does not hand cancelled or failed runs to comparison", async () => {
    const onDone = vi.fn();
    const onCancel = vi.fn();
    const cancelAgentRun = vi.fn().mockResolvedValue(makeRun("cancelled"));
    vi.spyOn(window, "confirm").mockReturnValue(true);

    const { rerender } = render(
      <AgentRunPage
        {...fixtureProps({ status: "executing" }, undefined, onDone)}
        onCancel={onCancel}
        api={{
          ...fixtureProps({ status: "executing" }).api,
          cancelAgentRun,
        }}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "取消" }));
    await screen.findByRole("heading", { name: "已取消" });
    expect(onCancel).toHaveBeenCalledTimes(1);
    expect(onDone).not.toHaveBeenCalled();

    rerender(
      <AgentRunPage {...fixtureProps({ status: "failed" }, undefined, onDone)} onCancel={onCancel} />,
    );
    expect(onDone).not.toHaveBeenCalled();
  });

  it("pauses and resumes from the status header", async () => {
    const pauseAgentRun = vi.fn().mockResolvedValue(makeRun("paused"));
    const resumeAgentRun = vi.fn().mockResolvedValue(makeRun("planning"));
    const { rerender } = render(
      <AgentRunPage
        {...fixtureProps({ status: "executing" })}
        api={{
          ...fixtureProps({ status: "executing" }).api,
          pauseAgentRun,
          resumeAgentRun,
        }}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "暂停" }));
    expect(await screen.findByRole("heading", { name: "已暂停" })).toBeVisible();
    expect(pauseAgentRun).toHaveBeenCalledWith("run-1");

    rerender(
      <AgentRunPage
        {...fixtureProps({ status: "paused" })}
        api={{
          ...fixtureProps({ status: "paused" }).api,
          pauseAgentRun,
          resumeAgentRun,
        }}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "继续" }));
    expect(await screen.findByRole("heading", { name: "规划中" })).toBeVisible();
    expect(resumeAgentRun).toHaveBeenCalledWith("run-1");
  });

  it("shows a visible error when the initial snapshot fails", async () => {
    render(
      <AgentRunPage
        runId="run-1"
        onDone={vi.fn()}
        api={{
          ...fixtureProps({ status: "queued" }).api,
          getAgentRun: vi.fn().mockRejectedValue(new Error("run missing")),
        }}
      />,
    );
    expect(await screen.findByRole("alert")).toHaveTextContent("run missing");
  });
});
