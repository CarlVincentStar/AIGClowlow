// 上传页（C-02）：拖拽/选择文件 → 选语言 + 改写强度 + 保护区 → 调用 /api/upload + /api/rewrite。

import { useState } from "react";
import { api } from "../api";
import { FileDropzone } from "../components/FileDropzone";
import { LANGUAGE_OPTIONS, SEGMENT_TYPE_LABEL, STRENGTH_OPTIONS } from "../api/labels";
import type { Language, Segment, Strength, UploadResponse } from "../types";
import type { RewriteConfig } from "../App";

interface Props {
  onStarted: (upload: UploadResponse, config: RewriteConfig, taskId: string) => void;
}

export function UploadPage({ onStarted }: Props) {
  const [file, setFile] = useState<File | null>(null);
  const [language, setLanguage] = useState<Language>("zh");
  const [strength, setStrength] = useState<Strength>("standard");
  const [upload, setUpload] = useState<UploadResponse | null>(null);
  const [segments, setSegments] = useState<Segment[]>([]);
  const [protectedIds, setProtectedIds] = useState<Set<number>>(new Set());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleUpload() {
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      const resp = await api.upload(file);
      setUpload(resp);
      setLanguage(resp.language_guess ?? "zh");
      // 拉取解析后的段落用于保护区设置；失败则跳过逐段保护（仍可改写）。
      try {
        const doc = await api.getResult(resp.doc_id);
        setSegments(doc.segments);
        setProtectedIds(new Set(doc.segments.filter((s) => s.protected).map((s) => s.seg_id)));
      } catch {
        setSegments([]);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "上传失败");
    } finally {
      setBusy(false);
    }
  }

  function toggleProtected(segId: number) {
    setProtectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(segId)) next.delete(segId);
      else next.add(segId);
      return next;
    });
  }

  async function handleStart() {
    if (!upload) return;
    setBusy(true);
    setError(null);
    try {
      const protected_seg_ids = [...protectedIds];
      const { task_id } = await api.rewrite({
        doc_id: upload.doc_id,
        language,
        strength,
        protected_seg_ids,
      });
      onStarted(upload, { language, strength, protectedSegIds: protected_seg_ids }, task_id);
    } catch (e) {
      setError(e instanceof Error ? e.message : "启动改写失败");
      setBusy(false);
    }
  }

  return (
    <div className="space-y-6">
      <section className="space-y-3">
        <h2 className="text-base font-semibold text-slate-800">第一步 · 上传文档</h2>
        <FileDropzone file={file} onSelect={(f) => {
          setFile(f);
          setUpload(null);
          setSegments([]);
        }} />
        {file && !upload && (
          <button
            onClick={handleUpload}
            disabled={busy}
            className="rounded-lg bg-brand-600 px-4 py-2 text-sm font-medium text-white hover:bg-brand-700 disabled:opacity-50"
          >
            {busy ? "解析中…" : "上传并解析"}
          </button>
        )}
        {upload && (
          <p className="text-sm text-green-700">
            ✓ 已解析「{upload.filename}」，共 {upload.segment_count} 段，识别语言：
            {upload.language_guess === "zh" ? "中文" : "English"}
          </p>
        )}
      </section>

      {upload && (
        <>
          <section className="space-y-3">
            <h2 className="text-base font-semibold text-slate-800">第二步 · 语言</h2>
            <div className="grid grid-cols-2 gap-3">
              {LANGUAGE_OPTIONS.map((opt) => (
                <button
                  key={opt.value}
                  onClick={() => setLanguage(opt.value)}
                  className={`rounded-xl border p-4 text-left transition ${
                    language === opt.value
                      ? "border-brand-500 bg-brand-50"
                      : "border-slate-200 bg-white hover:border-brand-300"
                  }`}
                >
                  <div className="font-medium text-slate-800">{opt.title}</div>
                  <div className="text-xs text-slate-500">{opt.desc}</div>
                </button>
              ))}
            </div>
          </section>

          <section className="space-y-3">
            <h2 className="text-base font-semibold text-slate-800">第三步 · 改写强度</h2>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              {STRENGTH_OPTIONS.map((opt) => (
                <button
                  key={opt.value}
                  onClick={() => setStrength(opt.value)}
                  className={`rounded-xl border p-4 text-left transition ${
                    strength === opt.value
                      ? "border-brand-500 bg-brand-50"
                      : "border-slate-200 bg-white hover:border-brand-300"
                  }`}
                >
                  <div className="font-medium text-slate-800">{opt.title}</div>
                  <div className="mt-1 text-xs text-slate-500">{opt.desc}</div>
                </button>
              ))}
            </div>
          </section>

          {segments.length > 0 && (
            <section className="space-y-3">
              <h2 className="text-base font-semibold text-slate-800">
                第四步 · 保护区设置（可选）
              </h2>
              <p className="text-xs text-slate-500">
                勾选的段落将<strong>不被改写</strong>，与原文逐字一致。参考文献、公式、代码块等默认已勾选。
              </p>
              <div className="max-h-72 space-y-2 overflow-y-auto rounded-xl border border-slate-200 bg-white p-3">
                {segments.map((seg) => (
                  <label
                    key={seg.seg_id}
                    className="flex cursor-pointer items-start gap-3 rounded-lg p-2 hover:bg-slate-50"
                  >
                    <input
                      type="checkbox"
                      checked={protectedIds.has(seg.seg_id)}
                      onChange={() => toggleProtected(seg.seg_id)}
                      className="mt-1"
                    />
                    <span className="text-sm text-slate-600">
                      <span className="mr-2 rounded bg-slate-100 px-1.5 py-0.5 text-xs text-slate-500">
                        {SEGMENT_TYPE_LABEL[seg.type] ?? seg.type}
                      </span>
                      {seg.text.length > 80 ? seg.text.slice(0, 80) + "…" : seg.text}
                    </span>
                  </label>
                ))}
              </div>
            </section>
          )}

          <div className="flex items-center gap-3 pt-2">
            <button
              onClick={handleStart}
              disabled={busy}
              className="rounded-lg bg-brand-600 px-6 py-2.5 text-sm font-medium text-white hover:bg-brand-700 disabled:opacity-50"
            >
              {busy ? "启动中…" : "开始改写"}
            </button>
            <span className="text-xs text-slate-400">
              已保护 {protectedIds.size} 段 · 强度：
              {STRENGTH_OPTIONS.find((s) => s.value === strength)?.title}
            </span>
          </div>
        </>
      )}

      {error && (
        <p className="rounded-lg bg-red-50 px-4 py-3 text-sm text-red-700">{error}</p>
      )}
    </div>
  );
}
