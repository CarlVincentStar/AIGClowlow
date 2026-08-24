import { useEffect, useRef } from "react";
import type { AgentCheckpoint } from "../../types";
import { Button } from "../ui";

const RESOLUTION_LABEL: Record<string, string> = {
  keep_original: "保留原文",
  retry_selected_within_budget: "在预算内重试所选段",
  continue_without_failed_segments: "跳过失败段继续",
  end_run_for_manual_review: "结束并人工复核",
  enter_manual_review: "进入人工复核",
};

export function AgentCheckpointPanel({
  checkpoint,
  onResolve,
}: {
  checkpoint: AgentCheckpoint;
  onResolve: (resolution: string) => void;
}) {
  const regionRef = useRef<HTMLElement>(null);

  useEffect(() => {
    regionRef.current?.focus();
  }, [checkpoint.checkpoint_id]);

  return (
    <section
      ref={regionRef}
      tabIndex={-1}
      role="region"
      aria-label="需要你的确认"
      className="space-y-3 rounded-xl border border-slate-200 bg-white p-5 shadow-sm outline-none"
    >
      <h2 className="text-sm font-semibold text-slate-800">需要你的确认</h2>
      <p className="text-sm leading-6 text-slate-600">{checkpoint.reason}</p>
      <div className="flex flex-wrap gap-2">
        {checkpoint.allowed_resolutions.map((resolution) => (
          <Button
            key={resolution}
            size="sm"
            tone="brand"
            variant="solid"
            onClick={() => onResolve(resolution)}
          >
            {RESOLUTION_LABEL[resolution] ?? resolution}
          </Button>
        ))}
      </div>
    </section>
  );
}
