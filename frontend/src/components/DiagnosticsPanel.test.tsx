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
    introduction: 2,
    literature_review: 3,
    hypothesis: 4,
    data: 5,
    model: 6,
    methods: 7,
    results: 8,
    mechanism: 9,
    heterogeneity: 10,
    robustness: 11,
    discussion: 12,
    conclusion: 13,
    unknown: 14,
  },
  risk_counts: {
    explicit_connector: 1,
    four_char_cliche: 2,
    low_risk_scientific_fact: 3,
    ordered_triplet: 4,
    vague_attribution: 5,
    absolute_claim: 6,
    theory_opening: 7,
    low_sentence_burstiness: 8,
  },
  recommended_strength: "standard",
  recommended_preset: "scientific_paper",
  warnings: [],
  segments: [],
};

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("DiagnosticsPanel metric labels", () => {
  it("shows known section and risk enum keys as clear Chinese labels", () => {
    render(<DiagnosticsPanel diagnostics={diagnostics} onUseRecommended={vi.fn()} />);

    const sectionMetrics = screen.getByText("章节识别").parentElement;
    const riskMetrics = screen.getByText("风险标签").parentElement;
    expect(sectionMetrics).not.toBeNull();
    expect(riskMetrics).not.toBeNull();

    expect(within(sectionMetrics!).getByText("摘要 · 1")).toBeVisible();
    expect(within(sectionMetrics!).getByText("引言 · 2")).toBeVisible();
    expect(within(sectionMetrics!).getByText("文献综述 · 3")).toBeVisible();
    expect(within(sectionMetrics!).getByText("研究假设 · 4")).toBeVisible();
    expect(within(sectionMetrics!).getByText("数据与样本 · 5")).toBeVisible();
    expect(within(sectionMetrics!).getByText("模型设定 · 6")).toBeVisible();
    expect(within(sectionMetrics!).getByText("研究方法 · 7")).toBeVisible();
    expect(within(sectionMetrics!).getByText("研究结果 · 8")).toBeVisible();
    expect(within(sectionMetrics!).getByText("机制分析 · 9")).toBeVisible();
    expect(within(sectionMetrics!).getByText("异质性分析 · 10")).toBeVisible();
    expect(within(sectionMetrics!).getByText("稳健性检验 · 11")).toBeVisible();
    expect(within(sectionMetrics!).getByText("讨论 · 12")).toBeVisible();
    expect(within(sectionMetrics!).getByText("结论 · 13")).toBeVisible();
    expect(within(sectionMetrics!).getByText("未识别 · 14")).toBeVisible();

    expect(within(riskMetrics!).getByText("显式连接词 · 1")).toBeVisible();
    expect(within(riskMetrics!).getByText("套语化四字词 · 2")).toBeVisible();
    expect(within(riskMetrics!).getByText("低风险科学事实 · 3")).toBeVisible();
    expect(within(riskMetrics!).getByText("连续列举 · 4")).toBeVisible();
    expect(within(riskMetrics!).getByText("模糊归因 · 5")).toBeVisible();
    expect(within(riskMetrics!).getByText("绝对化论断 · 6")).toBeVisible();
    expect(within(riskMetrics!).getByText("理论化开场 · 7")).toBeVisible();
    expect(within(riskMetrics!).getByText("句式节奏单一 · 8")).toBeVisible();

    expect(
      screen.queryByText(
        /explicit_connector|four_char_cliche|absolute_claim|theory_opening|abstract|literature_review|heterogeneity/,
      ),
    ).not.toBeInTheDocument();
  });

  it("uses a non-leaking fallback and warns developers for unknown future keys", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    render(
      <DiagnosticsPanel
        diagnostics={{
          ...diagnostics,
          section_counts: Object.fromEntries([
            ...Object.entries(diagnostics.section_counts),
            ["future_section_kind", 2],
            ["__proto__", 4],
            ["constructor", 5],
          ]),
          risk_counts: { ...diagnostics.risk_counts, "future-risk-tag": 3 },
        }}
        onUseRecommended={vi.fn()}
      />,
    );

    expect(screen.getByText("未识别 · 2")).toBeVisible();
    expect(screen.getByText("未识别 · 3")).toBeVisible();
    expect(screen.getByText("未识别 · 4")).toBeVisible();
    expect(screen.getByText("未识别 · 5")).toBeVisible();
    expect(screen.queryByText(/future_section_kind|future-risk-tag|__proto__|constructor/)).not.toBeInTheDocument();
    expect(warn).toHaveBeenCalledWith("未识别的章节枚举：future_section_kind");
    expect(warn).toHaveBeenCalledWith("未识别的风险枚举：future-risk-tag");
    expect(warn).toHaveBeenCalledWith("未识别的章节枚举：__proto__");
    expect(warn).toHaveBeenCalledWith("未识别的章节枚举：constructor");
  });
});
