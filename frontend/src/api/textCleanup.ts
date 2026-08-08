// 与后端 services/text_cleanup.py 对应的前端共享清理逻辑。
// v1.0 边界收敛：此前 mock.ts 与 ComparePage.tsx 各自维护一份相同实现。

export function stripLegacyMockPrefix(text: string): string {
  return text.replace(/^\[Mock rewritten\]\[[^\]]+\]\[[^\]]+\]\s*/, "").trim();
}
