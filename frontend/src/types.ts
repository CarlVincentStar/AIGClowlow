// 与 PRD 4.3 数据模型 / 4.5 接口契约严格对应的类型定义。
// 任何接口变更须先更新 PRD（4.3/4.4/4.5）再改这里。

export type Language = "zh" | "en";

// PRD 2.2 三档改写强度。对外文案为"语言润色/表达优化/改写"，绝不出现"保证通过检测"。
export type Strength = "light" | "standard" | "strong";

export type SegmentType = "heading" | "paragraph" | "table_cell" | "caption";

// v1.3 场景预设：科研论文 / 学位论文 / 文献综述·人文社科 / 通用学术报告。
// 仅影响改写策略语域，不承诺任何检测系统结果。
export type RewritePreset =
  | "scientific_paper"
  | "thesis_chapter"
  | "literature_review"
  | "general_academic";

// v1.7 表达风格控制：风格 profile + 改写密度 + 可选自定义风格样例。
// 仅影响表达语域与句式密度，绝不承诺任何检测系统结果。
export type StyleProfile =
  | "academic_natural"
  | "academic_concise"
  | "supervisor_revision"
  | "journal_polish"
  | "custom";

export type ChangeDensity = "conservative" | "balanced" | "assertive";

export type SegmentStatus = "pending" | "done" | "failed" | "skipped";

export type EvidenceLevel =
  | "demo"
  | "local_heuristic"
  | "provider_review"
  | "external_detector";

export type MeaningCheckStatus = "not_checked" | "needs_review" | "passed" | "failed";

// 每段质量报告（v0.4）：说明是否发生有效改写、变化率、质量分、尝试次数与需复核问题。
// 用于辅助写作者复核，绝不承诺任何检测系统结果。
export interface QualityReport {
  action: "pass" | "retry" | "fail" | "review";
  evidence_level: EvidenceLevel;
  meaning_check_status: MeaningCheckStatus;
  overall_score: number | null;
  changed_ratio: number;
  attempts: number;
  issues: string[];
  retry_hint: string | null;
  // 本地 humanizer 信号与多候选证据（均为可选，低调展示）。
  // 仅表示表达模式提示变化，不构成质量结论。
  risk_before?: number | null;
  risk_after?: number | null;
  risk_delta?: number | null;
  selected_candidate?: number | null;
  candidate_count?: number | null;
  candidate_scores?: Array<Record<string, unknown>>;
}

export interface Segment {
  seg_id: number;
  type: SegmentType;
  level: number | null; // 标题层级，正文为 null
  text: string; // 原始文本
  protected: boolean; // 是否保护区（不改写）
  source_ref?: string | null; // 源 DOCX 段落/单元格定位，用于导出回填
  rewritten: string | null; // 改写后文本，未处理为 null
  status: SegmentStatus;
  error: string | null;
  quality_report?: QualityReport | null; // 每段质量报告（v0.4）
  accepted?: boolean | null; // 用户是否已接受该段改写（后端持久化）
}

// POST /api/segments/{doc_id}/accept-all 响应
export interface BulkAcceptResponse {
  updated: number;
  segments: Segment[];
}

// POST /api/segments/{doc_id}/bulk 响应（v1.3 批量接受/拒绝）：
// 受保护/未就绪段不会被改动，列在 skipped 中并附原因。
export interface BulkSegmentActionResponse extends BulkAcceptResponse {
  skipped: { seg_id: number; reason: string }[];
}

export interface Placeholder {
  after_seg_id: number;
  kind: "image" | "table" | "equation";
  ref: string;
}

// 低调展示「策略已应用」的证据：本次改写所用 provider / 强度 / 策略 profile。
export interface RewriteMeta {
  provider: RewriteProviderMode;
  language: Language;
  strength: Strength;
  strategy_strength: string;
  prompt_profile: string;
  system_prompt_source: string;
  // v1.2 section-aware 科研策略包元信息（可选，低调展示用）。
  section_aware?: boolean;
  humanizer_profile?: string | null;
  humanizer_sources?: string[];
  // v1.2 review fix：meta 从真实 rewrite targets 聚合；混合章节单值字段为 "mixed"。
  // 空 targets 时后端保证 strategy_strength/prompt_profile/system_prompt_source
  // 回退为请求级 string（不为 null），数组字段为空，humanizer_profile 为 null。
  requested_strategy_strength?: string | null;
  prompt_profiles?: string[];
  humanizer_profiles?: string[];
  section_kinds?: string[];
  // v1.3 用户控制：场景预设与术语保护（低调展示，导出复核包亦记录）。
  preset?: RewritePreset;
  protected_terms?: string[];
  // v1.7 表达风格控制（低调展示）。后端只记录是否配置了自定义样例，
  // 绝不存储/回传 raw style_sample。
  style_profile?: StyleProfile;
  change_density?: ChangeDensity;
  style_sample_configured?: boolean;
}

