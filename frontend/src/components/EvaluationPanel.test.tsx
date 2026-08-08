// @vitest-environment jsdom

import "@testing-library/jest-dom/vitest";
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { DocumentEvaluation } from "../types";
import { EvaluationPanel } from "./EvaluationPanel";

const demoEvaluation: DocumentEvaluation = {
  doc_id: "demo-doc",
  filename: "demo.txt",
  total: 1,
  evaluated: 0,
  protected: 0,
  failed: 0,
  risk_not_reduced: 0,
  average_risk_before: null,
  average_risk_after: null,
  average_risk_delta: null,
  evidence_counts: { demo: 1 },
  meaning_review_count: 0,
  segments: [
    {
      seg_id: 0,
      type: "paragraph",
      protected: false,
      status: "done",
      accepted: null,
      evidence_level: "demo",
      meaning_check_status: "not_checked",
      risk_before: null,
      risk_after: null,
      risk_delta: null,
      changed_ratio: 0.2,
      action: "ok",
      reasons: [],
      sentence_risks_before: [],
      sentence_risks_after: [],
    },
  ],
  disclaimer: "演示数据，不提供质量结论。",
};

describe("EvaluationPanel unevaluated states", () => {
  it("does not turn demo all-null evidence into a zero-risk success state", () => {
    render(<EvaluationPanel evaluation={demoEvaluation} onRetryRisky={vi.fn()} />);

    expect(screen.getByText("演示数据，不提供质量结论。")).toBeVisible();
    expect(screen.getByText("未评估")).toBeVisible();
    expect(screen.queryByText("提示未改善段")).not.toBeInTheDocument();
    expect(screen.queryByText(/没有表达提示未改善/)).not.toBeInTheDocument();
    expect(screen.queryByText(/无表达提示未改善/)).not.toBeInTheDocument();
  });
});
