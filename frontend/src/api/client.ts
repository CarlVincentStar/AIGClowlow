// API 封装层（C-01）。前端只通过此 ApiClient 与后端交互，严格对应 PRD 4.5 契约。
// 通过 VITE_USE_MOCK 在「内置 Mock」与「真实 FastAPI 后端」间切换，前端可独立运行。

import type {
  DocumentModel,
  Language,
  RewriteRequest,
  RewriteResponse,
  SegmentUpdateResponse,
  Strength,
  TaskStatusResponse,
  UploadResponse,
} from "../types";

export interface ApiClient {
  upload(file: File): Promise<UploadResponse>;
  rewrite(req: RewriteRequest): Promise<RewriteResponse>;
  getTask(taskId: string): Promise<TaskStatusResponse>;
  getResult(docId: string): Promise<DocumentModel>;
  updateSegment(
    docId: string,
    segId: number,
    body: { rewritten: string; accepted: boolean },
  ): Promise<SegmentUpdateResponse>;
  retrySegment(
    docId: string,
    segId: number,
    body: { language: Language; strength: Strength },
  ): Promise<RewriteResponse>;
  exportDoc(docId: string, format: "docx" | "txt"): Promise<Blob>;
}

async function asJson<T>(res: Response): Promise<T> {
  if (!res.ok) {
    const detail = await res.text().catch(() => "");
    throw new Error(`请求失败 ${res.status}: ${detail || res.statusText}`);
  }
  return (await res.json()) as T;
}

// 真实后端实现：调用 /api/* 接口（开发态经 vite 代理转发到 FastAPI）。
export class HttpApiClient implements ApiClient {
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

  async getResult(docId: string): Promise<DocumentModel> {
    const res = await fetch(`/api/result/${docId}`);
    return asJson<DocumentModel>(res);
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
    body: { language: Language; strength: Strength },
  ): Promise<RewriteResponse> {
    const res = await fetch(`/api/segments/${docId}/${segId}/retry`, {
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
      const detail = await res.text().catch(() => "");
      throw new Error(`导出失败 ${res.status}: ${detail || res.statusText}`);
    }
    return res.blob();
  }
}
