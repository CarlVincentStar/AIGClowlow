// @vitest-environment jsdom

import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { DocumentDiagnostics } from "../types";
import { DiagnosticsPanel } from "./DiagnosticsPanel";

const diagnostics: DocumentDiagnostics = {
  doc_id: "diagnostics-doc",
  filename: "论文.docx",
  segment_count: 10,
  protected_count: 2,
  editable_count: 8,
  section_counts: {
    abstract: 1,
    conclusion: 2,
    introduction: 3,
    model: 4,
    unknown: 5,
  },
  risk_counts: {
    explicit_connector: 1,
    four_char_cliche: 2,
    low_risk_scientific_fact: 3,
    ordered_triplet: 4,
    vague_attribution: 5,
  },
  recommended_strength: "standard",
  recommended_preset: "scientific_paper",
  warnings: [],
  segments: [],
};

afterEach(() => {
  cleanup();
});

describe("DiagnosticsPanel metric labels", () => {
  it("shows known section and risk enum keys as clear Chinese labels", () => {
    render(<DiagnosticsPanel diagnostics={diagnostics} onUseRecommended={vi.fn()} />);

    const sectionMetrics = screen.getByText("章节识别").parentElement;
    const riskMetrics = screen.getByText("风险标签").parentElement;
    expect(sectionMetrics).not.toBeNull();
    expect(riskMetrics).not.toBeNull();

    expect(within(sectionMetrics!).getByText("摘要 · 1")).toBeVisible();
    expect(within(sectionMetrics!).getByText("结论 · 2")).toBeVisible();
    expect(within(sectionMetrics!).getByText("引言 · 3")).toBeVisible();
    expect(within(sectionMetrics!).getByText("模型与方法 · 4")).toBeVisible();
    expect(within(sectionMetrics!).getByText("未识别章节 · 5")).toBeVisible();

    expect(within(riskMetrics!).getByText("显式连接词 · 1")).toBeVisible();
    expect(within(riskMetrics!).getByText("套语化四字词 · 2")).toBeVisible();
    expect(within(riskMetrics!).getByText("低风险科学事实 · 3")).toBeVisible();
    expect(within(riskMetrics!).getByText("连续列举 · 4")).toBeVisible();
    expect(within(riskMetrics!).getByText("模糊归因 · 5")).toBeVisible();

    expect(screen.queryByText(/explicit_connector|four_char_cliche|abstract|conclusion/)).not.toBeInTheDocument();
  });

  it("keeps unknown future keys visible through a readable fallback", () => {
    render(
      <DiagnosticsPanel
        diagnostics={{
          ...diagnostics,
          section_counts: { ...diagnostics.section_counts, future_section_kind: 2 },
          risk_counts: { ...diagnostics.risk_counts, "future-risk-tag": 3 },
        }}
        onUseRecommended={vi.fn()}
      />,
    );

    expect(screen.getByText("其他（future section kind） · 2")).toBeVisible();
    expect(screen.getByText("其他（future risk tag） · 3")).toBeVisible();
  });
});
