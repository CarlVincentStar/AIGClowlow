// 拖拽 / 点击选择文件（C-02）。支持 .docx / .pdf / .txt，单文件 ≤ 20MB（F-01）。

import { useRef, useState } from "react";

const MAX_SIZE = 20 * 1024 * 1024;
const ACCEPT = ".docx,.pdf,.txt";
const ACCEPT_RE = /\.(docx|pdf|txt)$/i;

interface Props {
  file: File | null;
  onSelect: (file: File | null) => void;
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
        className={`flex cursor-pointer flex-col items-center justify-center rounded-2xl border-2 border-dashed px-6 py-12 text-center transition ${
          dragOver ? "border-brand-500 bg-brand-50" : "border-slate-300 bg-white hover:border-brand-400"
        }`}
      >
        <input
          ref={inputRef}
          type="file"
          accept={ACCEPT}
          className="hidden"
          onChange={(e) => pick(e.target.files?.[0])}
        />
        {file ? (
          <>
            <p className="text-base font-medium text-slate-800">{file.name}</p>
            <p className="mt-1 text-sm text-slate-500">{(file.size / 1024).toFixed(1)} KB · 点击可重新选择</p>
          </>
        ) : (
          <>
            <p className="text-base font-medium text-slate-700">拖拽文件到此处，或点击选择</p>
            <p className="mt-1 text-sm text-slate-500">支持 .docx / .pdf / .txt，单文件 ≤ 20MB</p>
          </>
        )}
      </div>
      {error && <p className="mt-2 text-sm text-red-600">{error}</p>}
    </div>
  );
}
