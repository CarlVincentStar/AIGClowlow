import { useId, type KeyboardEvent } from "react";
import { cx } from "./ui";

export interface RadioCardOption<T extends string> {
  value: T;
  label: string;
  description?: string;
}

export function RadioCardGroup<T extends string>({
  legend,
  value,
  onChange,
  options,
  name,
  className,
}: {
  legend: string;
  value: T;
  onChange: (value: T) => void;
  options: RadioCardOption<T>[];
  name?: string;
  className?: string;
}) {
  const generatedName = useId();
  const groupName = name ?? generatedName;

  function handleArrowKey(event: KeyboardEvent<HTMLElement>) {
    if (!["ArrowLeft", "ArrowUp", "ArrowRight", "ArrowDown"].includes(event.key)) return;
    event.preventDefault();
    const values = options.map((option) => option.value);
    const current = values.indexOf(value);
    if (current < 0) return;
    const delta = event.key === "ArrowLeft" || event.key === "ArrowUp" ? -1 : 1;
    const next = values[(current + delta + values.length) % values.length];
    onChange(next);
    const input = event.currentTarget.querySelector<HTMLInputElement>(`input[value="${next}"]`);
    input?.focus();
  }

  return (
    <fieldset onKeyDown={handleArrowKey}>
      <legend className="text-xs font-medium text-slate-600">{legend}</legend>
      <div role="radiogroup" aria-label={legend} className={className} onKeyDown={handleArrowKey}>
        {options.map((option) => {
          const selected = value === option.value;
          return (
            <label
              key={option.value}
              className={cx(
                "flex cursor-pointer flex-col rounded-lg border p-3 text-left transition",
                selected
                  ? "border-brand-300 bg-brand-50 shadow-sm ring-2 ring-brand-100"
                  : "border-slate-200 bg-white hover:border-brand-200 hover:bg-brand-50/30",
              )}
            >
              <span className="flex items-start gap-2">
                <input
                  type="radio"
                  name={groupName}
                  value={option.value}
                  checked={selected}
                  onChange={() => onChange(option.value)}
                  className="mt-1"
                />
                <span className="min-w-0">
                  <span className="block text-sm font-medium text-slate-800">{option.label}</span>
                  {option.description && (
                    <span className="mt-0.5 block text-xs leading-5 text-slate-500">
                      {option.description}
                    </span>
                  )}
                </span>
              </span>
            </label>
          );
        })}
      </div>
    </fieldset>
  );
}
