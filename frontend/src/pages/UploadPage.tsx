// 上传页（C-02）：拖拽/选择文件 → 选语言 + 改写强度 + 保护区 → 调用 /api/upload + /api/rewrite。

import { useEffect, useState } from "react";
import type { ReactNode } from "react";
import { api } from "../api";
import { isActiveTaskConflict } from "../api/client";
import { ApiSettingsPanel } from "../components/ApiSettingsPanel";
import { DiagnosticsPanel } from "../components/DiagnosticsPanel";
import { FileDropzone } from "../components/FileDropzone";
import { HistoryPanel } from "../components/HistoryPanel";
import { PresetSelector } from "../components/PresetSelector";
import { StyleControlsPanel } from "../components/StyleControlsPanel";
import { TermProtectionInput, parseTerms } from "../components/TermProtectionInput";
import { RadioCardGroup } from "../components/RadioCardGroup";
import { Badge, Button, Panel, SectionHeader, cx } from "../components/ui";
import { LANGUAGE_OPTIONS, SEGMENT_TYPE_LABEL, STRENGTH_OPTIONS } from "../api/labels";
import { parseProtectedIdSet } from "../api/segmentRules";
import type {
  ChangeDensity,
  DocumentDiagnostics,
  HistoryItem,
  Language,
  RewritePreset,
  Segment,
  Strength,
  StyleProfile,
  UploadResponse,
  UsageSnapshot,
} from "../types";
import type { ExecutionRef, RewriteConfig } from "../App";

interface Props {
  onStarted: (upload: UploadResponse, config: RewriteConfig, execution: ExecutionRef) => void;
}

