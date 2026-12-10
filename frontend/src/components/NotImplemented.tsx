import { Panel } from "./Panel";

export interface PlannedSpec { phase: number; summary: string; capabilities: string[]; endpoints?: string[]; dependsOn?: string[] }

/**
 * Honest placeholder. Rendered ONLY for modules that do not exist yet; it states what is missing,
 * when it is scheduled and the intended API contract. It never displays fabricated data.
 */
export function NotImplemented({ title, spec }: { title: string; spec: PlannedSpec }) {
  return (
    <Panel title={`${title} — not implemented`} right={<span className="text-uncertain normal-case tracking-normal">Scheduled: Phase {spec.phase}</span>} className="max-w-3xl">
      <p className="text-fg mb-3">{spec.summary}</p>
      <h4 className="text-[10.5px] uppercase tracking-[0.14em] text-fg-dim mb-1.5">Planned capabilities</h4>
      <ul className="list-disc pl-4 space-y-0.5 text-fg-dim mb-3">{spec.capabilities.map((c) => <li key={c}>{c}</li>)}</ul>
      {spec.endpoints && (<>
        <h4 className="text-[10.5px] uppercase tracking-[0.14em] text-fg-dim mb-1.5">API contract (docs/API_CONTRACTS.md)</h4>
        <ul className="font-mono text-[11.5px] text-cyan-atlas/80 mb-3 space-y-0.5">{spec.endpoints.map((e) => <li key={e}>{e}</li>)}</ul>
      </>)}
      {spec.dependsOn && <p className="text-fg-faint text-[12px]">Depends on: {spec.dependsOn.join(", ")}</p>}
      <p className="mt-3 pt-3 border-t border-line text-fg-faint text-[12px]">
        No data is shown here on purpose: ATLAS does not display placeholder statistics. See PROJECT_STATUS.md.
      </p>
    </Panel>
  );
}
