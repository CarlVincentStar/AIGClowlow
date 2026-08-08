// 表达风格控制（v1.7）：风格 profile + 改写密度 + 可选自定义风格样例。
// 仅影响表达语域与句式密度，绝不出现"绕过检测/保证通过"等文案。
// 自定义样例只用于风格指纹蒸馏，后端绝不回显原文。

import type { ChangeDensity, StyleProfile } from "../types";
import { Textarea, cx } from "./ui";

const STYLE_OPTIONS: { value: StyleProfile; title: string; desc: string }[] = [
  { value: "academic_natural", title: "自然学术", desc: "减少模板化连接词，正式克制" },
  { value: "academic_concise", title: "精炼学术", desc: "压缩冗余解释，保留关键论点" },
  { value: "supervisor_revision", title: "导师修改", desc: "语气稳健，指出关系与边界" },
  { value: "journal_polish", title: "期刊润色", desc: "增强句法层次与段内衔接" },
  { value: "custom", title: "自定义", desc: "贴近你提供的风格样例特征" },
];

const DENSITY_OPTIONS: { value: ChangeDensity; title: string; desc: string }[] = [
  { value: "conservative", title: "克制", desc: "优先保护原句信息" },
  { value: "balanced", title: "均衡", desc: "保留原意，调整句式节奏" },
  { value: "assertive", title: "较强", desc: "可进行更明显的句法重组" },
];

const MAX_SAMPLE = 1500;

export function StyleControlsPanel({
  styleProfile,
  changeDensity,
  styleSample,
  onStyleProfileChange,
  onChangeDensityChange,
  onStyleSampleChange,
}: {
  styleProfile: StyleProfile;
  changeDensity: ChangeDensity;
  styleSample: string;
  onStyleProfileChange: (value: StyleProfile) => void;
  onChangeDensityChange: (value: ChangeDensity) => void;
  onStyleSampleChange: (value: string) => void;
}) {
  return (
    <div className="space-y-3">
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        {STYLE_OPTIONS.map((opt) => (
          <Tile
            key={opt.value}
            selected={styleProfile === opt.value}
            title={opt.title}
            desc={opt.desc}
            onClick={() => onStyleProfileChange(opt.value)}
          />
        ))}
      </div>

      <div>
        <p className="mb-1.5 text-xs font-medium text-slate-500">改写密度</p>
        <div className="grid grid-cols-3 gap-2">
          {DENSITY_OPTIONS.map((opt) => (
            <Tile
              key={opt.value}
              selected={changeDensity === opt.value}
              title={opt.title}
              desc={opt.desc}
              onClick={() => onChangeDensityChange(opt.value)}
            />
          ))}
        </div>
      </div>

      {styleProfile === "custom" && (
        <div className="space-y-1.5">
          <Textarea
            value={styleSample}
            maxLength={MAX_SAMPLE}
            rows={4}
            placeholder="粘贴一段你认可的写作风格样例（仅发送到本地后端提取句式节奏与正式程度，不会照抄、不会回显，也不会原文发送给第三方模型）。"
            onChange={(e) => onStyleSampleChange(e.target.value.slice(0, MAX_SAMPLE))}
          />
          <p className="text-right text-xs text-slate-400">
            {styleSample.length} / {MAX_SAMPLE}
          </p>
        </div>
      )}
    </div>
  );
}

function Tile({
  selected,
  title,
  desc,
  onClick,
}: {
  selected: boolean;
  title: string;
  desc: string;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={cx(
        "rounded-lg border p-2.5 text-left transition",
        selected
          ? "border-brand-300 bg-brand-50 shadow-sm ring-2 ring-brand-100"
          : "border-slate-200 bg-white hover:border-brand-200 hover:bg-brand-50/30",
      )}
    >
      <div className="text-sm font-medium text-slate-800">{title}</div>
      <div className="mt-0.5 text-xs leading-5 text-slate-500">{desc}</div>
    </button>
  );
}
