import type { DocumentQualitySummary, EvidenceLevel } from "../types";
import { Panel } from "./ui";

const EVIDENCE_LABELS: Record<EvidenceLevel, string> = {
  demo: "演示数据",
  local_heuristic: "本地提示",
  provider_review: "Provider 复核",
  external_detector: "外部检测结果",
};

export function QualitySummaryPanel({ summary }: { summary: DocumentQualitySummary }) {
  // 正向 delta 表示本地表达模式提示下降（显示为 -N）。
  const riskDelta =
    typeof summary.average_risk_delta === "number"
      ? `${summary.average_risk_delta > 0 ? "-" : "+"}${Math.abs(Math.round(summary.average_risk_delta))}`
      : "未统计";

  const changeHint = "原文与改写文本的平均字符变化比例，仅用于描述文本差异。";
  const riskHint = "本地启发式生成的表达模式提示，仅用于辅助人工复核。";
  const evidenceEntries = (Object.entries(summary.evidence_counts) as [EvidenceLevel, number][])
    .filter(([, count]) => count > 0);
  const hasDemo = (summary.evidence_counts.demo ?? 0) > 0;

  return (
    <Panel className="space-y-3">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-500">
        <span className="font-medium text-slate-700">
          {hasDemo ? "演示数据，不提供质量结论" : "质量证据来源"}
        </span>
        {evidenceEntries.map(([level, count]) => (
          <span key={level}>{EVIDENCE_LABELS[level]} {count}</span>
        ))}
        {summary.meaning_review_count > 0 && (
          <span>待人工语义复核 {summary.meaning_review_count}</span>
        )}
      </div>
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
        <Metric label="已接受" value={summary.accepted} tone="success" />
        <Metric label="已拒绝" value={summary.rejected} tone="warning" />
        <Metric label="需复核" value={summary.review} tone="review" />
        <Metric label="失败" value={summary.failed} tone={summary.failed > 0 ? "danger" : "muted"} />
        <Metric
          label="平均变化"
          value={`${Math.round(summary.average_changed_ratio * 100)}%`}
          title={changeHint}
        />
        <Metric label="表达提示变化" value={riskDelta} title={riskHint} />
      </div>
    </Panel>
  );
}

type Tone = "success" | "warning" | "review" | "danger" | "muted" | "default";

function Metric({
  label,
  value,
  tone = "default",
  title,
}: {
  label: string;
  value: number | string;
  tone?: Tone;
  title?: string;
}) {
  const valueColor: Record<Tone, string> = {
    success: "text-emerald-700",
    warning: "text-amber-700",
    review: "text-violet-700",
    danger: "text-rose-700",
    muted: "text-slate-400",
    default: "text-slate-900",
  };
  return (
    <div
      className="rounded-lg border border-slate-200 bg-slate-50/70 px-3 py-2.5"
      title={title}
    >
      <div className="text-xs text-slate-500">{label}</div>
      <div className={`mt-0.5 text-lg font-semibold ${valueColor[tone]}`}>{value}</div>
    </div>
  );
}
