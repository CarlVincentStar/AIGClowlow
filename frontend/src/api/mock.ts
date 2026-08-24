// 内置 Mock 后端（C-01 / 协作纪律 8.4）：让前端无需真实后端即可独立跑通全流程。
// 行为对齐 PRD 4.5 契约与后端 MockProvider（只做演示性改写，不写入调试标签）。
// 切换到真实后端：把 .env 中 VITE_USE_MOCK 设为 false。

import type { ApiClient } from "./client";
import { activeTaskConflict } from "./client";
import { stripLegacyMockPrefix } from "./textCleanup";
import {
  canBulkAcceptSegment,
  exportPreviewText,
  isLockedProtectedSegment,
  markMockRewriteDone,
  markMockRewriteFailed,
  markMockSkippedSegment,
  prepareMockRewriteSegment,
} from "./segmentRules";
import type {
  ActiveTaskResponse,
  AgentEvent,
  AgentEventPage,
  AgentRunCreateRequest,
  AgentRunResponse,
  AgentRunStatus,
  BulkAcceptResponse,
  BulkSegmentActionResponse,
  ChangeDensity,
  DeleteDocumentResponse,
  DocumentDiagnostics,
  DocumentEvaluation,
  DocumentModel,
  DocumentQualitySummary,
  HistoryItem,
  HistoryResponse,
  Language,
  RewritePreset,
  RewriteRequest,
  RewriteResponse,
  RuntimeSettings,
  RuntimeSettingsTest,
  RuntimeSettingsTestResult,
  RuntimeSettingsUpdate,
  Segment,
  SegmentDiagnostic,
  SegmentEvaluation,
  SegmentType,
  SegmentUpdateResponse,
  Strength,
  StyleProfile,
  TaskStatusResponse,
  UploadResponse,
  UsageSnapshot,
} from "../types";

interface MockTask {
  task_id: string;
  doc_id: string;
  total: number;
  processed: number;
  status: TaskStatusResponse["status"];
  error?: string;
}

const docs = new Map<string, DocumentModel>();
const tasks = new Map<string, MockTask>();
const mockExpirations = new Map<string, number>();

function deleteMockDocumentState(docId: string): number {
  docs.delete(docId);
  mockHistory.delete(docId);
  mockExpirations.delete(docId);
  for (const [runId, item] of Array.from(mockAgentRuns.entries())) {
    if (item.run.doc_id === docId) mockAgentRuns.delete(runId);
  }
  let tasksDeleted = 0;
  for (const [taskId, task] of Array.from(tasks.entries())) {
    if (task.doc_id !== docId) continue;
    tasks.delete(taskId);
    tasksDeleted += 1;
  }
  return tasksDeleted;
}

function cleanupExpiredMockState(nowMs: number): void {
  for (const [docId, expiresAtMs] of Array.from(mockExpirations.entries())) {
    // Mirror the real store boundary: in-flight work owns the document until
    // it reaches a terminal state, even if its previous retention anchor has
    // elapsed.
    if (activeMockTaskForDocument(docId)) continue;
    if (!Number.isFinite(expiresAtMs) || nowMs < expiresAtMs) continue;
    deleteMockDocumentState(docId);
  }
}

function activeMockTaskForDocument(docId: string): MockTask | undefined {
  return Array.from(tasks.values()).find(
    (task) => task.doc_id === docId && (task.status === "queued" || task.status === "processing"),
  );
}

function ensureMockDocumentIdle(docId: string): void {
  const activeTask = activeMockTaskForDocument(docId);
  if (activeTask) throw activeTaskConflict(activeTask.task_id);
  const activeRun = activeMockAgentRunForDocument(docId);
  if (activeRun) throw activeTaskConflict(activeRun.run.run_id);
}

function mockDocumentStillExists(document: DocumentModel): boolean {
  return docs.get(document.doc_id) === document;
}
let runtimeSettings: RuntimeSettings = {
  rewrite_provider: "mock",
  rewrite_api_base_url: "",
  rewrite_api_key_configured: false,
  rewrite_model: "deepseek-chat",
  rewrite_quality_check: false,
  agent_runtime_enabled: false,
  agent_planner: "deterministic",
  agent_planner_model: "",
  agent_planner_api_key_configured: false,
};

interface MockAgentRun {
  run: AgentRunResponse;
  events: AgentEvent[];
}

const mockAgentRuns = new Map<string, MockAgentRun>();

function activeMockAgentRunForDocument(docId: string): MockAgentRun | undefined {
  return Array.from(mockAgentRuns.values()).find(
    (item) =>
      item.run.doc_id === docId &&
      !["completed", "completed_with_errors", "cancelled", "failed"].includes(item.run.status),
  );
}

// 与后端 strategy.PROMPT_PROFILE 对齐，供 Mock 演示「策略已应用」证据。
function mockRewriteMeta(
  language: Language,
  strength: Strength,
  preset: RewritePreset = "scientific_paper",
  protectedTerms: string[] = [],
  styleProfile: StyleProfile = "academic_natural",
  changeDensity: ChangeDensity = "balanced",
  styleSampleConfigured = false,
) {
  const strategyStrength =
    strength === "light" ? "mild" : strength === "strong" ? "aggressive" : "standard";
  const profile = `${language}_${
    strength === "light" ? "light_academic_polish" : strength === "strong" ? "strong_academic_rewrite" : "standard_academic_rewrite"
  }`;
  const sourceFile = language === "zh" ? "prompts_zh.md" : "prompts_en.md";
  const section = strength === "light" ? "2" : strength === "strong" ? "4" : "3";
  return {
    provider: runtimeSettings.rewrite_provider,
    language,
    strength,
    strategy_strength: strategyStrength,
    prompt_profile: profile,
    system_prompt_source: `outputs/strategy/${sourceFile} · 第${section}节`,
    preset,
    protected_terms: protectedTerms,
    // v1.7 表达风格控制（低调展示）。绝不存储 raw style_sample，只记录是否配置。
    style_profile: styleProfile,
    change_density: changeDensity,
    style_sample_configured: styleSampleConfigured,
  };
}

type MockRewriteMeta = NonNullable<DocumentModel["meta"]>["rewrite"];

// 从上次 run meta 读取风格证据用于重试复用（镜像真实后端 _resolve_retry_controls）。
// 只读 profile/density；raw style_sample 不会被 Mock retry 复用，configured 标记也随之重置。
function previousMockStyle(meta: MockRewriteMeta | undefined) {
  return {
    styleProfile: meta?.style_profile ?? "academic_natural",
    changeDensity: meta?.change_density ?? "balanced",
  };
}

