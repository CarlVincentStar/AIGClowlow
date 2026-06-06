// 学术诚信提示（C-06 / PRD 1.5）。
// 首次使用弹窗 + 结果页常驻横幅，文案统一来自 labels.INTEGRITY_NOTICE。

import { useEffect, useState } from "react";
import { INTEGRITY_NOTICE } from "../api/labels";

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
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4">
      <div className="max-w-lg rounded-2xl bg-white p-6 shadow-xl">
        <h2 className="text-lg font-semibold text-slate-900">使用前须知 · 学术诚信</h2>
        <p className="mt-3 text-sm leading-relaxed text-slate-600">{INTEGRITY_NOTICE}</p>
        <p className="mt-3 text-sm leading-relaxed text-slate-600">
          本产品定位为<strong className="text-slate-800">写作辅助与语言润色工具</strong>，
          建议在非母语润色等诚信场景中使用，并自行核对改写后的内容。
        </p>
        <div className="mt-6 flex justify-end">
          <button
            onClick={dismiss}
            className="rounded-lg bg-brand-600 px-4 py-2 text-sm font-medium text-white hover:bg-brand-700"
          >
            我已阅读并理解
          </button>
        </div>
      </div>
    </div>
  );
}

// 常驻横幅：用于结果页等位置持续提示。
export function IntegrityBanner() {
  return (
    <div className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-800">
      <span className="font-medium">学术诚信提示：</span>
      {INTEGRITY_NOTICE}
    </div>
  );
}
