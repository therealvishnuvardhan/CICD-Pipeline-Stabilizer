import type { ReactNode } from "react";

export function PageHeader({
  title,
  description,
  actions,
}: {
  title: string;
  description?: string;
  actions?: ReactNode;
}) {
  return (
    <header data-enter className="mb-5 flex flex-col gap-3 md:flex-row md:items-end md:justify-between">
      <div>
        <p className="mb-2 font-mono text-[11px] text-muted">
          <span className="text-ink">~/stabilizer</span> / {title.toLowerCase()}
        </p>
        <h1 className="text-[clamp(29px,3.35vw,46px)] leading-[1.03] font-extrabold tracking-[-0.06em]">{title}</h1>
        {description && <p className="mt-2 text-[13px] text-muted">{description}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </header>
  );
}
