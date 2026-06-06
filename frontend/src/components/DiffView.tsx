// 逐段 diff 高亮（C-04），使用 diff-match-patch。
// 绿色=新增/改写后，红色删除线=被替换的原文。

import { useMemo } from "react";
import DiffMatchPatch from "diff-match-patch";

const dmp = new DiffMatchPatch();

interface Props {
  original: string;
  rewritten: string;
}

export function DiffView({ original, rewritten }: Props) {
  const html = useMemo(() => {
    const diffs = dmp.diff_main(original, rewritten);
    dmp.diff_cleanupSemantic(diffs);
    return diffs
      .map(([op, data]: [number, string]) => {
        const escaped = data
          .replace(/&/g, "&amp;")
          .replace(/</g, "&lt;")
          .replace(/>/g, "&gt;");
        if (op === DiffMatchPatch.DIFF_INSERT) return `<span class="diff-ins">${escaped}</span>`;
        if (op === DiffMatchPatch.DIFF_DELETE) return `<span class="diff-del">${escaped}</span>`;
        return escaped;
      })
      .join("");
  }, [original, rewritten]);

  return (
    <div
      className="text-sm leading-relaxed text-slate-700"
      // diff-match-patch 输出已转义，安全。
      dangerouslySetInnerHTML={{ __html: html }}
    />
  );
}