export interface DocumentModel {
  doc_id: string;
  filename: string;
  language: Language;
  segments: Segment[];
  placeholders: Placeholder[];
  meta?: { rewrite?: RewriteMeta } & Record<string, unknown>;
}

// GET /api/result/{doc_id}/summary：文档级质量摘要（v1.3）。
// 仅汇总复核状态与平均变化率，绝不承诺任何检测系统结果。
export interface DocumentQualitySummary {
  doc_id: string;
  filename: string;
  total: number;
  done: number;
  protected: number;
  failed: number;
  accepted: number;
  rejected: number;
  review: number;
  average_changed_ratio: number;
  // 本地表达模式提示趋势与多候选择段数（可选，低调展示）。
  average_risk_before?: number | null;
  average_risk_after?: number | null;
  average_risk_delta?: number | null;
  evidence_counts: Partial<Record<EvidenceLevel, number>>;
  meaning_review_count: number;
  multi_candidate_segments?: number;
  issues: string[];
  rewrite_meta: Record<string, unknown>;
}

// GET /api/documents/{doc_id}/diagnostics：运行前文档诊断（v1.3）。
// 仅用于规划改写范围与强度，绝不承诺任何检测系统结果。
export interface SegmentDiagnostic {
  seg_id: number;
  type: SegmentType;
  protected: boolean;
  section_kind: string;
  risk_tags: string[];
  preview: string;
}

export interface DocumentDiagnostics {
  doc_id: string;
  filename: string;
  segment_count: number;
  protected_count: number;
  editable_count: number;
  section_counts: Record<string, number>;
  risk_counts: Record<string, number>;
  recommended_strength: Strength;
  recommended_preset: RewritePreset;
  warnings: string[];
  segments: SegmentDiagnostic[];
}

// POST /api/upload 响应
export interface UploadResponse {
  doc_id: string;
  filename: string;
  language_guess: Language;
  segment_count: number;
  uploaded_at: string;
  expires_at: string;
  retention_hours: number;
}

// POST /api/rewrite 响应
export interface RewriteResponse {
  task_id: string;
}

// DELETE /api/documents/{doc_id} 响应
export interface DeleteDocumentResponse {
  deleted: boolean;
  doc_id: string;
  tasks_deleted: number;
}

// GET /api/documents/{doc_id}/active-task 响应
export interface ActiveTaskResponse {
  active_task_id: string | null;
}

export type RewriteProviderMode = "mock" | "provider_a";

// GET/POST /api/settings 响应：API Key 只返回是否已配置，不回显明文。
export interface RuntimeSettings {
  rewrite_provider: RewriteProviderMode;
  rewrite_api_base_url: string;
  rewrite_api_key_configured: boolean;
  rewrite_model: string;
  rewrite_quality_check: boolean;
  agent_runtime_enabled: boolean;
  agent_planner: string;
  agent_planner_model: string;
  agent_planner_api_key_configured: boolean;
}

export interface RuntimeSettingsUpdate {
  rewrite_provider: RewriteProviderMode;
  rewrite_api_base_url: string;
  rewrite_api_key?: string;
  rewrite_model?: string;
  rewrite_quality_check: boolean;
  // 显式清除后端内存中已保存的 API Key（留空 rewrite_api_key 仅表示「沿用已有密钥」，
  // 只有这个布尔为 true 才会真正抹除）。
  clear_rewrite_api_key?: boolean;
}

// POST /api/settings/test：测试连接请求（字段留空则沿用已保存设置）。
export interface RuntimeSettingsTest {
  rewrite_provider?: RewriteProviderMode;
  rewrite_api_base_url?: string;
  rewrite_api_key?: string;
  rewrite_model?: string;
}

export interface RuntimeSettingsTestResult {
  ok: boolean;
  provider: RewriteProviderMode;
  message: string;
  error_code?: string | null;
}

// 任务状态：与后端 task_runner 契约严格对齐。
// queued=已入队, processing=处理中, completed=全部成功, completed_with_errors=部分段失败但任务结束, failed=任务级失败。
export type TaskStatus =
  | "queued"
  | "processing"
  | "completed"
  | "completed_with_errors"
  | "failed";

// GET /api/tasks/{task_id} 响应
export interface TaskStatusResponse {
  status: TaskStatus;
  processed: number;
  total: number;
  segments_preview?: Segment[];
  // 任务级失败（如 Provider 配置错误）时后端写入的错误说明（v1.0）。
  error?: string | null;
}

// POST /api/segments/{doc_id}/{seg_id} 响应
export interface SegmentUpdateResponse {
  segment: Segment;
}

