// 集中管理对外文案。合规约束（PRD 1.5 / 7.3）：
// 统一措辞为"语言润色 / 表达优化 / 改写"，禁止出现"保证通过 / 规避检测 / 100%"等字样。

import type { Language, Strength } from "../types";

export const STRENGTH_OPTIONS: {
  value: Strength;
  title: string;
  desc: string;
}[] = [
  {
    value: "light",
    title: "轻度润色",
    desc: "仅改善流畅度与用词，几乎不动句子结构，适合英文母语润色。",
  },
  {
    value: "standard",
    title: "标准",
    desc: "句式重组、同义替换、语序调整，保持原意。",
  },
  {
    value: "strong",
    title: "强力",
    desc: "更大幅度改写句子结构与表达方式，原意不变，适合 AI 痕迹明显的初稿。",
  },
];

export const LANGUAGE_OPTIONS: { value: Language; title: string; desc: string }[] = [
  { value: "zh", title: "中文", desc: "知网 / 维普 / 万方 学术语境" },
  { value: "en", title: "English", desc: "Turnitin / GPTZero 语境" },
];

// 学术诚信提示（PRD 1.5），首次使用弹窗与结果页常驻均引用此处。
export const INTEGRITY_NOTICE =
  "本工具用于语言润色与表达优化，不保证规避任何检测系统；请遵守所在机构的学术规范，对最终内容负责。";

export const STRENGTH_LABEL: Record<Strength, string> = {
  light: "轻度润色",
  standard: "标准",
  strong: "强力",
};

export const SEGMENT_TYPE_LABEL: Record<string, string> = {
  heading: "标题",
  paragraph: "正文",
  table_cell: "表格",
  caption: "图表说明",
};

export const SECTION_KIND_LABEL: Record<string, string> = {
  abstract: "摘要",
  introduction: "引言",
  literature_review: "文献综述",
  hypothesis: "研究假设",
  data: "数据与样本",
  model: "模型设定",
  methods: "研究方法",
  results: "研究结果",
  mechanism: "机制分析",
  heterogeneity: "异质性分析",
  robustness: "稳健性检验",
  discussion: "讨论",
  conclusion: "结论",
  unknown: "未识别",
};

export const RISK_TAG_LABEL: Record<string, string> = {
  explicit_connector: "显式连接词",
  four_char_cliche: "套语化四字词",
  low_risk_scientific_fact: "低风险科学事实",
  ordered_triplet: "连续列举",
  vague_attribution: "模糊归因",
  absolute_claim: "绝对化论断",
  theory_opening: "理论化开场",
  low_sentence_burstiness: "句式节奏单一",
};

export function enumLabel(
  value: string,
  labels: Record<string, string>,
  category: "章节" | "风险",
): string {
  if (Object.prototype.hasOwnProperty.call(labels, value)) return labels[value];

  if (import.meta.env.DEV) console.warn(`未识别的${category}枚举：${value}`);
  return "未识别";
}
