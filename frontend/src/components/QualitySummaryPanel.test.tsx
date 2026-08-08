// @vitest-environment jsdom

import "@testing-library/jest-dom/vitest";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { DocumentQualitySummary } from "../types";
import { QualitySummaryPanel } from "./QualitySummaryPanel";

const demoSummary: DocumentQualitySummary = {
  doc_id: "demo-doc",
  filename: "demo.txt",
  total: 1,
  done: 1,
  protected: 0,
  failed: 0,
  accepted: 0,
  rejected: 0,
  review: 0,
  average_changed_ratio: 0.237,
  average_risk_before: null,
  average_risk_after: null,
  average_risk_delta: null,
  evidence_counts: { demo: 1 },
  meaning_review_count: 0,
  multi_candidate_segments: 0,
  issues: [],
  rewrite_meta: { provider: "mock" },
};

describe("QualitySummaryPanel evidence disclosure", () => {
  it("shows a demo disclaimer without invented numeric quality or risk values", () => {
    render(<QualitySummaryPanel summary={demoSummary} />);

    expect(screen.getByText("演示数据，不提供质量结论")).toBeVisible();
    expect(screen.queryByText("92")).not.toBeInTheDocument();
    expect(screen.queryByText("外部检测结果")).not.toBeInTheDocument();

    const riskMetric = screen.getByText("表达提示变化").parentElement;
    expect(riskMetric).toHaveTextContent("未统计");
    expect(riskMetric).not.toHaveTextContent("0");
  });
});
