import type { RewritePreset } from "../types";
import { Badge, cx } from "./ui";

const PRESETS: { value: RewritePreset; title: string; desc: string }[] = [
  { value: "scientific_paper", title: "科研论文", desc: "适合实验、模型、结果、讨论完整论文" },
  { value: "thesis_chapter", title: "学位论文", desc: "适合章节式长文，强调连贯与规范" },
  { value: "literature_review", title: "文献综述/人文社科", desc: "适合论述密集、引用密集文本" },
  { value: "general_academic", title: "通用报告", desc: "适合课程论文、研究报告、普通学术文本" },
];

export function PresetSelector({
  value,
  onChange,
}: {
  value: RewritePreset;
  onChange: (value: RewritePreset) => void;
}) {
  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
      {PRESETS.map((preset) => {
        const selected = value === preset.value;
        return (
          <button
            key={preset.value}
            type="button"
            onClick={() => onChange(preset.value)}
            className={cx(
              "rounded-lg border p-4 text-left transition",
              selected
                ? "border-brand-300 bg-brand-50 shadow-sm ring-2 ring-brand-100"
                : "border-slate-200 bg-white hover:border-brand-200 hover:bg-brand-50/30",
            )}
          >
            <div className="flex items-center justify-between gap-2">
              <div className="font-medium text-slate-800">{preset.title}</div>
              {selected && <Badge tone="brand">已选择</Badge>}
            </div>
            <div className="mt-1 text-xs leading-5 text-slate-500">{preset.desc}</div>
          </button>
        );
      })}
    </div>
  );
}
