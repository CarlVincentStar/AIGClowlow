import { Button, cx } from "./ui";

export type SegmentFilter = "all" | "review" | "failed" | "unreviewed" | "accepted" | "rejected";

export function SegmentBulkToolbar({
  selectedCount,
  filter,
  onFilterChange,
  onAccept,
  onReject,
  onRetry,
  busy,
}: {
  selectedCount: number;
  filter: SegmentFilter;
  onFilterChange: (filter: SegmentFilter) => void;
  onAccept: () => void;
  onReject: () => void;
  onRetry: () => void;
  busy: boolean;
}) {
  const filters: { value: SegmentFilter; label: string }[] = [
    { value: "all", label: "全部" },
    { value: "review", label: "需复核" },
    { value: "failed", label: "失败" },
    { value: "unreviewed", label: "未处理" },
    { value: "accepted", label: "已接受" },
    { value: "rejected", label: "已拒绝" },
  ];
  const disabled = busy || selectedCount === 0;
  return (
    <div className="sticky top-24 z-20 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white/85 p-2.5 shadow-sm backdrop-blur">
      <div className="flex flex-wrap gap-1 rounded-lg bg-slate-100 p-1">
        {filters.map((item) => (
          <button
            key={item.value}
            type="button"
            onClick={() => onFilterChange(item.value)}
            className={cx(
              "rounded-md px-2.5 py-1 text-xs font-medium transition",
              filter === item.value
                ? "bg-white text-slate-900 shadow-sm"
                : "text-slate-500 hover:text-slate-700",
            )}
          >
            {item.label}
          </button>
        ))}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <span className="self-center text-xs text-slate-500">已选 {selectedCount}</span>
        <Button tone="success" size="sm" disabled={disabled} onClick={onAccept}>
          接受所选
        </Button>
        <Button tone="warning" size="sm" disabled={disabled} onClick={onReject}>
          拒绝所选
        </Button>
        <Button tone="neutral" size="sm" disabled={disabled} onClick={onRetry}>
          重试所选
        </Button>
      </div>
    </div>
  );
}