// 内存级最近任务与用量（v1.7），镜像后端 usage_history 契约。仅元数据/计数，无原文、无密钥。
const mockHistory = new Map<string, HistoryItem>();
const MOCK_RETENTION_HOURS = 1;
const mockUsage = {
  documents_uploaded: 0,
  rewrite_tasks_started: 0,
  provider_calls: 0,
  candidate_calls: 0,
  input_chars: 0,
  output_chars: 0,
};

function expiresAtIso(anchor: string): string {
  return new Date(
    new Date(anchor).getTime() + MOCK_RETENTION_HOURS * 60 * 60 * 1000,
  ).toISOString();
}

function recordMockUpload(doc: DocumentModel, uploadedAt: string): void {
  const existing = mockHistory.get(doc.doc_id);
  const created = existing?.created_at ?? uploadedAt;
  mockHistory.delete(doc.doc_id);
  const expiresAt = expiresAtIso(uploadedAt);
  mockExpirations.set(doc.doc_id, Date.parse(expiresAt));
  mockHistory.set(doc.doc_id, {
    doc_id: doc.doc_id,
    filename: doc.filename,
    language: doc.language,
    segment_count: doc.segments.length,
    editable_count: doc.segments.filter((seg) => !seg.protected).length,
    task_status: existing?.task_status ?? null,
    created_at: created,
    updated_at: uploadedAt,
    expires_after_hours: MOCK_RETENTION_HOURS,
    expires_at: expiresAt,
  });
  while (mockHistory.size > 20) {
    const oldest = mockHistory.keys().next().value;
    if (oldest === undefined) break;
    mockHistory.delete(oldest);
  }
  mockUsage.documents_uploaded += 1;
}

function setMockHistoryStatus(
  docId: string,
  status: TaskStatusResponse["status"] | null,
  updatedAt: string,
): void {
  const terminalExpiresAt = expiresAtIso(updatedAt);
  const isTerminal = ["completed", "completed_with_errors", "failed"].includes(status ?? "");
  if (isTerminal) {
    mockExpirations.set(docId, Date.parse(terminalExpiresAt));
  }
  const entry = mockHistory.get(docId);
  if (!entry) return;
  mockHistory.delete(docId);
  mockHistory.set(docId, {
    ...entry,
    task_status: status,
    updated_at: updatedAt,
    expires_at: isTerminal ? terminalExpiresAt : entry.expires_at,
  });
}

function recordMockProviderCalls(doc: DocumentModel): void {
  mockUsage.rewrite_tasks_started += 1;
  for (const seg of doc.segments) {
    if (seg.protected || seg.status === "skipped") continue;
    mockUsage.provider_calls += 1;
    mockUsage.input_chars += (seg.text ?? "").length;
    mockUsage.output_chars += (seg.rewritten ?? seg.text ?? "").length;
  }
}

function estimateWords(chars: number): number {
  if (chars <= 0) return 0;
  return Math.max(1, Math.round(chars / 1.6));
}

