// API 封装层（C-01）。前端只通过此 ApiClient 与后端交互，严格对应 PRD 4.5 契约。
// 通过 VITE_USE_MOCK 在「内置 Mock」与「真实 FastAPI 后端」间切换，前端可独立运行。

import type {
  ActiveTaskResponse,
  AgentEventPage,
  AgentRunCreateRequest,
  AgentRunResponse,
  BulkAcceptResponse,
  BulkSegmentActionResponse,
  ChangeDensity,
  DeleteDocumentResponse,
  DocumentDiagnostics,
  DocumentEvaluation,
  DocumentModel,
  DocumentQualitySummary,
  HistoryResponse,
  Language,
  RewritePreset,
  RewriteRequest,
  RewriteResponse,
  RuntimeSettings,
  RuntimeSettingsTest,
  RuntimeSettingsTestResult,
  RuntimeSettingsUpdate,
  SegmentUpdateResponse,
  Strength,
  StyleProfile,
  TaskStatusResponse,
  UploadResponse,
  UsageSnapshot,
} from "../types";

export interface ApiClient {
  getSettings(): Promise<RuntimeSettings>;
  updateSettings(settings: RuntimeSettingsUpdate): Promise<RuntimeSettings>;
  testConnection(settings: RuntimeSettingsTest): Promise<RuntimeSettingsTestResult>;
  upload(file: File): Promise<UploadResponse>;
  rewrite(req: RewriteRequest): Promise<RewriteResponse>;
  getTask(taskId: string): Promise<TaskStatusResponse>;
  getActiveTask(docId: string): Promise<ActiveTaskResponse>;
  getResult(docId: string): Promise<DocumentModel>;
  getDiagnostics(docId: string): Promise<DocumentDiagnostics>;
  getSummary(docId: string): Promise<DocumentQualitySummary>;
  getEvaluation(docId: string): Promise<DocumentEvaluation>;
  getHistory(): Promise<HistoryResponse>;
  getUsage(): Promise<UsageSnapshot>;
  deleteDocument(docId: string): Promise<DeleteDocumentResponse>;
  updateSegment(
    docId: string,
    segId: number,
    body: { rewritten: string; accepted: boolean },
  ): Promise<SegmentUpdateResponse>;
  retrySegment(
    docId: string,
    segId: number,
    body: {
      language: Language;
      strength: Strength;
      preset?: RewritePreset;
      protected_terms?: string[];
      // v1.7 风格控制（可选）：重试沿用上传时的 style_profile/change_density；
      // 绝不跨页面携带 raw style_sample（只保留是否配置的布尔）。
      style_profile?: StyleProfile;
      change_density?: ChangeDensity;
      style_sample?: string | null;
    },
  ): Promise<RewriteResponse>;
  acceptAllSegments(docId: string): Promise<BulkAcceptResponse>;
  exportPackage(docId: string): Promise<Blob>;
  bulkUpdateSegments(
    docId: string,
    body: { action: "accept" | "reject"; seg_ids: number[] },
  ): Promise<BulkSegmentActionResponse>;
  retrySegmentsBatch(
    docId: string,
    body: {
      seg_ids: number[];
      language: Language;
      strength: Strength;
      preset: RewritePreset;
      protected_terms: string[];
      // v1.7 风格控制（可选）：同单段重试，沿用 profile/density，不带 raw style_sample。
      style_profile?: StyleProfile;
      change_density?: ChangeDensity;
      style_sample?: string | null;
    },
  ): Promise<RewriteResponse>;
  exportDoc(docId: string, format: "docx" | "txt"): Promise<Blob>;
  createAgentRun(req: AgentRunCreateRequest): Promise<AgentRunResponse>;
  getAgentRun(runId: string): Promise<AgentRunResponse>;
  getAgentEvents(runId: string, after?: number): Promise<AgentEventPage>;
  pauseAgentRun(runId: string): Promise<AgentRunResponse>;
  resumeAgentRun(runId: string): Promise<AgentRunResponse>;
  cancelAgentRun(runId: string): Promise<AgentRunResponse>;
  resolveAgentCheckpoint(runId: string, checkpointId: string, resolution: string): Promise<AgentRunResponse>;
}

// 携带 HTTP 状态码的错误，便于页面区分处理（例如 409 表示该文档已有任务进行中）。
export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;
  readonly code: string | null;
  readonly activeTaskId: string | null;
  constructor(
    status: number,
    detail: string,
    message?: string,
    code: string | null = null,
    activeTaskId: string | null = null,
  ) {
    super(message ?? `请求失败 ${status}: ${detail}`);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
    this.code = code;
    this.activeTaskId = activeTaskId;
  }
}

