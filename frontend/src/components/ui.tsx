// 共享展示型基础组件（v1.6 UI 打磨）：仅做视觉/排版统一，不含任何业务逻辑或接口调用。
// 各页面/组件复用这些原语以获得一致的色板、圆角、间距与禁用态。

import type {
  ButtonHTMLAttributes,
  HTMLAttributes,
  InputHTMLAttributes,
  ReactNode,
  TextareaHTMLAttributes,
} from "react";

type Tone = "brand" | "neutral" | "success" | "warning" | "danger" | "review";
type ButtonVariant = "solid" | "soft" | "outline" | "ghost";

export function cx(...classes: Array<string | false | null | undefined>): string {
  return classes.filter(Boolean).join(" ");
}

const toneClasses: Record<Tone, { solid: string; soft: string; outline: string; ghost: string; badge: string }> = {
  brand: {
    solid: "bg-brand-600 text-white hover:bg-brand-700 border-brand-600",
    soft: "bg-brand-50 text-brand-700 hover:bg-brand-100 border-brand-100",
    outline: "bg-white text-brand-700 hover:bg-brand-50 border-brand-200",
    ghost: "text-brand-700 hover:bg-brand-50 border-transparent",
    badge: "bg-brand-50 text-brand-700 ring-brand-100",
  },
  neutral: {
    solid: "bg-slate-900 text-white hover:bg-slate-800 border-slate-900",
    soft: "bg-slate-100 text-slate-700 hover:bg-slate-200 border-slate-100",
    outline: "bg-white text-slate-700 hover:bg-slate-50 border-slate-200",
    ghost: "text-slate-600 hover:bg-slate-100 border-transparent",
    badge: "bg-slate-100 text-slate-600 ring-slate-200",
  },
  success: {
    solid: "bg-emerald-600 text-white hover:bg-emerald-700 border-emerald-600",
    soft: "bg-emerald-50 text-emerald-700 hover:bg-emerald-100 border-emerald-100",
    outline: "bg-white text-emerald-700 hover:bg-emerald-50 border-emerald-200",
    ghost: "text-emerald-700 hover:bg-emerald-50 border-transparent",
    badge: "bg-emerald-50 text-emerald-700 ring-emerald-100",
  },
  warning: {
    solid: "bg-amber-600 text-white hover:bg-amber-700 border-amber-600",
    soft: "bg-amber-50 text-amber-700 hover:bg-amber-100 border-amber-100",
    outline: "bg-white text-amber-700 hover:bg-amber-50 border-amber-200",
    ghost: "text-amber-700 hover:bg-amber-50 border-transparent",
    badge: "bg-amber-50 text-amber-700 ring-amber-100",
  },
  danger: {
    solid: "bg-rose-600 text-white hover:bg-rose-700 border-rose-600",
    soft: "bg-rose-50 text-rose-700 hover:bg-rose-100 border-rose-100",
    outline: "bg-white text-rose-700 hover:bg-rose-50 border-rose-200",
    ghost: "text-rose-700 hover:bg-rose-50 border-transparent",
    badge: "bg-rose-50 text-rose-700 ring-rose-100",
  },
  review: {
    solid: "bg-violet-600 text-white hover:bg-violet-700 border-violet-600",
    soft: "bg-violet-50 text-violet-700 hover:bg-violet-100 border-violet-100",
    outline: "bg-white text-violet-700 hover:bg-violet-50 border-violet-200",
    ghost: "text-violet-700 hover:bg-violet-50 border-transparent",
    badge: "bg-violet-50 text-violet-700 ring-violet-100",
  },
};

export function Button({
  className,
  tone = "neutral",
  variant = "outline",
  size = "md",
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & {
  tone?: Tone;
  variant?: ButtonVariant;
  size?: "sm" | "md" | "lg";
}) {
  return (
    <button
      {...props}
      className={cx(
        "inline-flex min-h-9 items-center justify-center rounded-lg border font-medium transition disabled:cursor-not-allowed disabled:opacity-50",
        size === "sm" && "px-3 py-1.5 text-xs",
        size === "md" && "px-4 py-2 text-sm",
        size === "lg" && "px-5 py-2.5 text-sm",
        toneClasses[tone][variant],
        className,
      )}
    />
  );
}

export function Panel({
  className,
  subtle = false,
  ...props
}: HTMLAttributes<HTMLDivElement> & { subtle?: boolean }) {
  return (
    <section
      {...props}
      className={cx(
        "rounded-xl border p-5 shadow-sm",
        subtle ? "border-slate-200 bg-slate-50/70" : "border-slate-200 bg-white",
        className,
      )}
    />
  );
}

export function SectionHeader({
  title,
  eyebrow,
  description,
  action,
}: {
  title: string;
  eyebrow?: string;
  description?: string;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div className="min-w-0">
        {eyebrow && <p className="text-xs font-semibold uppercase tracking-wide text-brand-600">{eyebrow}</p>}
        <h2 className="text-base font-semibold text-slate-900">{title}</h2>
        {description && <p className="mt-1 text-sm leading-6 text-slate-500">{description}</p>}
      </div>
      {action}
    </div>
  );
}

export function Badge({
  className,
  tone = "neutral",
  ...props
}: HTMLAttributes<HTMLSpanElement> & { tone?: Tone }) {
  return (
    <span
      {...props}
      className={cx(
        "inline-flex items-center rounded-md px-2 py-0.5 text-xs font-medium ring-1 ring-inset",
        toneClasses[tone].badge,
        className,
      )}
    />
  );
}

export function FieldLabel({ className, ...props }: HTMLAttributes<HTMLSpanElement>) {
  return <span {...props} className={cx("text-xs font-medium text-slate-500", className)} />;
}

export function Input({ className, ...props }: InputHTMLAttributes<HTMLInputElement>) {
  return (
    <input
      {...props}
      className={cx(
        "w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 outline-none transition placeholder:text-slate-400 focus:border-brand-500 focus:ring-4 focus:ring-brand-100 disabled:bg-slate-50 disabled:text-slate-400",
        className,
      )}
    />
  );
}

export function Textarea({ className, ...props }: TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return (
    <textarea
      {...props}
      className={cx(
        "w-full rounded-lg border border-slate-300 bg-white p-3 text-sm text-slate-900 outline-none transition placeholder:text-slate-400 focus:border-brand-500 focus:ring-4 focus:ring-brand-100",
        className,
      )}
    />
  );
}
