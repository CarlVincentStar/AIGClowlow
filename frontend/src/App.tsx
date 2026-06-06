// 应用外壳：用简单状态机驱动 上传页 → 处理页 → 对比视图 三步（MVP 不引入路由库）。
// 接口契约维护（C-01）：全部后端交互集中在 src/api。

import { useState } from "react";
import { USING_MOCK } from "./api";
import { IntegrityModal } from "./components/IntegrityNotice";
import type { Language, Strength, UploadResponse } from "./types";
import { UploadPage } from "./pages/UploadPage";
import { ProcessingPage } from "./pages/ProcessingPage";
import { ComparePage } from "./pages/ComparePage";

type Step = "upload" | "processing" | "compare";

export interface RewriteConfig {
  language: Language;
  strength: Strength;
  protectedSegIds: number[];
}

const STEPS: { key: Step; label: string }[] = [
  { key: "upload", label: "1 上传与设置" },
  { key: "processing", label: "2 改写处理" },
  { key: "compare", label: "3 对比与导出" },
];

export default function App() {
  const [step, setStep] = useState<Step>("upload");
  const [upload, setUpload] = useState<UploadResponse | null>(null);
  const [config, setConfig] = useState<RewriteConfig | null>(null);
  const [taskId, setTaskId] = useState<string | null>(null);

  function reset() {
    setUpload(null);
    setConfig(null);
    setTaskId(null);
    setStep("upload");
  }

  return (
    <div className="min-h-screen">
      <IntegrityModal />

      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-5xl items-center justify-between px-6 py-4">
          <div>
            <h1 className="text-lg font-semibold text-slate-900">论文语言润色 · 表达优化助手</h1>
            <p className="text-xs text-slate-500">语言润色 / 表达优化 / 改写 —— 中英文学术写作辅助</p>
          </div>
          {USING_MOCK && (
            <span className="rounded-full bg-slate-100 px-3 py-1 text-xs text-slate-500">
              演示模式（内置 Mock）
            </span>
          )}
        </div>
      </header>

      <nav className="mx-auto max-w-5xl px-6 pt-6">
        <ol className="flex gap-2 text-sm">
          {STEPS.map((s) => (
            <li
              key={s.key}
              className={`rounded-full px-3 py-1 ${
                step === s.key ? "bg-brand-600 text-white" : "bg-slate-100 text-slate-500"
              }`}
            >
              {s.label}
            </li>
          ))}
        </ol>
      </nav>

      <main className="mx-auto max-w-5xl px-6 py-6">
        {step === "upload" && (
          <UploadPage
            onStarted={(uploadResp, cfg, task) => {
              setUpload(uploadResp);
              setConfig(cfg);
              setTaskId(task);
              setStep("processing");
            }}
          />
        )}

        {step === "processing" && upload && taskId && config && (
          <ProcessingPage
            upload={upload}
            taskId={taskId}
            onDone={() => setStep("compare")}
            onCancel={reset}
          />
        )}

        {step === "compare" && upload && (
          <ComparePage
            upload={upload}
            strength={config?.strength ?? "standard"}
            onRestart={reset}
          />
        )}
      </main>

      <footer className="mx-auto max-w-5xl px-6 py-8 text-center text-xs text-slate-400">
        本工具用于语言润色与表达优化，不保证规避任何检测系统；请遵守所在机构的学术规范，对最终内容负责。
      </footer>
    </div>
  );
}
