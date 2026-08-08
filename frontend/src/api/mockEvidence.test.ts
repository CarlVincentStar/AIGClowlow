// @vitest-environment jsdom

import { describe, expect, it } from "vitest";

import { MockApiClient } from "./mock";

describe("MockApiClient evidence boundary", () => {
  it("never emits numeric quality or risk values for demo results", async () => {
    const client = new MockApiClient();
    const file = {
      name: "demo.txt",
      type: "text/plain",
      text: async () => "标题\n\n该方法具有重要作用。",
    } as File;
    const upload = await client.upload(file);
    const task = await client.rewrite({
      doc_id: upload.doc_id,
      language: "zh",
      strength: "standard",
      protected_seg_ids: [],
    });

    for (;;) {
      const state = await client.getTask(task.task_id);
      if (["completed", "completed_with_errors", "failed"].includes(state.status)) break;
      await new Promise((resolve) => setTimeout(resolve, 20));
    }

    const result = await client.getResult(upload.doc_id);
    const evaluation = await client.getEvaluation(upload.doc_id);
    const reports = result.segments.flatMap((segment) =>
      segment.quality_report ? [segment.quality_report] : [],
    );

    expect(reports.length).toBeGreaterThan(0);
    for (const report of reports) {
      expect(report.evidence_level).toBe("demo");
      expect(report.meaning_check_status).toBe("not_checked");
      expect(report.overall_score).toBeNull();
      expect(report.risk_before).toBeNull();
      expect(report.risk_after).toBeNull();
      expect(report.risk_delta).toBeNull();
      for (const candidate of report.candidate_scores ?? []) {
        expect(candidate.score).toBeNull();
        expect(candidate.risk_before).toBeNull();
        expect(candidate.risk_after).toBeNull();
        expect(candidate.risk_delta).toBeNull();
      }
    }
    expect(evaluation.evaluated).toBe(0);
    expect(evaluation.average_risk_before).toBeNull();
    expect(evaluation.average_risk_after).toBeNull();
    expect(evaluation.average_risk_delta).toBeNull();
    expect(evaluation.segments.every((segment) => segment.sentence_risks_before.length === 0)).toBe(true);
    expect(evaluation.segments.every((segment) => segment.sentence_risks_after.length === 0)).toBe(true);
  });
});
