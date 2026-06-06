// 与 PRD 4.3 数据模型 / 4.5 接口契约严格对应的类型定义。
// 任何接口变更须先更新 PRD（4.3/4.4/4.5）再改这里。

export type Language = "zh" | "en";

// PRD 2.2 三档改写强度。对外文案为"语言润色/表达优化/改写"，绝不出现"保证通过检测"。
export type Strength = "light" | "standard" | "strong";

export type SegmentType = "heading" | "paragraph" | "table_cell" | "caption";

export type SegmentStatus = "pending" | "done" | "failed" | "skipped";

export interface Segment {
  seg_id: number;
  type: SegmentType;
  level: number | null; // 标题层级，正文为 null
  text: string; // 原始文本
  protected: boolean; // 是否保护区（不改写）
  rewritten: string | null; // 改写后文本，未处理为 null
  status: SegmentStatus;
  error: string | null;
  accepted?: boolean; // 前端本地：用户是否已接受该段改写
}

export interface Placeholder {
  after_seg_id: number;
  kind: "image" | "table" | "equation";
  ref: string;
}

export interface DocumentModel {
  doc_id: string;
  filename: string;
  language: Language;
  segments: Segment[];
  placeholders: Placeholder[];
}

// POST /api/upload 响应
export interface UploadResponse {
  doc_id: string;
  filename: string;
  language_guess: Language;
  segment_count: number;
}

// POST /api/rewrite 响应
export interface RewriteResponse {
  task_id: string;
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
}
