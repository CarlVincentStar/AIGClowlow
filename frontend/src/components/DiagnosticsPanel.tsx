import type { DocumentDiagnostics, Strength } from "../types";
import { STRENGTH_LABEL } from "../api/labels";
import { Badge, Button, Panel, SectionHeader } from "./ui";

interface Props {
  diagnostics: DocumentDiagnostics;
  onUseRecommended: (strength: Strength) => void;
}

const SECTION_LABELS: Record<string, string> = {
  abstract: "摘要",
  conclusion: "结论",
  introduction: "引言",
  model: "模型与方法",
  unknown: "未识别章节",
};

const RISK_LABELS: Record<string, string> = {
  explicit_connector: "显式连接词",
  four_char_cliche: "套语化四字词",
  low_risk_scientific_fact: "低风险科学事实",
  ordered_triplet: "连续列举",
  vague_attribution: "模糊归因",
};

export function DiagnosticsPanel({ diagnostics, onUseRecommended }: Props) {
  return (
    <Panel className="space-y-4">
      <SectionHeader
        eyebrow="运行前诊断"
        title="文档诊断"
        action={
          <Button
            type="button"
            tone="brand"
            variant="soft"
            size="sm"
            onClick={() => onUseRecommended(diagnostics.recommended_strength)}
          >
            使用建议强度：{STRENGTH_LABEL[diagnostics.recommended_strength] ?? diagnostics.recommended_strength}
          </Button>
        }
      />

      <div className="grid grid-cols-3 gap-2">
        <Stat label="总段数" value={diagnostics.segment_count} />
        <Stat label="可改写" value={diagnostics.editable_count} tone="brand" />
        <Stat label="自动保护" value={diagnostics.protected_count} tone="muted" />
      </div>

      {diagnostics.warnings.length > 0 && (
        <div className="space-y-1.5">
          {diagnostics.warnings.map((warning) => (
            <p key={warning} className="rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-700">
              {warning}
            </p>
          ))}
        </div>
      )}

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <Metric title="章节识别" values={diagnostics.section_counts} labels={SECTION_LABELS} />
        <Metric title="风险标签" values={diagnostics.risk_counts} labels={RISK_LABELS} />
      </div>
    </Panel>
  );
}

function Stat({
  label,
  value,
  tone = "default",
}: {
  label: string;
  value: number;
  tone?: "default" | "brand" | "muted";
}) {
  const valueColor =
    tone === "brand" ? "text-brand-700" : tone === "muted" ? "text-slate-500" : "text-slate-900";
  return (
    <div className="rounded-lg border border-slate-200 bg-slate-50/70 px-3 py-2.5 text-center">
      <div className={`text-xl font-semibold ${valueColor}`}>{value}</div>
      <div className="mt-0.5 text-xs text-slate-500">{label}</div>
    </div>
  );
}

function Metric({
  title,
  values,
  labels,
}: {
  title: string;
  values: Record<string, number>;
  labels: Record<string, string>;
}) {
  const rows = Object.entries(values).slice(0, 6);
  return (
    <div className="rounded-lg bg-slate-50 p-3">
      <div className="mb-2 text-xs font-medium text-slate-500">{title}</div>
      {rows.length === 0 ? (
        <p className="text-xs text-slate-400">无</p>
      ) : (
        <div className="flex flex-wrap gap-1.5">
          {rows.map(([key, value]) => (
            <Badge key={key} tone="neutral">
              {formatMetricLabel(key, labels)} · {value}
            </Badge>
          ))}
        </div>
      )}
    </div>
  );
}

function formatMetricLabel(key: string, labels: Record<string, string>): string {
  const knownLabel = labels[key];
  if (knownLabel) return knownLabel;

  const readableKey = key.trim().replace(/[_-]+/g, " ").replace(/\s+/g, " ").slice(0, 64);
  return `其他（${readableKey || "未命名"}）`;
}