export interface RewriteRequest {
  doc_id: string;
  language: Language;
  strength: Strength;
  protected_seg_ids: number[];
  preset?: RewritePreset;
  protected_terms?: string[];
  // v1.7 表达风格控制（可选）。style_sample 仅在 style_profile==="custom" 时有意义；
  // 后端会做指纹蒸馏，绝不回显原文。
  style_profile?: StyleProfile;
  change_density?: ChangeDensity;
  style_sample?: string | null;
}

// GET /api/result/{doc_id}/evaluation：本地评估闭环（v1.7）。
// 文档/段落/句子级表达模式提示，用于辅助人工复核与定向重试。
export interface SentenceRisk {
  index: number;
  text: string;
  risk_score: number;
  reasons: string[];
}

export interface SegmentEvaluation {
  seg_id: number;
  type: SegmentType;
  protected: boolean;
  status: SegmentStatus;
  accepted?: boolean | null;
  evidence_level: EvidenceLevel | null;
  meaning_check_status: MeaningCheckStatus;
  risk_before?: number | null;
  risk_after?: number | null;
  risk_delta?: number | null;
  changed_ratio?: number | null;
  action: "ok" | "review" | "retry" | "failed" | "protected";
  reasons: string[];
  sentence_risks_before: SentenceRisk[];
  sentence_risks_after: SentenceRisk[];
}

export interface DocumentEvaluation {
  doc_id: string;
  filename: string;
  total: number;
  evaluated: number;
  protected: number;
  failed: number;
  risk_not_reduced: number;
  average_risk_before?: number | null;
  average_risk_after?: number | null;
  average_risk_delta?: number | null;
  evidence_counts: Partial<Record<EvidenceLevel, number>>;
  meaning_review_count: number;
  segments: SegmentEvaluation[];
  disclaimer: string;
}

// GET /api/history：内存级最近任务（v1.7）。仅元数据，无原文、无密钥。
export interface HistoryItem {
  doc_id: string;
  filename: string;
  language: Language;
  segment_count: number;
  editable_count: number;
  task_status?: TaskStatus | null;
  created_at: string;
  updated_at: string;
  expires_after_hours: number;
  expires_at?: string | null;
}

export interface HistoryResponse {
  items: HistoryItem[];
}

// GET /api/usage：内存级用量估算（v1.7）。仅计数与字符估算，无原文、无密钥。
export interface UsageSnapshot {
  documents_uploaded: number;
  rewrite_tasks_started: number;
  provider_calls: number;
  candidate_calls: number;
  input_chars: number;
  output_chars: number;
  estimated_input_words: number;
}

export type AgentRunStatus =
  | "queued"
  | "planning"
  | "executing"
  | "awaiting_human"
  | "paused"
  | "completed"
  | "completed_with_errors"
  | "cancelled"
  | "failed";

export interface AgentBudget {
  max_steps: number;
  max_planner_calls: number;
  max_replans: number;
  max_no_progress: number;
  max_wall_seconds: number;
  max_provider_calls: number;
}

export interface AgentUsage {
  steps: number;
  planner_calls: number;
  replans: number;
  provider_calls: number;
  consecutive_no_progress: number;
  elapsed_seconds: number;
}

export interface AgentCheckpoint {
  checkpoint_id: string;
  kind: string;
  reason: string;
  allowed_resolutions: string[];
  resolved_as?: string | null;
}

export interface AgentRunCreateRequest extends RewriteRequest {
  goal: string;
}

export interface AgentRunResponse {
  run_id: string;
  doc_id: string;
  goal: string;
  status: AgentRunStatus;
  constraints: Record<string, unknown>;
  budget: AgentBudget;
  usage: AgentUsage;
  planner: string;
  planner_model?: string | null;
  version?: number;
  last_sequence: number;
  plan_revision?: number;
  current_step_id?: string | null;
  open_checkpoint?: AgentCheckpoint | null;
  terminal_reason?: string | null;
  pause_requested?: boolean;
  cancel_requested?: boolean;
  created_at?: string;
  updated_at?: string;
}

export interface AgentEvent {
  schema_version: "1";
  run_id: string;
  sequence: number;
  step_id: string;
  event_type: string;
  created_at: string;
  summary: string;
  payload: Record<string, unknown>;
  evidence_refs: string[];
  redaction_status: "clean" | "redacted";
}

export interface AgentEventPage {
  events: AgentEvent[];
  next_cursor: number;
}

export interface AgentRunView {
  runId: string;
  status: AgentRunStatus;
  lastSequence: number;
  events: AgentEvent[];
}

export type ExecutionRef = { kind: "agent"; id: string } | { kind: "legacy"; id: string };

