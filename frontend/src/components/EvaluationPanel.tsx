// 质量证据面板：按 evidence_level 展示来源；本地路径只称表达模式提示。

import { useState } from "react";
import type { DocumentEvaluation, EvidenceLevel, SegmentEvaluation } from "../types";
import { Badge, Button, Panel, cx } from "./ui";

function formatDelta(value: number | null | undefined): string {
  if (typeof value !== "number") return "未统计";
  // 正向 delta = 风险下降，展示为 -N；负向 = 风险上升，展示为 +N。
  const sign = value > 0 ? "-" : value < 0 ? "+" : "";
  return `${sign}${Math.abs(Math.round(value))}`;
}

export function EvaluationPanel({
  evaluation,
  onRetryRisky,
  busy = false,
}: {
  evaluation: DocumentEvaluation;
  onRetryRisky: (segIds: number[]) => void;
  busy?: boolean;
}) {
  const [expanded, setExpanded] = useState<number | null>(null);

  // 风险定向重试候选：评估判定为 retry 且非保护/非失败段。
  const retryCandidates = evaluation.segments.filter((seg) => seg.action === "retry");
  const candidateIds = retryCandidates.map((seg) => seg.seg_id);
  const evidenceTitle = evaluationEvidenceTitle(evaluation.evidence_counts);
  const isUnevaluated = evaluation.evaluated === 0;

  return (
    <Panel className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="text-base font-semibold text-slate-900">{evidenceTitle}</h3>
          <p className="mt-0.5 text-xs leading-5 text-slate-500">{evaluation.disclaimer}</p>
        </div>
        {!isUnevaluated && (
          <Button
            tone="review"
            variant="soft"
            size="sm"
            disabled={busy || candidateIds.length === 0}
            onClick={() => onRetryRisky(candidateIds)}
            title={
              candidateIds.length > 0
                ? `重试 ${candidateIds.length} 个表达提示未改善段`
                : "没有表达提示未改善的可改写段"
            }
          >
            {busy
              ? "重试中…"
              : candidateIds.length > 0
                ? `重试表达提示未改善段 ${candidateIds.length}`
                : "无表达提示未改善段"}
          </Button>
        )}
      </div>

      {isUnevaluated ? (
        <p className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-600">
          未评估
        </p>
      ) : (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <Metric label="改写前提示" value={formatRisk(evaluation.average_risk_before)} />
          <Metric label="改写后提示" value={formatRisk(evaluation.average_risk_after)} />
          <Metric label="提示变化" value={formatDelta(evaluation.average_risk_delta)} />
          <Metric
            label="提示未改善段"
            value={evaluation.risk_not_reduced}
            tone={evaluation.risk_not_reduced > 0 ? "warning" : "muted"}
          />
        </div>
      )}

      {!isUnevaluated && retryCandidates.length > 0 ? (
        <div className="space-y-2">
          <p className="text-xs font-semibold uppercase tracking-wide text-slate-400">
            表达提示未改善 / 建议重试段（{retryCandidates.length}）
          </p>
          <ul className="space-y-1.5">
            {retryCandidates.map((seg) => (
              <li
                key={seg.seg_id}
                className="rounded-lg border border-amber-200 bg-amber-50/60 p-2.5"
              >
                <button
                  type="button"
                  onClick={() => setExpanded(expanded === seg.seg_id ? null : seg.seg_id)}
                  className="flex w-full items-center justify-between gap-2 text-left"
                >
                  <span className="flex items-center gap-2">
                    <Badge tone="neutral">#{seg.seg_id}</Badge>
                    <span className="text-xs text-slate-600">
                      提示变化 {formatDelta(seg.risk_delta)}
                    </span>
                  </span>
                  <span className="text-xs text-brand-600">
                    {expanded === seg.seg_id ? "收起" : "原因"}
                  </span>
                </button>
                {expanded === seg.seg_id && <SegmentReasons seg={seg} />}
              </li>
            ))}
          </ul>
        </div>
      ) : !isUnevaluated ? (
        <p className="rounded-lg bg-emerald-50 px-3 py-2 text-xs text-emerald-700">
          没有表达提示未改善的可改写段；如仍想调整，可手动选择段落重试。
        </p>
      ) : null}
    </Panel>
  );
}

function SegmentReasons({ seg }: { seg: SegmentEvaluation }) {
  const sentences = seg.sentence_risks_after.filter((s) => s.reasons.length > 0).slice(0, 4);
  return (
    <div className="mt-2 space-y-2 border-t border-amber-200/70 pt-2">
      {seg.reasons.length > 0 && (
        <ul className="list-disc space-y-0.5 pl-4 text-xs text-slate-600">
          {seg.reasons.slice(0, 4).map((reason, index) => (
            <li key={index}>{reason}</li>
          ))}
        </ul>
      )}
      {sentences.length > 0 && (
        <div className="space-y-1">
          {sentences.map((sentence) => (
            <div key={sentence.index} className="text-xs text-slate-500">
              <span className="text-slate-400">句 {sentence.index + 1}（提示 {Math.round(sentence.risk_score)}）：</span>
              {sentence.reasons.join("；")}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function evaluationEvidenceTitle(counts: DocumentEvaluation["evidence_counts"]): string {
  const levels = (Object.entries(counts) as [EvidenceLevel, number][]).filter(
    ([, count]) => count > 0,
  );
  const labels: Record<EvidenceLevel, string> = {
    demo: "演示数据",
    local_heuristic: "本地提示",
    provider_review: "Provider 复核",
    external_detector: "外部检测结果",
  };
  if (levels.length === 0) return "未评估";
  return levels.map(([level]) => labels[level]).join(" + ");
}

function formatRisk(value: number | null | undefined): string {
  return typeof value === "number" ? String(Math.round(value)) : "未统计";
}

type Tone = "muted" | "warning" | "default";

function Metric({
  label,
  value,
  tone = "default",
}: {
  label: string;
  value: number | string;
  tone?: Tone;
}) {
  const color: Record<Tone, string> = {
    muted: "text-slate-400",
    warning: "text-amber-700",
    default: "text-slate-900",
  };
  return (
    <div className="rounded-lg border border-slate-200 bg-slate-50/70 px-3 py-2.5">
      <div className="text-xs text-slate-500">{label}</div>
      <div className={cx("mt-0.5 text-lg font-semibold", color[tone])}>{value}</div>
    </div>
  );
}
