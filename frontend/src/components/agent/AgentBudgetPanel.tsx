import type { AgentBudget, AgentUsage } from "../../types";
import { Panel } from "../ui";

export function AgentBudgetPanel({ budget, usage }: { budget: AgentBudget; usage: AgentUsage }) {
  const rows = [
    { label: "步骤", used: usage.steps, max: budget.max_steps },
    { label: "规划调用", used: usage.planner_calls, max: budget.max_planner_calls },
    { label: "重规划", used: usage.replans, max: budget.max_replans },
    { label: "模型调用", used: usage.provider_calls, max: budget.max_provider_calls },
    {
      label: "耗时",
      used: Math.round(usage.elapsed_seconds),
      max: budget.max_wall_seconds,
      suffix: "s",
    },
  ];
  return (
    <Panel className="space-y-2">
      <h2 className="text-sm font-semibold text-slate-800">预算</h2>
      <ul className="space-y-1 text-sm text-slate-600">
        {rows.map((row) => (
          <li key={row.label}>
            {row.label} {row.used}/{row.max}
            {row.suffix ?? ""}
          </li>
        ))}
      </ul>
    </Panel>
  );
}