export function UploadPage({ onStarted }: Props) {
  const [file, setFile] = useState<File | null>(null);
  const [language, setLanguage] = useState<Language>("zh");
  const [strength, setStrength] = useState<Strength>("standard");
  const [preset, setPreset] = useState<RewritePreset>("scientific_paper");
  const [termInput, setTermInput] = useState("");
  const [styleProfile, setStyleProfile] = useState<StyleProfile>("academic_natural");
  const [changeDensity, setChangeDensity] = useState<ChangeDensity>("balanced");
  const [styleSample, setStyleSample] = useState("");
  const [goal, setGoal] = useState("在保持事实、引文、数字、术语和论证关系的前提下优化学术表达");
  const [agentEnabled, setAgentEnabled] = useState(false);
  const [history, setHistory] = useState<HistoryItem[]>([]);
  const [usage, setUsage] = useState<UsageSnapshot | null>(null);
  const [upload, setUpload] = useState<UploadResponse | null>(null);
  const [segments, setSegments] = useState<Segment[]>([]);
  const [protectedIds, setProtectedIds] = useState<Set<number>>(new Set());
  // 解析期已判定保护的段（标题/公式/参考文献等）：后端只增不减保护标记，
  // 取消勾选不会生效，因此 UI 将这些复选框禁用，避免给出虚假的可取消预期。
  const [parseProtectedIds, setParseProtectedIds] = useState<Set<number>>(new Set());
  const [diagnostics, setDiagnostics] = useState<DocumentDiagnostics | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // 最近任务与用量（v1.7）：接口失败时静默隐藏，不阻断主流程。
  async function loadHistoryUsage() {
    try {
      const [historyResp, usageResp] = await Promise.all([api.getHistory(), api.getUsage()]);
      setHistory(historyResp.items);
      setUsage(usageResp);
    } catch {
      setHistory([]);
      setUsage(null);
    }
  }

  useEffect(() => {
    void loadHistoryUsage();
    void api.getSettings().then((settings) => setAgentEnabled(settings.agent_runtime_enabled)).catch(() => {
      setAgentEnabled(false);
    });
  }, []);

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
        const parseProtected = parseProtectedIdSet(doc.segments);
        setProtectedIds(new Set(parseProtected));
        setParseProtectedIds(parseProtected);
      } catch {
        // 段落拉取失败：必须同时清空 protectedIds，否则上一份文档的保护段 ID
        // 会被原样发给新文档的 /api/rewrite，错误保护新文档的同序号段落。
        setSegments([]);
        setProtectedIds(new Set());
        setParseProtectedIds(new Set());
      }
      // 运行前诊断（v1.3）：失败不阻断改写流程，仅不展示诊断面板。
      try {
        setDiagnostics(await api.getDiagnostics(resp.doc_id));
      } catch {
        setDiagnostics(null);
      }
      // 上传后刷新最近任务/用量。
      void loadHistoryUsage();
    } catch (e) {
      setError(e instanceof Error ? e.message : "上传失败");
    } finally {
      setBusy(false);
    }
  }

  function toggleProtected(segId: number) {
    if (parseProtectedIds.has(segId)) return; // 解析期保护段不可取消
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
      const protected_terms = parseTerms(termInput);
      const style_sample = styleProfile === "custom" ? styleSample.trim() : "";
      const request = {
        doc_id: upload.doc_id,
        language,
        strength,
        protected_seg_ids,
        preset,
        protected_terms,
        style_profile: styleProfile,
        change_density: changeDensity,
        style_sample: style_sample || null,
      };
      const config = {
        language,
        strength,
        protectedSegIds: protected_seg_ids,
        preset,
        protectedTerms: protected_terms,
        styleProfile,
        changeDensity,
        styleSampleConfigured: Boolean(style_sample),
      };
      if (agentEnabled) {
        const trimmedGoal = goal.trim();
        if (!trimmedGoal) {
          setError("请填写任务目标。");
          setBusy(false);
          return;
        }
        const run = await api.createAgentRun({ ...request, goal: trimmedGoal.slice(0, 1000) });
        onStarted(upload, config, { kind: "agent", id: run.run_id });
      } else {
        const task = await api.rewrite(request);
        onStarted(upload, config, { kind: "legacy", id: task.task_id });
      }
    } catch (e) {
      setError(
        isActiveTaskConflict(e)
          ? "当前文档已有任务处理中，请等待任务完成后再开始改写。"
          : e instanceof Error
            ? e.message
            : "启动改写失败",
      );
      setBusy(false);
    }
  }

  return (
    <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_390px]">
      <div className="space-y-5">
        <ApiSettingsPanel />

        <HistoryPanel items={history} usage={usage} />

        <Panel className="space-y-4">
          <SectionHeader
            eyebrow="第一步"
            title="上传文档"
            action={
              upload && (
                <Badge tone="success">
                  已解析 {upload.segment_count} 段
                </Badge>
              )
            }
          />
          <FileDropzone
            file={file}
            onSelect={(f) => {
              // 换文件即作废上一份文档的全部段级状态（含保护段勾选），
              // 避免旧 protectedIds 泄漏到新文档的改写请求里。
              setFile(f);
              setUpload(null);
              setSegments([]);
              setProtectedIds(new Set());
              setParseProtectedIds(new Set());
              setDiagnostics(null);
              setError(null);
            }}
          />
          {file && !upload && (
            <Button tone="brand" variant="solid" onClick={handleUpload} disabled={busy}>
              {busy ? "解析中…" : "上传并解析"}
            </Button>
          )}
          {upload && (
            <p className="rounded-lg bg-emerald-50 px-3 py-2 text-sm text-emerald-700">
              ✓ 已解析「{upload.filename}」，共 {upload.segment_count} 段，识别语言：
              {upload.language_guess === "zh" ? "中文" : "English"}
            </p>
          )}
        </Panel>

        {diagnostics && (
          <DiagnosticsPanel diagnostics={diagnostics} onUseRecommended={setStrength} />
        )}
      </div>

      <aside className="space-y-5 lg:sticky lg:top-24 lg:max-h-[calc(100vh-7rem)] lg:self-start lg:overflow-y-auto lg:pr-1">
        {upload ? (
          <>
            <Panel className="space-y-5">
              <div className="space-y-2">
                <RailLabel step="第二步">语言</RailLabel>
                <RadioCardGroup
                  legend="语言"
                  value={language}
                  onChange={setLanguage}
                  className="grid grid-cols-2 gap-2"
                  options={LANGUAGE_OPTIONS.map((opt) => ({
                    value: opt.value,
                    label: opt.title,
                    description: opt.desc,
                  }))}
                />
              </div>

              <div className="space-y-2">
                <RailLabel step="第三步">改写强度</RailLabel>
                <RadioCardGroup
                  legend="改写强度"
                  value={strength}
                  onChange={setStrength}
                  className="grid grid-cols-1 gap-2"
                  options={STRENGTH_OPTIONS.map((opt) => ({
                    value: opt.value,
                    label: opt.title,
                    description: opt.desc,
                  }))}
                />
              </div>

              <div className="space-y-2">
                <RailLabel step="第四步">场景预设</RailLabel>
                <PresetSelector value={preset} onChange={setPreset} />
              </div>

              <div className="space-y-2">
                <RailLabel step="第五步">术语保护（可选）</RailLabel>
                <TermProtectionInput value={termInput} onChange={setTermInput} />
              </div>

              <div className="space-y-2">
                <RailLabel step="第六步">表达风格</RailLabel>
                <StyleControlsPanel
                  styleProfile={styleProfile}
                  changeDensity={changeDensity}
                  styleSample={styleSample}
                  onStyleProfileChange={setStyleProfile}
                  onChangeDensityChange={setChangeDensity}
                  onStyleSampleChange={setStyleSample}
                />
              </div>
            </Panel>

            {segments.length > 0 && (
              <Panel className="space-y-3">
                <RailLabel step="第七步">保护区（可选）</RailLabel>
                <p className="text-xs leading-5 text-slate-500">
                  勾选的段落将<strong>不被改写</strong>，与原文逐字一致。标题、参考文献、公式、代码块等已自动保护（不可取消）。
                </p>
                <div className="max-h-72 space-y-1.5 overflow-y-auto rounded-lg border border-slate-200 bg-slate-50/60 p-2">
                  {segments.map((seg) => {
                    const lockedParse = parseProtectedIds.has(seg.seg_id);
                    return (
                      <label
                        key={seg.seg_id}
                        className={cx(
                          "flex items-start gap-2.5 rounded-lg p-2 transition",
                          lockedParse ? "cursor-not-allowed opacity-60" : "cursor-pointer hover:bg-white",
                        )}
                        title={
                          lockedParse
                            ? "该段在解析时已被自动保护（标题/公式/参考文献等），不可取消"
                            : undefined
                        }
                      >
                        <input
                          type="checkbox"
                          checked={protectedIds.has(seg.seg_id)}
                          disabled={lockedParse}
                          onChange={() => toggleProtected(seg.seg_id)}
                          className="mt-1"
                        />
                        <span className="min-w-0 text-sm text-slate-600">
                          <Badge tone="neutral" className="mr-1.5 align-middle">
                            {SEGMENT_TYPE_LABEL[seg.type] ?? seg.type}
                          </Badge>
                          {seg.text.length > 80 ? seg.text.slice(0, 80) + "…" : seg.text}
                        </span>
                      </label>
                    );
                  })}
                </div>
              </Panel>
            )}

            <Panel className="space-y-3">
              {agentEnabled && (
                <label className="block space-y-1.5">
                  <span className="text-sm font-semibold text-slate-800">任务目标</span>
                  <textarea
                    value={goal}
                    maxLength={1000}
                    rows={3}
                    onChange={(e) => setGoal(e.target.value.slice(0, 1000))}
                    className="w-full rounded-lg border border-slate-300 bg-white p-3 text-sm text-slate-900 outline-none focus:border-brand-500 focus:ring-4 focus:ring-brand-100"
                  />
                  <span className="block text-right text-xs text-slate-400">{goal.length} / 1000</span>
                </label>
              )}
              <Button
                tone="brand"
                variant="solid"
                size="lg"
                onClick={handleStart}
                disabled={busy}
                className="w-full"
              >
                {busy ? "启动中…" : "开始改写"}
              </Button>
              <p className="text-center text-xs text-slate-500">
                已保护 {protectedIds.size} 段 · 强度：
                {STRENGTH_OPTIONS.find((s) => s.value === strength)?.title}
              </p>
            </Panel>
          </>
        ) : (
          <Panel subtle className="text-center">
            <p className="text-sm font-medium text-slate-600">先上传并解析文档</p>
            <p className="mt-1 text-xs leading-5 text-slate-500">
              解析完成后，这里会出现语言、强度、场景预设、术语保护与保护区设置。
            </p>
          </Panel>
        )}

        {error && (
          <p className="rounded-lg bg-rose-50 px-4 py-3 text-sm text-rose-700">{error}</p>
        )}
      </aside>
    </div>
  );
}

function RailLabel({ step, children }: { step: string; children: ReactNode }) {
  return (
    <div className="flex items-baseline gap-2">
      <span className="text-xs font-semibold uppercase tracking-wide text-brand-600">{step}</span>
      <span className="text-sm font-semibold text-slate-800">{children}</span>
    </div>
  );
}
