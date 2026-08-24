// 应用外壳：上传 → 智能体/改写处理 → 对比。MVP 不引入路由库。

import { useState } from "react";
import { USING_MOCK } from "./api";
import { IntegrityModal, IntegrityNoticeButton } from "./components/IntegrityNotice";
import { Badge, cx } from "./components/ui";
import type {
  ChangeDensity,
  ExecutionRef,
  Language,
  RewritePreset,
  Strength,
  StyleProfile,
  UploadResponse,
} from "./types";
import { UploadPage } from "./pages/UploadPage";
import { ProcessingPage } from "./pages/ProcessingPage";
import { ComparePage } from "./pages/ComparePage";
import { AgentRunPage } from "./pages/AgentRunPage";

type Step = "upload" | "agent" | "processing" | "compare";

export type { ExecutionRef };

export interface RewriteConfig {
  language: Language;
  strength: Strength;
  protectedSegIds: number[];
  preset: RewritePreset;
  protectedTerms: string[];
  styleProfile: StyleProfile;
  changeDensity: ChangeDensity;
  styleSampleConfigured: boolean;
}

const DEFAULT_CONFIG: RewriteConfig = {
  language: "zh",
  strength: "standard",
  protectedSegIds: [],
  preset: "scientific_paper",
  protectedTerms: [],
  styleProfile: "academic_natural",
  changeDensity: "balanced",
  styleSampleConfigured: false,
};

export default function App() {
  const [step, setStep] = useState<Step>("upload");
  const [upload, setUpload] = useState<UploadResponse | null>(null);
  const [config, setConfig] = useState<RewriteConfig | null>(null);
  const [execution, setExecution] = useState<ExecutionRef | null>(null);

  function reset() {
    setUpload(null);
    setConfig(null);
    setExecution(null);
    setStep("upload");
  }

  const steps: { key: Step; label: string }[] = [
    { key: "upload", label: "1 上传与设置" },
    execution?.kind === "agent"
      ? { key: "agent", label: "2 智能体执行" }
      : { key: "processing", label: "2 改写处理" },
    { key: "compare", label: "3 对比与导出" },
  ];
  const activeIndex = steps.findIndex((item) => item.key === step);

  return (
    <div className="min-h-screen bg-[radial-gradient(circle_at_top_left,#e0f2fe_0,#f6f8fb_34rem)]">
      <IntegrityModal />

      <header className="sticky top-0 z-30 border-b border-slate-200/80 bg-white/80 backdrop-blur">
        <div className="mx-auto flex max-w-7xl items-center justify-between gap-3 px-4 py-3.5 sm:px-6">
          <div className="flex min-w-0 items-center gap-3">
            <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-brand-600 text-sm font-semibold text-white">
              润
            </span>
            <div className="min-w-0">
              <h1 className="truncate text-base font-semibold text-slate-900 sm:text-lg">
                论文语言润色 · 表达优化助手
              </h1>
              <p className="hidden text-xs text-slate-500 sm:block">
                语言润色 / 表达优化 / 改写 —— 中英文学术写作辅助
              </p>
            </div>
          </div>
          <div className="flex shrink-0 items-center gap-1 sm:gap-2">
            <IntegrityNoticeButton />
            {USING_MOCK && (
              <Badge tone="warning" className="shrink-0">
                演示模式 · 内置 Mock
              </Badge>
            )}
          </div>
        </div>
      </header>

      <nav className="mx-auto max-w-7xl px-4 pt-6 sm:px-6">
        <ol className="grid gap-2 text-sm sm:grid-cols-3">
          {steps.map((s, index) => {
            const active = step === s.key;
            const completed = activeIndex > index;
            return (
              <li
                key={s.key}
                className={cx(
                  "flex items-center gap-3 rounded-xl border px-4 py-3 transition",
                  active && "border-brand-200 bg-brand-50 text-brand-800 shadow-sm",
                  completed && "border-emerald-200 bg-emerald-50 text-emerald-800",
                  !active && !completed && "border-slate-200 bg-white text-slate-500",
                )}
              >
                <span
                  className={cx(
                    "flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-xs font-semibold",
                    active && "bg-brand-600 text-white",
                    completed && "bg-emerald-600 text-white",
                    !active && !completed && "bg-slate-100 text-slate-500",
                  )}
                >
                  {index + 1}
                </span>
                <span className="min-w-0 truncate">{s.label.replace(/^\d\s/, "")}</span>
              </li>
            );
          })}
        </ol>
      </nav>

      <main className="mx-auto max-w-7xl px-4 py-6 sm:px-6">
        {step === "upload" && (
          <UploadPage
            onStarted={(uploadResp, cfg, nextExecution) => {
              setUpload(uploadResp);
              setConfig(cfg);
              setExecution(nextExecution);
              setStep(nextExecution.kind === "agent" ? "agent" : "processing");
            }}
          />
        )}

        {step === "agent" && upload && execution?.kind === "agent" && (
          <AgentRunPage
            runId={execution.id}
            onDone={() => setStep("compare")}
            onCancel={reset}
          />
        )}

        {step === "processing" && upload && execution?.kind === "legacy" && config && (
          <ProcessingPage
            upload={upload}
            taskId={execution.id}
            onDone={() => setStep("compare")}
            onCancel={reset}
          />
        )}

        {step === "compare" && upload && (
          <ComparePage
            upload={upload}
            config={config ?? DEFAULT_CONFIG}
            onRestart={reset}
          />
        )}
      </main>

      <footer className="mx-auto max-w-7xl px-4 py-8 text-center text-xs leading-6 text-slate-400 sm:px-6">
        本工具用于语言润色与表达优化，不保证规避任何检测系统；请遵守所在机构的学术规范，对最终内容负责。
      </footer>
    </div>
  );
}
