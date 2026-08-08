import { describe, expect, it } from "vitest";

import type { QualityReport } from "../types";
import { getQualityBadgePresentation } from "./ComparePage";

describe("ComparePage quality badge evidence states", () => {
  it("keeps provider evidence neutral when scores are null and meaning needs review", () => {
    const report: QualityReport = {
      action: "pass",
      evidence_level: "provider_review",
      meaning_check_status: "needs_review",
      overall_score: null,
      changed_ratio: 0.22,
      attempts: 1,
      issues: [],
      retry_hint: null,
      risk_before: null,
      risk_after: null,
      risk_delta: null,
    };

    const presentation = getQualityBadgePresentation(report);

    expect(presentation.tone).toBe("review");
    expect(presentation.label).toContain("语义待复核");
    expect(presentation.label).not.toContain("无阻断项");
    expect(presentation.title).not.toContain("分数：null");
  });
});
