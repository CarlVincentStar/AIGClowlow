// 拖拽 / 点击选择文件（C-02）。支持 .docx / .pdf / .txt，单文件 ≤ 20MB（F-01）。

import { useRef, useState } from "react";
import { Badge, cx } from "./ui";

const MAX_SIZE = 20 * 1024 * 1024;
const ACCEPT = ".docx,.pdf,.txt";
const ACCEPT_RE = /\.(docx|pdf|txt)$/i;

interface Props {
  file: File | null;
  onSelect: (file: File | null) => void;
}

function formatSize(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
  return `${(bytes / 1024).toFixed(1)} KB`;
}

export function FileDropzone({ file, onSelect }: Props) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [dragOver, setDragOver] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function validate(f: File): boolean {
    if (!ACCEPT_RE.test(f.name)) {
      setError("仅支持 .docx / .pdf / .txt 文件。");
      return false;
    }
    if (f.size > MAX_SIZE) {
      setError("文件过大，单文件需 ≤ 20MB。");
      return false;
    }
    setError(null);
    return true;
  }

  function pick(f: File | undefined) {
    if (!f) return;
    if (validate(f)) onSelect(f);
  }

  return (
    <div>
      <div
        role="button"
        tabIndex={0}
        onClick={() => inputRef.current?.click()}
        onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && inputRef.current?.click()}
        onDragOver={(e) => {
          e.preventDefault();
          setDragOver(true);
        }}
        onDragLeave={() => setDragOver(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragOver(false);
          pick(e.dataTransfer.files?.[0]);
        }}
        className={cx(
          "flex cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed px-6 py-10 text-center transition",
          dragOver
            ? "border-brand-500 bg-brand-50"
            : "border-slate-300 bg-white hover:border-brand-400 hover:bg-brand-50/30",
        )}
      >
        <input
          ref={inputRef}
          type="file"
          accept={ACCEPT}
          className="hidden"
          onChange={(e) => pick(e.target.files?.[0])}
        />
        <span
          aria-hidden
          className={cx(
            "flex h-12 w-12 items-center justify-center rounded-xl text-xl transition",
            file ? "bg-brand-50 text-brand-600" : "bg-slate-100 text-slate-400",
          )}
        >
          {file ? "✓" : "⬆"}
        </span>
        {file ? (
          <>
            <p className="mt-3 max-w-full truncate text-sm font-medium text-slate-800">{file.name}</p>
            <p className="mt-1 text-xs text-slate-500">{formatSize(file.size)} · 点击可重新选择</p>
          </>
        ) : (
          <>
            <p className="mt-3 text-sm font-medium text-slate-700">拖拽文件到此处，或点击选择</p>
            <p className="mt-1 text-xs text-slate-500">单文件 ≤ 20MB</p>
            <div className="mt-3 flex flex-wrap items-center justify-center gap-1.5">
              <Badge tone="neutral">.docx</Badge>
              <Badge tone="neutral">.pdf</Badge>
              <Badge tone="neutral">.txt</Badge>
            </div>
          </>
        )}
      </div>
      <p className="mt-2 text-xs leading-5 text-slate-500">
        文件上传后会在本机内存中临时保留 1 小时；到期后可能被删除，也可随时主动删除。
      </p>
      {error && <p className="mt-2 text-sm text-rose-600">{error}</p>}
    </div>
  );
}
