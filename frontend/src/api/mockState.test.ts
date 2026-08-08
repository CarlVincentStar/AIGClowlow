// @vitest-environment node

import { afterEach, describe, expect, it, vi } from "vitest";

import { MockApiClient } from "./mock";

function textFile(text: string): File {
  return { name: "state.txt", type: "text/plain", text: async () => text } as File;
}

async function finishDelay<T>(promise: Promise<T>, milliseconds: number): Promise<T> {
  await vi.advanceTimersByTimeAsync(milliseconds);
  return promise;
}

afterEach(() => {
  vi.useRealTimers();
});

describe("MockApiClient state lifecycle", () => {
  it("clears stale quality evidence when a manual edit changes the generated text", async () => {
    vi.useFakeTimers();
    const clock = Date.parse("2026-08-08T12:00:00.000Z");
    const client = new MockApiClient({ now: () => clock });
    const upload = await finishDelay(
      client.upload(textFile("标题\n\n该方法具有重要作用。")),
      300,
    );
    const rewrite = await client.rewrite({
      doc_id: upload.doc_id,
      language: "zh",
      strength: "standard",
      protected_seg_ids: [],
    });
    await vi.advanceTimersByTimeAsync(600);
    expect((await client.getTask(rewrite.task_id)).status).toBe("completed");

    const before = await client.getResult(upload.doc_id);
    const segment = before.segments.find((item) => item.quality_report);
    expect(segment?.quality_report?.evidence_level).toBe("demo");
    const generated = segment?.rewritten ?? "";
    const edited = `${generated}人工补充。`;

    const updated = await client.updateSegment(upload.doc_id, segment!.seg_id, {
      rewritten: edited,
      accepted: true,
    });
    expect(updated.segment.quality_report).toBeNull();

    const summaryPromise = client.getSummary(upload.doc_id);
    const summary = await finishDelay(summaryPromise, 120);
    const evaluationPromise = client.getEvaluation(upload.doc_id);
    const evaluation = await finishDelay(evaluationPromise, 120);
    const exported = await (await client.exportPackage(upload.doc_id)).text();
    expect(summary.evidence_counts).toEqual({});
    expect(evaluation.evidence_counts).toEqual({});
    expect(exported).toContain(edited);
    expect(exported).not.toContain(generated + "\n\n");

    // Merely changing accepted for the exact current text must not discard a
    // still-valid report on a freshly generated segment.
    const retry = await client.retrySegment(upload.doc_id, segment!.seg_id, {
      language: "zh",
      strength: "standard",
    });
    await vi.advanceTimersByTimeAsync(300);
    expect((await client.getTask(retry.task_id)).status).toBe("completed");
    const regenerated = (await client.getResult(upload.doc_id)).segments.find(
      (item) => item.seg_id === segment!.seg_id,
    )!;
    const acceptedOnly = await client.updateSegment(upload.doc_id, regenerated.seg_id, {
      rewritten: regenerated.rewritten!,
      accepted: true,
    });
    expect(acceptedOnly.segment.quality_report?.evidence_level).toBe("demo");
  });

  it("expires document, task, and history at the boundary but skips an active task", async () => {
    vi.useFakeTimers();
    let clock = Date.parse("2026-08-08T13:00:00.000Z");
    const client = new MockApiClient({ now: () => clock });
    const upload = await finishDelay(
      client.upload(textFile("标题\n\n到期测试正文。")),
      300,
    );
    const task = await client.rewrite({
      doc_id: upload.doc_id,
      language: "zh",
      strength: "standard",
      protected_seg_ids: [],
    });

    clock += 60 * 60 * 1000;
    expect((await client.getHistory()).items.some((item) => item.doc_id === upload.doc_id)).toBe(true);
    await expect(client.getResult(upload.doc_id)).resolves.toMatchObject({ doc_id: upload.doc_id });

    await vi.advanceTimersByTimeAsync(600);
    expect((await client.getTask(task.task_id)).status).toBe("completed");
    clock += 60 * 60 * 1000;

    await expect(client.getResult(upload.doc_id)).rejects.toThrow("文档不存在");
    expect((await client.getHistory()).items.some((item) => item.doc_id === upload.doc_id)).toBe(false);
    await expect(client.getTask(task.task_id)).rejects.toThrow("任务不存在");
  });
});
