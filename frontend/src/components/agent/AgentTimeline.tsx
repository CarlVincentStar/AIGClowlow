import type { AgentEvent } from "../../types";
import { Panel } from "../ui";

export function AgentTimeline({ events }: { events: AgentEvent[] }) {
  const ordered = [...events].sort((a, b) => a.sequence - b.sequence);
  return (
    <Panel className="space-y-3">
      <h2 className="text-sm font-semibold text-slate-800">执行时间线</h2>
      <ol className="space-y-2">
        {ordered.map((event) => (
          <li key={event.sequence} className="rounded-lg border border-slate-200 bg-slate-50/70 px-3 py-2">
            <p className="text-sm text-slate-800">{event.summary}</p>
            <p className="mt-1 text-xs text-slate-500">
              {event.created_at}
              {typeof event.payload.tool_name === "string" ? ` · ${event.payload.tool_name}` : ""}
              {typeof event.payload.status === "string" ? ` · ${event.payload.status}` : ""}
            </p>
            {event.evidence_refs.length > 0 && (
              <p className="mt-1 text-xs text-slate-400">证据：{event.evidence_refs.join("、")}</p>
            )}
          </li>
        ))}
      </ol>
    </Panel>
  );
}