// 只认后端/Mock 的稳定 error code；其他 409（例如保护段不可编辑）不是 active task。
export function isActiveTaskConflict(error: unknown): boolean {
  return error instanceof ApiError && error.status === 409 && error.code === "active_task";
}

export function activeTaskIdFromConflict(error: unknown): string | null {
  return isActiveTaskConflict(error) && error instanceof ApiError ? error.activeTaskId : null;
}

export function activeTaskConflict(taskId: string): ApiError {
  return new ApiError(
    409,
    "Document has an active rewrite task.",
    "当前文档已有任务处理中，请等待任务完成后再操作。",
    "active_task",
    taskId,
  );
}

async function apiErrorFromResponse(res: Response, messagePrefix?: string): Promise<ApiError> {
  const raw = await res.text().catch(() => "");
  let detail = raw || res.statusText;
  let code: string | null = null;
  let activeTaskId: string | null = null;

  try {
    const payload = JSON.parse(raw) as { detail?: unknown };
    if (typeof payload.detail === "string") {
      detail = payload.detail;
    } else if (payload.detail && typeof payload.detail === "object") {
      const structured = payload.detail as Record<string, unknown>;
      detail = typeof structured.message === "string" ? structured.message : detail;
      code = typeof structured.code === "string" ? structured.code : null;
      activeTaskId =
        typeof structured.active_task_id === "string" ? structured.active_task_id : null;
    }
  } catch {
    // Non-JSON error responses keep the raw body for diagnostics.
  }

  const message = messagePrefix ? `${messagePrefix} ${res.status}: ${detail}` : undefined;
  return new ApiError(res.status, detail, message, code, activeTaskId);
}

async function asJson<T>(res: Response): Promise<T> {
  if (!res.ok) {
    throw await apiErrorFromResponse(res);
  }
  return (await res.json()) as T;
}

// 真实后端实现：调用 /api/* 接口（开发态经 vite 代理转发到 FastAPI）。
export class HttpApiClient implements ApiClient {
  async getSettings(): Promise<RuntimeSettings> {
    const res = await fetch("/api/settings");
    return asJson<RuntimeSettings>(res);
  }

