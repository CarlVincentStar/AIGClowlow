// 学术诚信提示（C-06 / PRD 1.5）。
// 首次使用弹窗 + 结果页常驻横幅，文案统一来自 labels.INTEGRITY_NOTICE。

import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { INTEGRITY_NOTICE } from "../api/labels";
import { Button, Panel } from "./ui";

const SEEN_KEY = "integrity_notice_seen";
const OPEN_EVENT = "open-integrity-notice";
const TITLE_ID = "integrity-notice-title";
const DESCRIPTION_ID = "integrity-notice-description";

export function IntegrityNoticeButton() {
  return (
    <Button
      type="button"
      size="sm"
      variant="ghost"
      aria-label="重新查看诚信说明"
      onClick={() => window.dispatchEvent(new Event(OPEN_EVENT))}
    >
      诚信说明
    </Button>
  );
}

// 首次使用弹窗：使用 sessionStorage 仅当次会话记录（避免反复弹出）。
export function IntegrityModal() {
  const [open, setOpen] = useState(false);
  const dialogRef = useRef<HTMLDivElement>(null);
  const restoreFocusRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    const captureFocusAndOpen = () => {
      restoreFocusRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
      setOpen(true);
    };

    try {
      if (!sessionStorage.getItem(SEEN_KEY)) captureFocusAndOpen();
    } catch {
      captureFocusAndOpen();
    }

    window.addEventListener(OPEN_EVENT, captureFocusAndOpen);
    return () => window.removeEventListener(OPEN_EVENT, captureFocusAndOpen);
  }, []);

  useEffect(() => {
    if (open) dialogRef.current?.querySelector<HTMLButtonElement>("button")?.focus();
  }, [open]);

  if (!open) return null;

  const dismiss = () => {
    try {
      sessionStorage.setItem(SEEN_KEY, "1");
    } catch {
      /* 忽略存储不可用 */
    }
    setOpen(false);
    window.setTimeout(() => restoreFocusRef.current?.focus(), 0);
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLElement>) => {
    if (event.key === "Escape") {
      event.preventDefault();
      dismiss();
      return;
    }
    if (event.key !== "Tab") return;

    const focusable = Array.from(
      dialogRef.current?.querySelectorAll<HTMLElement>(
        'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
      ) ?? [],
    );
    if (focusable.length === 0) {
      event.preventDefault();
      return;
    }

    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (focusable.length === 1 || (event.shiftKey && document.activeElement === first) || (!event.shiftKey && document.activeElement === last)) {
      event.preventDefault();
      (event.shiftKey ? last : first).focus();
    }
  };

  return (
    <div
      ref={dialogRef}
      role="dialog"
      aria-modal="true"
      aria-labelledby={TITLE_ID}
      aria-describedby={DESCRIPTION_ID}
      onKeyDown={handleKeyDown}
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/45 p-4 backdrop-blur-sm"
    >
      <Panel className="w-full max-w-xl shadow-xl">
        <div className="flex items-center gap-3">
          <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-amber-50 text-lg text-amber-600">
            !
          </span>
          <h2 id={TITLE_ID} className="text-lg font-semibold text-slate-900">
            使用前须知 · 学术诚信
          </h2>
        </div>
        <div id={DESCRIPTION_ID}>
          <p className="mt-4 text-sm leading-relaxed text-slate-600">{INTEGRITY_NOTICE}</p>
          <p className="mt-3 text-sm leading-relaxed text-slate-600">
            本产品定位为<strong className="text-slate-800">写作辅助与语言润色工具</strong>，
            建议在非母语润色等诚信场景中使用。请核对事实、数据与引用，并对最终内容负责。
          </p>
          <p className="mt-3 text-sm leading-relaxed text-slate-600">
            完全由 AI 生成且没有实质性人类输入的论文不在适用范围内。
          </p>
        </div>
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
