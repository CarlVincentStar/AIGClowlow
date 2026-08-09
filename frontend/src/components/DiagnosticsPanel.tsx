import type { DocumentDiagnostics, Strength } from "../types";
import {
  enumLabel,
  RISK_TAG_LABEL,
  SECTION_KIND_LABEL,
  STRENGTH_LABEL,
} from "../api/labels";
import { Badge, Button, Panel, SectionHeader } from "./ui";

interface Props {
  diagnostics: DocumentDiagnostics;
  onUseRecommended: (strength: Strength) => void;
}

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
        <Metric
          title="章节识别"
          values={diagnostics.section_counts}
          labels={SECTION_KIND_LABEL}
          category="章节"
        />
        <Metric
          title="风险标签"
          values={diagnostics.risk_counts}
          labels={RISK_TAG_LABEL}
          category="风险"
        />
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
  category,
}: {
  title: string;
  values: Record<string, number>;
  labels: Record<string, string>;
  category: "章节" | "风险";
}) {
  const rows = Object.entries(values);
  return (
    <div className="rounded-lg bg-slate-50 p-3">
      <div className="mb-2 text-xs font-medium text-slate-500">{title}</div>
      {rows.length === 0 ? (
        <p className="text-xs text-slate-400">无</p>
      ) : (
        <div className="flex flex-wrap gap-1.5">
          {rows.map(([key, value]) => (
            <Badge key={key} tone="neutral">
              {enumLabel(key, labels, category)} · {value}
            </Badge>
          ))}
        </div>
      )}
    </div>
  );
}