  async updateSettings(settings: RuntimeSettingsUpdate): Promise<RuntimeSettings> {
    const res = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(settings),
    });
    return asJson<RuntimeSettings>(res);
  }

  async testConnection(settings: RuntimeSettingsTest): Promise<RuntimeSettingsTestResult> {
    const res = await fetch("/api/settings/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(settings),
    });
    return asJson<RuntimeSettingsTestResult>(res);
  }

  async upload(file: File): Promise<UploadResponse> {
    const form = new FormData();
    form.append("file", file);
    const res = await fetch("/api/upload", { method: "POST", body: form });
    return asJson<UploadResponse>(res);
  }

  async rewrite(req: RewriteRequest): Promise<RewriteResponse> {
    const res = await fetch("/api/rewrite", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(req),
    });
    return asJson<RewriteResponse>(res);
  }

  async getTask(taskId: string): Promise<TaskStatusResponse> {
    const res = await fetch(`/api/tasks/${taskId}`);
    return asJson<TaskStatusResponse>(res);
  }

  async getActiveTask(docId: string): Promise<ActiveTaskResponse> {
    const res = await fetch(`/api/documents/${docId}/active-task`);
    return asJson<ActiveTaskResponse>(res);
  }

  async getResult(docId: string): Promise<DocumentModel> {
    const res = await fetch(`/api/result/${docId}`);
    return asJson<DocumentModel>(res);
  }

  async getDiagnostics(docId: string): Promise<DocumentDiagnostics> {
    const res = await fetch(`/api/documents/${docId}/diagnostics`);
    return asJson<DocumentDiagnostics>(res);
  }

  async getSummary(docId: string): Promise<DocumentQualitySummary> {
    const res = await fetch(`/api/result/${docId}/summary`);
    return asJson<DocumentQualitySummary>(res);
  }

  async getEvaluation(docId: string): Promise<DocumentEvaluation> {
    const res = await fetch(`/api/result/${docId}/evaluation`);
    return asJson<DocumentEvaluation>(res);
  }

  async getHistory(): Promise<HistoryResponse> {
    const res = await fetch("/api/history");
    return asJson<HistoryResponse>(res);
  }

  async getUsage(): Promise<UsageSnapshot> {
    const res = await fetch("/api/usage");
    return asJson<UsageSnapshot>(res);
  }

  async deleteDocument(docId: string): Promise<DeleteDocumentResponse> {
    const res = await fetch(`/api/documents/${docId}`, { method: "DELETE" });
    return asJson<DeleteDocumentResponse>(res);
  }

  async updateSegment(
    docId: string,
    segId: number,
    body: { rewritten: string; accepted: boolean },
  ): Promise<SegmentUpdateResponse> {
    const res = await fetch(`/api/segments/${docId}/${segId}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    return asJson<SegmentUpdateResponse>(res);
  }

  async retrySegment(
    docId: string,
    segId: number,
    body: {
      language: Language;
      strength: Strength;
      preset?: RewritePreset;
      protected_terms?: string[];
      // v1.7 风格控制（可选）：重试沿用上传时的 style_profile/change_density；
      // 绝不跨页面携带 raw style_sample（只保留是否配置的布尔）。
      style_profile?: StyleProfile;
      change_density?: ChangeDensity;
      style_sample?: string | null;
    },
  ): Promise<RewriteResponse> {
    const res = await fetch(`/api/segments/${docId}/${segId}/retry`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    return asJson<RewriteResponse>(res);
  }

  async acceptAllSegments(docId: string): Promise<BulkAcceptResponse> {
    const res = await fetch(`/api/segments/${docId}/accept-all`, { method: "POST" });
    return asJson<BulkAcceptResponse>(res);
  }

  async exportPackage(docId: string): Promise<Blob> {
    const res = await fetch("/api/export-package", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ doc_id: docId, format: "docx" }),
    });
    if (!res.ok) {
      throw await apiErrorFromResponse(res, "导出失败");
    }
    return res.blob();
  }

  async bulkUpdateSegments(
    docId: string,
    body: { action: "accept" | "reject"; seg_ids: number[] },
  ): Promise<BulkSegmentActionResponse> {
    const res = await fetch(`/api/segments/${docId}/bulk`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    return asJson<BulkSegmentActionResponse>(res);
  }

  async retrySegmentsBatch(
    docId: string,
    body: {
      seg_ids: number[];
      language: Language;
      strength: Strength;
      preset: RewritePreset;
      protected_terms: string[];
      // v1.7 风格控制（可选）：同单段重试，沿用 profile/density，不带 raw style_sample。
      style_profile?: StyleProfile;
      change_density?: ChangeDensity;
      style_sample?: string | null;
    },
  ): Promise<RewriteResponse> {
    const res = await fetch(`/api/segments/${docId}/retry-batch`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    return asJson<RewriteResponse>(res);
  }

  async exportDoc(docId: string, format: "docx" | "txt"): Promise<Blob> {
    const res = await fetch("/api/export", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ doc_id: docId, format }),
    });
    if (!res.ok) {
      throw await apiErrorFromResponse(res, "导出失败");
    }
    return res.blob();
  }

  async createAgentRun(req: AgentRunCreateRequest): Promise<AgentRunResponse> {
    const res = await fetch("/api/agent/runs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(req),
    });
    return asJson<AgentRunResponse>(res);
  }

  async getAgentRun(runId: string): Promise<AgentRunResponse> {
    const res = await fetch(`/api/agent/runs/${runId}`);
    return asJson<AgentRunResponse>(res);
  }

  async getAgentEvents(runId: string, after = 0): Promise<AgentEventPage> {
    const res = await fetch(`/api/agent/runs/${runId}/events?after=${after}`);
    return asJson<AgentEventPage>(res);
  }

  async pauseAgentRun(runId: string): Promise<AgentRunResponse> {
    const res = await fetch(`/api/agent/runs/${runId}/pause`, { method: "POST" });
    return asJson<AgentRunResponse>(res);
  }

  async resumeAgentRun(runId: string): Promise<AgentRunResponse> {
    const res = await fetch(`/api/agent/runs/${runId}/resume`, { method: "POST" });
    return asJson<AgentRunResponse>(res);
  }

  async cancelAgentRun(runId: string): Promise<AgentRunResponse> {
    const res = await fetch(`/api/agent/runs/${runId}/cancel`, { method: "POST" });
    return asJson<AgentRunResponse>(res);
  }

  async resolveAgentCheckpoint(
    runId: string,
    checkpointId: string,
    resolution: string,
  ): Promise<AgentRunResponse> {
    const res = await fetch(`/api/agent/runs/${runId}/checkpoints/${checkpointId}/resolve`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ resolution }),
    });
    return asJson<AgentRunResponse>(res);
  }
}
