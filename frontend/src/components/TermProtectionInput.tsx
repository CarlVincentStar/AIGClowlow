import { Badge, Textarea } from "./ui";

export function parseTerms(input: string): string[] {
  const seen = new Set<string>();
  return input
    .split(/[\n,，;；、]+/)
    .map((item) => item.trim().replace(/\s+/g, " "))
    .filter(Boolean)
    .filter((item) => {
      if (seen.has(item)) return false;
      seen.add(item);
      return true;
    })
    .slice(0, 50);
}

export function TermProtectionInput({
  value,
  onChange,
}: {
  value: string;
  onChange: (value: string) => void;
}) {
  const terms = parseTerms(value);
  return (
    <div className="space-y-2">
      <Textarea
        value={value}
        onChange={(event) => onChange(event.target.value)}
        rows={3}
        placeholder="每行一个术语，例如：DID模型、全要素生产率、政策冲击"
      />
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone="neutral">已识别 {terms.length} 个</Badge>
        {terms.slice(0, 8).map((term) => (
          <Badge key={term} tone="brand">
            {term}
          </Badge>
        ))}
      </div>
      <p className="text-xs text-slate-500">术语只用于保持专业表达一致，不会写入导出包之外的日志。</p>
    </div>
  );
}
