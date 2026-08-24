import type { RewritePreset } from "../types";
import { RadioCardGroup } from "./RadioCardGroup";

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
    <RadioCardGroup
      legend="场景预设"
      value={value}
      onChange={onChange}
      className="grid grid-cols-1 gap-3 sm:grid-cols-2"
      options={PRESETS.map((preset) => ({
        value: preset.value,
        label: preset.title,
        description: preset.desc,
      }))}
    />
  );
}
