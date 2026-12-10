import type { ReactNode } from "react";

export function Panel({ title, right, children, className = "", bodyClass = "p-3" }: {
  title: string; right?: ReactNode; children: ReactNode; className?: string; bodyClass?: string;
}) {
  return (
    <section className={`panel flex flex-col min-h-0 animate-fadeIn ${className}`}>
      <header className="panel-h shrink-0"><span>{title}</span>{right}</header>
      <div className={`min-h-0 flex-1 ${bodyClass}`}>{children}</div>
    </section>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="text-fg-faint text-[12px] italic py-1">{children}</p>;
}
