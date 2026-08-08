// 学术诚信提示（C-06 / PRD 1.5）。
// 首次使用弹窗 + 结果页常驻横幅，文案统一来自 labels.INTEGRITY_NOTICE。

import { useEffect, useState } from "react";
import { INTEGRITY_NOTICE } from "../api/labels";
import { Button, Panel } from "./ui";

const SEEN_KEY = "integrity_notice_seen";

// 首次使用弹窗：使用 sessionStorage 仅当次会话记录（避免反复弹出）。
export function IntegrityModal() {
  const [open, setOpen] = useState(false);

  useEffect(() => {
    try {
      if (!sessionStorage.getItem(SEEN_KEY)) setOpen(true);
    } catch {
      setOpen(true);
    }
  }, []);

  if (!open) return null;

  const dismiss = () => {
    try {
      sessionStorage.setItem(SEEN_KEY, "1");
    } catch {
      /* 忽略存储不可用 */
    }
    setOpen(false);
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/45 p-4 backdrop-blur-sm">
      <Panel className="w-full max-w-xl shadow-xl">
        <div className="flex items-center gap-3">
          <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-amber-50 text-lg text-amber-600">
            !
          </span>
          <h2 className="text-lg font-semibold text-slate-900">使用前须知 · 学术诚信</h2>
        </div>
        <p className="mt-4 text-sm leading-relaxed text-slate-600">{INTEGRITY_NOTICE}</p>
        <p className="mt-3 text-sm leading-relaxed text-slate-600">
          本产品定位为<strong className="text-slate-800">写作辅助与语言润色工具</strong>，
          建议在非母语润色等诚信场景中使用，并自行核对改写后的内容。
        </p>
        <div className="mt-6 flex justify-end">
          <Button tone="brand" variant="solid" onClick={dismiss}>
            我已阅读并理解
          </Button>
        </div>
      </Panel>
    </div>
  );
}

// 常驻横幅：用于结果页等位置持续提示。
export function IntegrityBanner() {
  return (
    <div className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm leading-6 text-amber-800">
      <span className="font-medium">学术诚信提示：</span>
      {INTEGRITY_NOTICE}
    </div>
  );
}
