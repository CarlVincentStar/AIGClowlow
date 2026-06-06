// 进度条（C-03）：显示已处理 X/Y 段。

interface Props {
  processed: number;
  total: number;
}

export function ProgressBar({ processed, total }: Props) {
  const pct = total > 0 ? Math.round((processed / total) * 100) : 0;
  return (
    <div>
      <div className="mb-2 flex justify-between text-sm text-slate-600">
        <span>正在改写…</span>
        <span>
          已处理 {processed}/{total} 段（{pct}%）
        </span>
      </div>
      <div className="h-3 w-full overflow-hidden rounded-full bg-slate-200">
        <div
          className="h-full rounded-full bg-brand-600 transition-all duration-300"
          style={{ width: `${pct}%` }}
        />
      </div>
    </div>
  );
}