function uuid(): string {
  return "xxxxxxxx-xxxx-4xxx-yxxx".replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    const v = c === "x" ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

// 当浏览器端无法解析 .docx/.pdf 二进制时，使用这份示例论文片段作为段落来源，
// 以便完整演示解析→改写→对比→导出流程。.txt 文件则按真实内容切分。
const SAMPLE_ZH: { type: SegmentType; level: number | null; text: string }[] = [
  { type: "heading", level: 1, text: "基于深度学习的文本生成检测方法研究" },
  { type: "heading", level: 2, text: "摘要" },
  {
    type: "paragraph",
    level: null,
    text:
      "随着大规模语言模型的快速发展，人工智能生成内容在学术写作领域的应用日益广泛。本文针对当前文本生成检测技术存在的准确率不足问题，提出了一种融合语义特征与统计特征的检测框架。实验结果表明，该方法在多个公开数据集上均取得了优于现有方法的性能表现。",
  },
  { type: "heading", level: 2, text: "1 引言" },
  {
    type: "paragraph",
    level: null,
    text:
      "近年来，生成式人工智能技术取得了突破性进展，其生成的文本在流畅度和连贯性方面已经接近人类水平。然而，这也给学术诚信带来了新的挑战。如何有效区分人类撰写的文本与机器生成的文本，成为学术界和工业界共同关注的重要课题。",
  },
  {
    type: "paragraph",
    level: null,
    text:
      "现有的检测方法主要分为两大类：基于统计特征的方法和基于深度学习的方法。前者依赖于词频、困惑度等浅层特征，计算效率高但鲁棒性较差；后者能够捕捉深层语义信息，但往往需要大量标注数据进行训练。",
  },
  { type: "paragraph", level: null, text: "[1] 参考文献：张三, 李四. 文本检测综述. 计算机学报, 2024." },
];

const SAMPLE_EN: { type: SegmentType; level: number | null; text: string }[] = [
  { type: "heading", level: 1, text: "A Study on Deep Learning-based Text Generation Detection" },
  { type: "heading", level: 2, text: "Abstract" },
  {
    type: "paragraph",
    level: null,
    text:
      "With the rapid development of large-scale language models, the application of AI-generated content in academic writing has become increasingly widespread. To address the insufficient accuracy of current detection techniques, this paper proposes a detection framework that integrates semantic and statistical features. Experimental results demonstrate that the proposed method outperforms existing approaches on several public datasets.",
  },
  { type: "heading", level: 2, text: "1 Introduction" },
  {
    type: "paragraph",
    level: null,
    text:
      "In recent years, generative artificial intelligence has made breakthrough progress, and the text it produces now approaches human-level fluency and coherence. However, this also poses new challenges to academic integrity. Effectively distinguishing human-written text from machine-generated text has become an important topic of common concern.",
  },
];

function guessLanguage(filename: string, sampleText: string): Language {
  // 简单启发式：含中日韩字符判为中文。
  return /[一-鿿]/.test(sampleText) || /中文|论文|摘要/.test(filename) ? "zh" : "en";
}

function buildSegments(rawText: string, language: Language): Segment[] {
  let blocks: { type: SegmentType; level: number | null; text: string }[];
  if (rawText.trim()) {
    blocks = rawText
      .split(/\n\s*\n|\r\n\s*\r\n/)
      .map((b) => b.trim())
      .filter(Boolean)
      .map((text, i) => ({
        type: (i === 0 ? "heading" : "paragraph") as SegmentType,
        level: i === 0 ? 1 : null,
        text,
      }));
  } else {
    blocks = language === "zh" ? SAMPLE_ZH : SAMPLE_EN;
  }
  return blocks.map((b, i) => ({
    seg_id: i,
    type: b.type,
    level: b.level,
    text: b.text,
    // 默认保护区：标题强保护 + 参考文献等（与后端 v0.9 行为一致，前端仅做演示性预判）。
    protected: b.type === "heading" || /^\s*\[\d+\]|参考文献|references/i.test(b.text),
    rewritten: null,
    status: "pending",
    error: null,
  }));
}

// 模拟"人性化改写"：与原文产生可见差异，便于对比视图 diff 演示。
function mockRewrite(text: string, strength: Strength, language: Language): string {
  let out = text;
  if (language === "zh") {
    const swaps: [RegExp, string][] = [
      [/随着/g, "伴随着"],
      [/快速发展/g, "迅猛发展"],
      [/日益广泛/g, "越来越普遍"],
      [/表明/g, "显示"],
      [/方法/g, "方式"],
      [/重要课题/g, "关键问题"],
    ];
    for (const [re, to] of swaps) out = out.replace(re, to);
    if (strength === "strong") out = "可以说，" + out;
  } else {
    const swaps: [RegExp, string][] = [
      [/rapid development/gi, "swift advancement"],
      [/increasingly widespread/gi, "ever more common"],
      [/demonstrate/gi, "show"],
      [/approaches/gi, "comes close to"],
      [/important topic/gi, "key issue"],
    ];
    for (const [re, to] of swaps) out = out.replace(re, to);
    if (strength === "strong") out = "Notably, " + out;
  }
  if (out === text) {
    const suffix =
      strength === "light"
        ? "（已做轻度语言润色）"
        : strength === "strong"
          ? "这一表述在语序和衔接上已作较大调整。"
          : "这一表述已按学术语气重新梳理。";
    const joiner = /[。！？.!?]$/.test(out) ? "" : "。";
    out = `${out}${joiner}${suffix}`;
  }
  return out;
}


function averageNullable(values: Array<number | null | undefined>) {
  const filtered = values.filter((value): value is number => typeof value === "number");
  if (filtered.length === 0) return null;
  return Math.round((filtered.reduce((sum, value) => sum + value, 0) / filtered.length) * 100) / 100;
}

// 演示用每段质量报告（与后端 audit_rewrite 字段对齐）。
function mockQualityReport(
  original: string,
  rewritten: string,
  candidateCount = 1,
  selectedCandidate = 1,
): NonNullable<Segment["quality_report"]> {
  const changedRatio = mockChangedRatio(original, rewritten);
  return {
    action: "pass",
    evidence_level: "demo",
    meaning_check_status: "not_checked",
    overall_score: null,
    changed_ratio: changedRatio,
    attempts: 1,
    issues: [],
    retry_hint: null,
    risk_before: null,
    risk_after: null,
    risk_delta: null,
    selected_candidate: selectedCandidate,
    candidate_count: candidateCount,
    candidate_scores: [
      {
        candidate_index: selectedCandidate,
        score: null,
        action: "pass",
        risk_before: null,
        risk_after: null,
        risk_delta: null,
        changed_ratio: changedRatio,
        issues: [],
        evidence_level: "demo",
        meaning_check_status: "not_checked",
      },
    ],
  };
}

function mockChangedRatio(original: string, rewritten: string): number {
  const left = original.trim();
  const right = rewritten.trim();
  if (!left && !right) return 0;
  const maxLength = Math.max(left.length, right.length, 1);
  let same = 0;
  for (let index = 0; index < Math.min(left.length, right.length); index += 1) {
    if (left[index] === right[index]) same += 1;
  }
  return Math.round((1 - same / maxLength) * 10000) / 10000;
}

async function delay(ms: number) {
  return new Promise((r) => setTimeout(r, ms));
}

// 镜像后端 section_context / detect_humanizer_risks 的轻量演示版（仅保持响应契约一致）。
const MOCK_SECTION_PATTERNS: [string, RegExp][] = [
  ["abstract", /摘要|abstract/i],
  ["introduction", /引言|绪论|研究背景|introduction/i],
  ["literature_review", /文献综述|相关研究|研究现状|literature/i],
  ["data", /数据来源|样本|变量说明|数据与变量|data/i],
  ["model", /模型|计量模型|实证模型|methodology/i],
  ["methods", /研究方法|方法|实验方法|材料与方法|methods/i],
  ["results", /结果|基准回归|实证结果|results/i],
  ["robustness", /稳健性|robustness/i],
  ["discussion", /讨论|discussion/i],
  ["conclusion", /结论|结语|conclusion/i],
];

function mockInferSection(headingText: string): string {
  const normalized = headingText.trim().replace(/^[第]?[一二三四五六七八九十\d]+[章节、.\s-]*/, "");
  for (const [kind, re] of MOCK_SECTION_PATTERNS) {
    if (re.test(normalized)) return kind;
  }
  return "unknown";
}

const MOCK_RISK_PATTERNS: [string, RegExp][] = [
  ["four_char_cliche", /综上所述|由此可见|毋庸置疑|不可否认|显而易见|具有重要意义|前景广阔/],
  ["explicit_connector", /^(此外|而且|并且|然而|因此|所以|从而|于是|进而|另外)[，,]/],
  ["ordered_triplet", /首先|其次|再次|最后|一方面|另一方面/],
  ["absolute_claim", /证明了|充分说明|完全证实|必然导致|毫无疑问/],
  ["vague_attribution", /专家认为|研究表明|业内普遍认为|有观点认为|一些学者指出/],
];

function mockDetectRisks(text: string): string[] {
  const hits: string[] = [];
  for (const [tag, re] of MOCK_RISK_PATTERNS) {
    if (re.test(text)) hits.push(tag);
  }
  if (hits.length === 0) hits.push("low_risk_scientific_fact");
  return Array.from(new Set(hits));
}

function buildMockDiagnostics(doc: DocumentModel): DocumentDiagnostics {
  let protectedCount = 0;
  let editableCount = 0;
  const sectionCounts: Record<string, number> = {};
  const riskCounts: Record<string, number> = {};
  const segments: SegmentDiagnostic[] = [];
  let heading = "";

  for (const seg of doc.segments) {
    if (seg.protected) protectedCount += 1;
    else editableCount += 1;
    const sectionKind = seg.type === "heading" ? "unknown" : heading ? mockInferSection(heading) : "unknown";
    if (seg.type === "heading" && seg.text.trim()) heading = seg.text.trim();
    const risks = mockDetectRisks(seg.text);
    sectionCounts[sectionKind] = (sectionCounts[sectionKind] ?? 0) + 1;
    for (const tag of risks) riskCounts[tag] = (riskCounts[tag] ?? 0) + 1;
    segments.push({
      seg_id: seg.seg_id,
      type: seg.type,
      protected: seg.protected,
      section_kind: sectionKind,
      risk_tags: risks,
      preview: seg.text.slice(0, 120),
    });
  }

  const highRiskHits = Object.entries(riskCounts)
    .filter(([tag]) => tag !== "low_risk_scientific_fact")
    .reduce((sum, [, count]) => sum + count, 0);
  let recommendedStrength: Strength = highRiskHits >= 3 ? "strong" : "standard";
  if (editableCount <= 2) recommendedStrength = "standard";

  const warnings: string[] = [];
  if (editableCount === 0) warnings.push("全部段落已被保护，本次不会调用改写服务。");
  if ((sectionCounts["unknown"] ?? 0) > Math.max(1, Math.floor(doc.segments.length / 2))) {
    warnings.push("多数段落无法识别章节，建议检查标题结构或手动选择保守强度。");
  }

  return {
    doc_id: doc.doc_id,
    filename: doc.filename,
    segment_count: doc.segments.length,
    protected_count: protectedCount,
    editable_count: editableCount,
    section_counts: sectionCounts,
    risk_counts: riskCounts,
    recommended_strength: recommendedStrength,
    recommended_preset: "scientific_paper",
    warnings,
    segments,
  };
}

// 镜像后端 build_document_quality_summary 的响应契约（演示用，值可能略有差异）。
function buildMockSummary(doc: DocumentModel): DocumentQualitySummary {
  const reports = doc.segments
    .map((s) => s.quality_report)
    .filter((r): r is NonNullable<Segment["quality_report"]> => Boolean(r));
  const ratios = reports.map((r) => r.changed_ratio);
  const riskBeforeValues = reports.map((r) => r.risk_before);
  const riskAfterValues = reports.map((r) => r.risk_after);
  const riskDeltaValues = reports.map((r) => r.risk_delta);
  const issueCounts = new Map<string, number>();
  for (const r of reports) {
    for (const issue of r.issues) issueCounts.set(issue, (issueCounts.get(issue) ?? 0) + 1);
  }
  const issues = Array.from(issueCounts.entries())
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .slice(0, 10)
    .map(([issue]) => issue);
  return {
    doc_id: doc.doc_id,
    filename: doc.filename,
    total: doc.segments.length,
    done: doc.segments.filter((s) => s.status === "done").length,
    protected: doc.segments.filter((s) => s.protected || s.status === "skipped").length,
    failed: doc.segments.filter((s) => s.status === "failed").length,
    accepted: doc.segments.filter((s) => s.accepted === true).length,
    rejected: doc.segments.filter((s) => s.accepted === false).length,
    review: reports.filter((r) => ["review", "retry", "fail"].includes(r.action)).length,
    average_changed_ratio:
      ratios.length > 0
        ? Math.round((ratios.reduce((a, b) => a + b, 0) / ratios.length) * 10000) / 10000
        : 0,
    average_risk_before: averageNullable(riskBeforeValues),
    average_risk_after: averageNullable(riskAfterValues),
    average_risk_delta: averageNullable(riskDeltaValues),
    evidence_counts: reports.reduce<Partial<Record<NonNullable<Segment["quality_report"]>["evidence_level"], number>>>(
      (counts, report) => {
        counts[report.evidence_level] = (counts[report.evidence_level] ?? 0) + 1;
        return counts;
      },
      {},
    ),
    meaning_review_count: reports.filter((r) => r.meaning_check_status === "needs_review").length,
    multi_candidate_segments: reports.filter((r) => (r.candidate_count ?? 1) > 1).length,
    issues,
    rewrite_meta: (doc.meta?.rewrite as unknown as Record<string, unknown>) ?? {},
  };
}

function mockSegmentAction(seg: Segment): SegmentEvaluation["action"] {
  if (seg.protected || seg.status === "skipped") return "protected";
  if (seg.status === "failed") return "failed";
  if (seg.status === "done" && !(seg.rewritten ?? "").trim()) return "review";
  const report = seg.quality_report;
  if (report && typeof report.risk_delta === "number" && report.risk_delta < 0) return "retry";
  if (report) {
    if (report.action === "retry" || report.action === "fail") return "retry";
    if (report.action === "review") return "review";
  }
  if (seg.status !== "done") return "review";
  return "ok";
}

function mockSegmentReasons(seg: Segment, action: SegmentEvaluation["action"]): string[] {
  const report = seg.quality_report;
  if (action === "protected") return ["保护段落，保持与原文一致，不参与改写或重试。"];
  if (action === "failed") {
    const reasons = ["改写失败，需要重新生成。"];
    if (seg.error) reasons.push(seg.error);
    return reasons;
  }
  const reasons: string[] = [];
  if (seg.status === "done" && !(seg.rewritten ?? "").trim()) {
    reasons.push("已处理但没有改写结果，建议复核。");
  }
  if (report) {
    if (
      typeof report.risk_delta === "number" &&
      report.risk_delta < 0 &&
      typeof report.risk_before === "number" &&
      typeof report.risk_after === "number"
    ) {
      reasons.push(
        `表达模式提示未下降（原文 ${Math.round(report.risk_before)}，改写后 ${Math.round(report.risk_after)}）。`,
      );
    }
    for (const issue of report.issues) {
      if (issue && !reasons.includes(issue)) reasons.push(issue);
    }
  }
  return Array.from(new Set(reasons));
}

function buildMockEvaluation(doc: DocumentModel): DocumentEvaluation {
  const segments: SegmentEvaluation[] = doc.segments.map((seg) => {
    const action = mockSegmentAction(seg);
    const report = seg.quality_report ?? null;
    return {
      seg_id: seg.seg_id,
      type: seg.type,
      protected: Boolean(seg.protected),
      status: seg.status,
      accepted: seg.accepted ?? null,
      evidence_level: report?.evidence_level ?? null,
      meaning_check_status: report?.meaning_check_status ?? "not_checked",
      risk_before: null,
      risk_after: null,
      risk_delta: null,
      changed_ratio: report?.changed_ratio ?? null,
      action,
      reasons: mockSegmentReasons(seg, action),
      sentence_risks_before: [],
      sentence_risks_after: [],
    };
  });

  const isAssessed = (item: SegmentEvaluation) =>
    item.action !== "protected" && item.action !== "failed";

  return {
    doc_id: doc.doc_id,
    filename: doc.filename,
    total: segments.length,
    evaluated: segments.filter((item) => isAssessed(item) && item.risk_after !== null).length,
    protected: segments.filter((item) => item.action === "protected").length,
    failed: segments.filter((item) => item.action === "failed").length,
    risk_not_reduced: segments.filter(
      (item) => isAssessed(item) && typeof item.risk_delta === "number" && item.risk_delta < 0,
    ).length,
    average_risk_before: averageNullable(segments.map((item) => item.risk_before)),
    average_risk_after: averageNullable(segments.map((item) => item.risk_after)),
    average_risk_delta: averageNullable(segments.map((item) => item.risk_delta)),
    evidence_counts: segments.reduce<Partial<Record<NonNullable<SegmentEvaluation["evidence_level"]>, number>>>(
      (counts, item) => {
        if (item.evidence_level !== null) {
          counts[item.evidence_level] = (counts[item.evidence_level] ?? 0) + 1;
        }
        return counts;
      },
      {},
    ),
    meaning_review_count: segments.filter(
      (item) => item.meaning_check_status === "needs_review",
    ).length,
    segments,
    disclaimer: "演示数据，不提供质量结论。",
  };
}

export interface MockApiClientOptions {
  now?: () => number;
  agentRuntimeEnabled?: boolean;
}

export class MockApiClient implements ApiClient {
  private readonly now: () => number;

  constructor(options: MockApiClientOptions = {}) {
    this.now = options.now ?? Date.now;
    runtimeSettings = {
      ...runtimeSettings,
      agent_runtime_enabled:
        options.agentRuntimeEnabled ??
        String((import.meta as { env?: { VITE_AGENT_RUNTIME_ENABLED?: string } }).env?.VITE_AGENT_RUNTIME_ENABLED ?? "") ===
          "true",
    };
  }

  private cleanupExpired(): void {
    cleanupExpiredMockState(this.now());
  }

  private nowIso(): string {
    return new Date(this.now()).toISOString();
  }

  async getSettings(): Promise<RuntimeSettings> {
    this.cleanupExpired();
    return { ...runtimeSettings };
  }

  async updateSettings(settings: RuntimeSettingsUpdate): Promise<RuntimeSettings> {
    this.cleanupExpired();
    // Mirror backend key resolution: an explicit clear wins, then a freshly
    // submitted key, otherwise keep the previously configured state.
    const keyConfigured = settings.clear_rewrite_api_key
      ? false
      : Boolean(settings.rewrite_api_key?.trim()) || runtimeSettings.rewrite_api_key_configured;
    runtimeSettings = {
      rewrite_provider: settings.rewrite_provider,
      rewrite_api_base_url: settings.rewrite_api_base_url,
      rewrite_api_key_configured: keyConfigured,
      rewrite_model: settings.rewrite_model?.trim() || runtimeSettings.rewrite_model,
      rewrite_quality_check: settings.rewrite_quality_check,
      agent_runtime_enabled: runtimeSettings.agent_runtime_enabled,
      agent_planner: runtimeSettings.agent_planner,
      agent_planner_model: runtimeSettings.agent_planner_model,
      agent_planner_api_key_configured: runtimeSettings.agent_planner_api_key_configured,
    };
    await delay(120);
    return { ...runtimeSettings };
  }

  async testConnection(settings: RuntimeSettingsTest): Promise<RuntimeSettingsTestResult> {
    this.cleanupExpired();
    await delay(120);
    const provider = settings.rewrite_provider ?? runtimeSettings.rewrite_provider;
    if (provider === "mock") {
      return { ok: true, provider: "mock", message: "Mock 演示模式无需外部连接，可直接使用。" };
    }
    const baseUrl = (settings.rewrite_api_base_url ?? runtimeSettings.rewrite_api_base_url).trim();
    const hasKey =
      Boolean(settings.rewrite_api_key?.trim()) || runtimeSettings.rewrite_api_key_configured;
    if (!baseUrl) {
      return { ok: false, provider: "provider_a", error_code: "missing_base_url", message: "请先填写 API Base URL。" };
    }
    if (!hasKey) {
      return { ok: false, provider: "provider_a", error_code: "missing_api_key", message: "请先填写 API Key。" };
    }
    // 内置 Mock 不发起真实网络请求，仅做字段校验提示。
    return {
      ok: false,
      provider: "provider_a",
      error_code: "mock_no_network",
      message: "当前为前端内置 Mock，无法真正发起请求；请用 ./start.sh 连接本地后端后再测试。",
    };
  }

  async upload(file: File): Promise<UploadResponse> {
    this.cleanupExpired();
    let rawText = "";
    if (/\.txt$/i.test(file.name)) {
      rawText = await file.text();
    }
    const language = guessLanguage(file.name, rawText);
    const segments = buildSegments(rawText, language);
    const doc: DocumentModel = {
      doc_id: uuid(),
      filename: file.name,
      language,
      segments,
      placeholders: [],
    };
    docs.set(doc.doc_id, doc);
    const uploadedAt = this.nowIso();
    recordMockUpload(doc, uploadedAt);
    await delay(300);
    return {
      doc_id: doc.doc_id,
      filename: doc.filename,
      language_guess: language,
      segment_count: segments.length,
      uploaded_at: uploadedAt,
      expires_at: expiresAtIso(uploadedAt),
      retention_hours: MOCK_RETENTION_HOURS,
    };
  }

  async rewrite(req: RewriteRequest): Promise<RewriteResponse> {
    this.cleanupExpired();
    const doc = docs.get(req.doc_id);
    if (!doc) throw new Error("文档不存在");
    ensureMockDocumentIdle(req.doc_id);
    doc.language = req.language;
    doc.meta = {
      ...(doc.meta ?? {}),
      rewrite: mockRewriteMeta(
        req.language,
        req.strength,
        req.preset ?? "scientific_paper",
        req.protected_terms ?? [],
        req.style_profile ?? "academic_natural",
        req.change_density ?? "balanced",
        Boolean(req.style_sample && req.style_sample.trim()),
      ),
    };
    setMockHistoryStatus(doc.doc_id, "processing", this.nowIso());
    // 镜像后端 rewrite_plan.prepare_rewrite_run：标题强制保护；保护段清理
    // rewritten/accepted/error；普通段在新一轮 rewrite 前清掉旧 accepted 决策。
    const protectedSet = new Set(req.protected_seg_ids);
    for (const seg of doc.segments) {
      const shouldProtect = seg.type === "heading" || protectedSet.has(seg.seg_id) || seg.protected;
      if (shouldProtect) {
        markMockSkippedSegment(seg);
      } else {
        prepareMockRewriteSegment(seg);
      }
    }
    const task: MockTask = {
      task_id: uuid(),
      doc_id: doc.doc_id,
      total: doc.segments.length,
      processed: 0,
      status: "processing",
    };
    tasks.set(task.task_id, task);

    // 后台模拟逐段处理（含一段失败用于演示"单段失败隔离"）。
    void (async () => {
      for (const seg of doc.segments) {
        await delay(280);
        if (!mockDocumentStillExists(doc)) {
          task.status = "failed";
          task.error = "文档已删除";
          return;
        }
        if (seg.protected || seg.status === "skipped") {
          markMockSkippedSegment(seg);
        } else if (seg.seg_id === 999) {
          markMockRewriteFailed(seg, "模拟的第三方 API 超时");
        } else {
          markMockRewriteDone(seg, mockRewrite(seg.text, req.strength, req.language));
          seg.quality_report = mockQualityReport(seg.text, seg.rewritten ?? seg.text);
        }
        task.processed += 1;
      }
      task.status = "completed";
      // 用量与历史状态在任务终态时记账（镜像后端 record_provider_call /
      // record_task_status；仅计数与字符估算，无原文）。
      recordMockProviderCalls(doc);
      setMockHistoryStatus(doc.doc_id, "completed", this.nowIso());
    })();

    return { task_id: task.task_id };
  }

  async getTask(taskId: string): Promise<TaskStatusResponse> {
    this.cleanupExpired();
    const task = tasks.get(taskId);
    if (!task) throw new Error("任务不存在");
    const doc = docs.get(task.doc_id);
    return {
      status: task.status,
      processed: task.processed,
      total: task.total,
      error: task.error,
      segments_preview: doc?.segments.slice(0, 3),
    };
  }

  async getActiveTask(docId: string): Promise<ActiveTaskResponse> {
    this.cleanupExpired();
    if (!docs.has(docId)) throw new Error("文档不存在");
    return { active_task_id: activeMockTaskForDocument(docId)?.task_id ?? activeMockAgentRunForDocument(docId)?.run.run_id ?? null };
  }

  async getResult(docId: string): Promise<DocumentModel> {
    this.cleanupExpired();
    const doc = docs.get(docId);
    if (!doc) throw new Error("文档不存在");
    return JSON.parse(JSON.stringify(doc));
  }

  async getDiagnostics(docId: string): Promise<DocumentDiagnostics> {
    this.cleanupExpired();
    const doc = docs.get(docId);
    if (!doc) throw new Error("文档不存在");
    await delay(120);
    return buildMockDiagnostics(doc);
  }

  async getSummary(docId: string): Promise<DocumentQualitySummary> {
    this.cleanupExpired();
    const doc = docs.get(docId);
    if (!doc) throw new Error("文档不存在");
    await delay(120);
    return buildMockSummary(doc);
  }

  async getEvaluation(docId: string): Promise<DocumentEvaluation> {
    this.cleanupExpired();
    const doc = docs.get(docId);
    if (!doc) throw new Error("文档不存在");
    await delay(120);
    return buildMockEvaluation(doc);
  }

  async getHistory(): Promise<HistoryResponse> {
    this.cleanupExpired();
    // 最近优先（与后端一致），上限 20 条。
    return { items: Array.from(mockHistory.values()).reverse() };
  }

  async getUsage(): Promise<UsageSnapshot> {
    this.cleanupExpired();
    return {
      ...mockUsage,
      estimated_input_words: estimateWords(mockUsage.input_chars),
    };
  }

  async exportPackage(docId: string): Promise<Blob> {
    this.cleanupExpired();
    const doc = docs.get(docId);
    if (!doc) throw new Error("文档不存在");
    ensureMockDocumentIdle(docId);
    // Mock 导出为说明性文本（真实环境由后端打包 docx/txt/quality_report.md/decisions.json）。
    const summary = buildMockSummary(doc);
    const lines = doc.segments.map(exportPreviewText);
    const content =
      "（Mock 复核包 · 真实环境由后端生成 .zip：docx/txt/quality_report.md/decisions.json）\n\n" +
      `已接受 ${summary.accepted} · 已拒绝 ${summary.rejected} · 需复核 ${summary.review} · 失败 ${summary.failed}\n\n` +
      lines.join("\n\n");
    return new Blob([content], { type: "text/plain;charset=utf-8" });
  }

  async deleteDocument(docId: string): Promise<DeleteDocumentResponse> {
    this.cleanupExpired();
    if (!docs.has(docId)) throw new Error("文档不存在");
    ensureMockDocumentIdle(docId);
    const existed = docs.has(docId);
    const tasksDeleted = deleteMockDocumentState(docId);
    await delay(120);
    if (!existed) throw new Error("文档不存在");
    return { deleted: true, doc_id: docId, tasks_deleted: tasksDeleted };
  }

  async updateSegment(
    docId: string,
    segId: number,
    body: { rewritten: string; accepted: boolean },
  ): Promise<SegmentUpdateResponse> {
    this.cleanupExpired();
    const doc = docs.get(docId);
    if (!doc) throw new Error("文档不存在");
    const seg = doc.segments.find((s) => s.seg_id === segId);
    if (!seg) throw new Error("段落不存在");
    ensureMockDocumentIdle(docId);
    // 与后端契约一致：保护/skipped 段不可手动改写（后端返回 409）。
    if (isLockedProtectedSegment(seg)) throw new Error("请求失败 409: 保护段不可手动改写");
    // 拒绝不再把段置为 skipped（skipped 在 UI 中代表保护区）；接受/拒绝后均为 done。
    const previousRewritten = seg.rewritten;
    const nextRewritten = body.accepted ? stripLegacyMockPrefix(body.rewritten) : seg.text;
    seg.rewritten = nextRewritten;
    if (nextRewritten !== previousRewritten) {
      seg.quality_report = null;
    }
    seg.status = "done";
    seg.accepted = body.accepted;
    seg.error = null;
    return { segment: JSON.parse(JSON.stringify(seg)) };
  }

  async retrySegment(
    docId: string,
    segId: number,
    body: {
      language: Language;
      strength: Strength;
      preset?: RewritePreset;
      protected_terms?: string[];
      style_profile?: StyleProfile;
      change_density?: ChangeDensity;
      style_sample?: string | null;
    },
  ): Promise<RewriteResponse> {
    this.cleanupExpired();
    const doc = docs.get(docId);
    if (!doc) throw new Error("文档不存在");
    ensureMockDocumentIdle(docId);
    const seg = doc.segments.find((s) => s.seg_id === segId);
    if (!seg) throw new Error("段落不存在");
    // 镜像后端 retry meta evidence：省略 preset/terms 时沿用上次 rewrite meta；
    // 同时沿用上次风格 profile/density；raw 样例不复用，本次 retry configured=false。
    const previousRewrite = doc.meta?.rewrite;
    const previousStyle = previousMockStyle(previousRewrite);
    doc.meta = {
      ...(doc.meta ?? {}),
      rewrite: mockRewriteMeta(
        body.language,
        body.strength,
        body.preset ?? previousRewrite?.preset ?? "scientific_paper",
        body.protected_terms ?? previousRewrite?.protected_terms ?? [],
        // Explicit style overrides; omitted inherits last run (mirrors backend
        // _resolve_retry_controls). Raw style_sample is never reused cross-page,
        // so configured reflects only this call's sample (normally false).
        body.style_profile ?? previousStyle.styleProfile,
        body.change_density ?? previousStyle.changeDensity,
        Boolean(body.style_sample && body.style_sample.trim()),
      ),
    };

    const locked = isLockedProtectedSegment(seg);
    if (locked) markMockSkippedSegment(seg);
    else prepareMockRewriteSegment(seg);

    const taskId = `mock-retry-${uuid()}`;
    const task: MockTask = {
      task_id: taskId,
      doc_id: docId,
      total: 1,
      processed: 0,
      status: "processing",
    };
    tasks.set(taskId, task);
    mockUsage.rewrite_tasks_started += 1;
    setMockHistoryStatus(docId, "processing", this.nowIso());

    void (async () => {
      await delay(280);
      if (!mockDocumentStillExists(doc)) {
        task.status = "failed";
        task.error = "文档已删除";
        return;
      }
      if (!locked) {
        markMockRewriteDone(seg, mockRewrite(seg.text, body.strength, body.language));
        seg.quality_report = mockQualityReport(seg.text, seg.rewritten ?? seg.text);
        mockUsage.provider_calls += 1;
        mockUsage.input_chars += (seg.text ?? "").length;
        mockUsage.output_chars += (seg.rewritten ?? seg.text ?? "").length;
      }
      task.processed = 1;
      task.status = "completed";
      setMockHistoryStatus(docId, "completed", this.nowIso());
    })();

    return { task_id: taskId };
  }

  async acceptAllSegments(docId: string): Promise<BulkAcceptResponse> {
    this.cleanupExpired();
    const doc = docs.get(docId);
    if (!doc) throw new Error("文档不存在");
    ensureMockDocumentIdle(docId);
    let updated = 0;
    for (const seg of doc.segments) {
      // 与后端一致（共享规则）：跳过保护/未完成/已接受段，不覆盖用户的显式拒绝。
      if (!canBulkAcceptSegment(seg)) continue;
      seg.rewritten = stripLegacyMockPrefix(seg.rewritten ?? seg.text);
      seg.accepted = true;
      updated += 1;
    }
    await delay(120);
    return { updated, segments: JSON.parse(JSON.stringify(doc.segments)) };
  }

  async bulkUpdateSegments(
    docId: string,
    body: { action: "accept" | "reject"; seg_ids: number[] },
  ): Promise<BulkSegmentActionResponse> {
    this.cleanupExpired();
    const doc = docs.get(docId);
    if (!doc) throw new Error("文档不存在");
    ensureMockDocumentIdle(docId);
    let updated = 0;
    const skipped: { seg_id: number; reason: string }[] = [];
    for (const segId of body.seg_ids) {
      const seg = doc.segments.find((s) => s.seg_id === segId);
      if (!seg) {
        skipped.push({ seg_id: segId, reason: "not_found" });
        continue;
      }
      // 与后端 bulk_update_document_segments 语义一致：保护段不可改动；
      // 接受仅对复核就绪段生效。
      if (isLockedProtectedSegment(seg)) {
        skipped.push({ seg_id: segId, reason: "protected" });
        continue;
      }
      if (body.action === "accept") {
        if (!canBulkAcceptSegment(seg)) {
          skipped.push({ seg_id: segId, reason: "not_accept_ready" });
          continue;
        }
        seg.rewritten = stripLegacyMockPrefix(seg.rewritten ?? seg.text);
        seg.status = "done";
        seg.accepted = true;
        seg.error = null;
      } else {
        seg.rewritten = seg.text;
        seg.status = "done";
        seg.accepted = false;
        seg.error = null;
      }
      updated += 1;
    }
    await delay(120);
    return { updated, skipped, segments: JSON.parse(JSON.stringify(doc.segments)) };
  }

  async retrySegmentsBatch(
    docId: string,
    body: {
      seg_ids: number[];
      language: Language;
      strength: Strength;
      preset: RewritePreset;
      protected_terms: string[];
      style_profile?: StyleProfile;
      change_density?: ChangeDensity;
      style_sample?: string | null;
    },
  ): Promise<RewriteResponse> {
    this.cleanupExpired();
    const doc = docs.get(docId);
    if (!doc) throw new Error("文档不存在");
    // 与真实后端 _valid_unique_segment_ids() 对齐：先按现有段落过滤未知 ID，
    // 再保留请求首次出现顺序去重；没有有效段落时抛错（后端为 400）。
    const existingSegIds = new Set(doc.segments.map((seg) => seg.seg_id));
    const validUniqueSegIds = Array.from(new Set(body.seg_ids)).filter((segId) =>
      existingSegIds.has(segId),
    );
    if (validUniqueSegIds.length === 0) {
      throw new Error("没有有效段落可重试");
    }
    ensureMockDocumentIdle(docId);
    // 镜像后端 retry meta：批量重试后同样更新 doc.meta.rewrite，并沿用上次风格
    // profile/density；raw 样例不复用，本次 retry configured=false。
    const previousRewrite = doc.meta?.rewrite;
    const previousStyle = previousMockStyle(previousRewrite);
    doc.meta = {
      ...(doc.meta ?? {}),
      rewrite: mockRewriteMeta(
        body.language,
        body.strength,
        body.preset,
        body.protected_terms,
        // Explicit style overrides; omitted inherits last run. Raw style_sample
        // is never reused cross-page (configured reflects only this call).
        body.style_profile ?? previousStyle.styleProfile,
        body.change_density ?? previousStyle.changeDensity,
        Boolean(body.style_sample && body.style_sample.trim()),
      ),
    };

    const targets = validUniqueSegIds
      .map((segId) => doc.segments.find((segment) => segment.seg_id === segId))
      .filter((segment): segment is Segment => Boolean(segment));
    for (const seg of targets) {
      if (isLockedProtectedSegment(seg)) markMockSkippedSegment(seg);
      else prepareMockRewriteSegment(seg);
    }

    const taskId = `mock-retry-batch-${uuid()}`;
    const task: MockTask = {
      task_id: taskId,
      doc_id: docId,
      total: validUniqueSegIds.length,
      processed: 0,
      status: "processing",
    };
    tasks.set(taskId, task);
    mockUsage.rewrite_tasks_started += 1;
    setMockHistoryStatus(docId, "processing", this.nowIso());

    void (async () => {
      await delay(280);
      if (!mockDocumentStillExists(doc)) {
        task.status = "failed";
        task.error = "文档已删除";
        return;
      }
      for (const seg of targets) {
        if (!isLockedProtectedSegment(seg)) {
          markMockRewriteDone(seg, mockRewrite(seg.text, body.strength, body.language));
          seg.quality_report = mockQualityReport(seg.text, seg.rewritten ?? seg.text);
          mockUsage.provider_calls += 1;
          mockUsage.input_chars += (seg.text ?? "").length;
          mockUsage.output_chars += (seg.rewritten ?? seg.text ?? "").length;
        }
        task.processed += 1;
      }
      task.status = "completed";
      setMockHistoryStatus(docId, "completed", this.nowIso());
    })();

    return { task_id: taskId };
  }

  async exportDoc(docId: string): Promise<Blob> {
    this.cleanupExpired();
    const doc = docs.get(docId);
    if (!doc) throw new Error("文档不存在");
    ensureMockDocumentIdle(docId);
    // Mock 导出为纯文本（真实 .docx 重建由后端 python-docx 完成）。
    // 导出文本选择与后端 export_text 一致（共享规则 exportPreviewText）。
    const lines = doc.segments.map(exportPreviewText);
    const content = `（Mock 导出 · 真实环境由后端生成保留排版的 .docx）\n\n${lines.join("\n\n")}`;
    return new Blob([content], { type: "text/plain;charset=utf-8" });
  }

  async createAgentRun(req: AgentRunCreateRequest): Promise<AgentRunResponse> {
    this.cleanupExpired();
    if (!runtimeSettings.agent_runtime_enabled) {
      throw new Error("Agent runtime is disabled.");
    }
    const doc = docs.get(req.doc_id);
    if (!doc) throw new Error("文档不存在");
    ensureMockDocumentIdle(req.doc_id);
    const runId = uuid();
    const now = this.nowIso();
    const events: AgentEvent[] = [
      mockPublicEvent(runId, 1, "run.created", "Run created."),
      mockPublicEvent(runId, 2, "plan.proposed", "Plan proposed."),
      mockPublicEvent(runId, 3, "tool.completed", "已运行本地启发式检查（演示）", {
        tool_name: "quality.evaluate",
        status: "succeeded",
      }),
      mockPublicEvent(runId, 4, "checkpoint.requested", "Human checkpoint requested.", {
        checkpoint_id: "final-review",
        kind: "final_review",
        reason: "请确认是否进入人工复核。",
        allowed_resolutions: ["enter_manual_review", "keep_original"],
      }),
    ];
    const run: AgentRunResponse = {
      run_id: runId,
      doc_id: req.doc_id,
      goal: req.goal,
      status: "awaiting_human",
      constraints: {
        language: req.language,
        strength: req.strength,
        style_sample_configured: Boolean(req.style_sample && req.style_sample.trim()),
      },
      budget: {
        max_steps: 40,
        max_planner_calls: 20,
        max_replans: 5,
        max_no_progress: 3,
        max_wall_seconds: 900,
        max_provider_calls: 8,
      },
      usage: {
        steps: 4,
        planner_calls: 1,
        replans: 0,
        provider_calls: 0,
        consecutive_no_progress: 0,
        elapsed_seconds: 1,
      },
      planner: "deterministic",
      last_sequence: 4,
      open_checkpoint: {
        checkpoint_id: "final-review",
        kind: "final_review",
        reason: "请确认是否进入人工复核。",
        allowed_resolutions: ["enter_manual_review", "keep_original"],
      },
      created_at: now,
      updated_at: now,
    };
    mockAgentRuns.set(runId, { run, events });
    return { ...run, open_checkpoint: run.open_checkpoint ? { ...run.open_checkpoint } : null };
  }

  async getAgentRun(runId: string): Promise<AgentRunResponse> {
    this.cleanupExpired();
    const item = mockAgentRuns.get(runId);
    if (!item) throw new Error("Agent run not found.");
    return {
      ...item.run,
      open_checkpoint: item.run.open_checkpoint ? { ...item.run.open_checkpoint } : null,
    };
  }

  async getAgentEvents(runId: string, after = 0): Promise<AgentEventPage> {
    this.cleanupExpired();
    const item = mockAgentRuns.get(runId);
    if (!item) throw new Error("Agent run not found.");
    const events = item.events.filter((event) => event.sequence > after);
    return { events, next_cursor: events.length ? events[events.length - 1].sequence : after };
  }

  async pauseAgentRun(runId: string): Promise<AgentRunResponse> {
    return this._setMockAgentStatus(runId, "paused");
  }

  async resumeAgentRun(runId: string): Promise<AgentRunResponse> {
    return this._setMockAgentStatus(runId, "planning");
  }

  async cancelAgentRun(runId: string): Promise<AgentRunResponse> {
    return this._setMockAgentStatus(runId, "cancelled");
  }

  async resolveAgentCheckpoint(
    runId: string,
    checkpointId: string,
    resolution: string,
  ): Promise<AgentRunResponse> {
    this.cleanupExpired();
    const item = mockAgentRuns.get(runId);
    if (!item) throw new Error("Agent run not found.");
    if (item.run.open_checkpoint?.checkpoint_id !== checkpointId) {
      throw new Error("checkpoint identity is invalid");
    }
    if (!item.run.open_checkpoint.allowed_resolutions.includes(resolution)) {
      throw new Error("checkpoint resolution is not allowed");
    }
    const nextStatus: AgentRunStatus =
      resolution === "keep_original" || resolution === "enter_manual_review" || resolution === "end_run_for_manual_review"
        ? "completed"
        : "planning";
    if (nextStatus === "completed" && resolution !== "keep_original") {
      this._applyDemoRewrite(item.run.doc_id, item.run.constraints);
    }
    item.events.push(
      mockPublicEvent(runId, item.events.length + 1, "checkpoint.resolved", "Human checkpoint resolved.", {
        checkpoint_id: checkpointId,
        resolution,
      }),
    );
    item.run = {
      ...item.run,
      status: nextStatus,
      last_sequence: item.events.length,
      open_checkpoint: null,
      terminal_reason: nextStatus === "completed" ? "manual_review_handoff" : null,
    };
    return this.getAgentRun(runId);
  }

  private _applyDemoRewrite(docId: string, constraints: Record<string, unknown>): void {
    const doc = docs.get(docId);
    if (!doc) return;
    const language = (constraints.language === "en" ? "en" : "zh") as Language;
    const strength = (
      constraints.strength === "light" || constraints.strength === "strong" ? constraints.strength : "standard"
    ) as Strength;
    for (const seg of doc.segments) {
      if (!isLockedProtectedSegment(seg)) {
        markMockRewriteDone(seg, mockRewrite(seg.text, strength, language));
      }
    }
  }

  private async _setMockAgentStatus(runId: string, status: AgentRunStatus): Promise<AgentRunResponse> {
    this.cleanupExpired();
    const item = mockAgentRuns.get(runId);
    if (!item) throw new Error("Agent run not found.");
    item.run = { ...item.run, status };
    return this.getAgentRun(runId);
  }
}

function mockPublicEvent(
  runId: string,
  sequence: number,
  eventType: string,
  summary: string,
  payload: Record<string, unknown> = {},
): AgentEvent {
  return {
    schema_version: "1",
    run_id: runId,
    sequence,
    step_id: `mock-${sequence}`,
    event_type: eventType,
    created_at: new Date().toISOString(),
    summary,
    payload,
    evidence_refs: ["mock-evidence"],
    redaction_status: "clean",
  };
}
