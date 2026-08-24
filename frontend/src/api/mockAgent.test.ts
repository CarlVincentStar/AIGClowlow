// @vitest-environment node

import { describe, expect, it } from "vitest";
import { MockApiClient } from "./mock";

function textFile(text: string): File {
  return { name: "agent.txt", type: "text/plain", text: async () => text } as File;
}

describe("MockApiClient agent runtime", () => {
  it("creates a demo agent run that can hand off rewritten segments", async () => {
    const client = new MockApiClient({ agentRuntimeEnabled: true });
    const upload = await client.upload(textFile("标题\n\n该方法具有重要作用。"));
    const settings = await client.getSettings();
    expect(settings.agent_runtime_enabled).toBe(true);

    const run = await client.createAgentRun({
      doc_id: upload.doc_id,
      goal: "在保持事实的前提下优化表达",
      language: "zh",
      strength: "standard",
      protected_seg_ids: [],
    });
    expect(run.status).toBe("awaiting_human");
    expect((await client.getActiveTask(upload.doc_id)).active_task_id).toBe(run.run_id);

    const resolved = await client.resolveAgentCheckpoint(
      run.run_id,
      run.open_checkpoint!.checkpoint_id,
      "enter_manual_review",
    );
    expect(resolved.status).toBe("completed");
    const result = await client.getResult(upload.doc_id);
    const body = result.segments.find((segment) => !segment.protected);
    expect(body?.rewritten).toBeTruthy();
    expect(body?.rewritten).not.toBe(body?.text);
    expect(JSON.stringify(run)).not.toMatch(/style_sample":"[^"]+/);
  });

  it("keeps createAgentRun closed when the runtime flag is off", async () => {
    const client = new MockApiClient();
    const upload = await client.upload(textFile("标题\n\n该方法具有重要作用。"));
    await expect(
      client.createAgentRun({
        doc_id: upload.doc_id,
        goal: "在保持事实的前提下优化表达",
        language: "zh",
        strength: "standard",
        protected_seg_ids: [],
      }),
    ).rejects.toThrow(/disabled/i);
  });
});
