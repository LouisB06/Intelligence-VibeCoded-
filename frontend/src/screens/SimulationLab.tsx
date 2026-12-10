import { useCallback, useEffect, useState } from "react";
import { Empty, Panel } from "../components/Panel";
import { api, ApiError } from "../lib/api";
import type { SimResults, SimScenario } from "../lib/types";
import { useAuth } from "../stores/auth";

const sel = "h-7 px-2 bg-ink-800 border border-line-strong rounded-sm text-[12px]";
const btn = "h-7 px-2 border border-line-strong rounded-sm text-[12px] hover:bg-ink-700 disabled:opacity-40";
const pct = (x: number) => `${(x * 100).toFixed(1)}%`;

export function SimulationLab() {
  const can = useAuth((s) => s.can);
  const [list, setList] = useState<SimScenario[]>([]);
  const [cur, setCur] = useState<SimScenario | null>(null);
  const [res, setRes] = useState<SimResults | null>(null);
  const [name, setName] = useState("Hypothetical disruption");
  const [seed, setSeed] = useState(1);
  const [dis, setDis] = useState<string[]>([]);
  const [trials, setTrials] = useState(5000);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const fail = (e: unknown) => setErr(e instanceof ApiError ? e.message : "request failed");

  const refresh = useCallback(() => { api<{ items: SimScenario[] }>("/sim/scenarios").then((r) => setList(r.items)).catch(fail); }, []);
  useEffect(refresh, [refresh]);
  const pick = async (id: string) => { try { setCur(await api<SimScenario>(`/sim/scenarios/${id}`)); setRes(null); setErr(null); } catch (e) { fail(e); } };

  const create = async () => {
    setBusy(true);
    try {
      // network generation is seeded; the disruption list can only be chosen after the network exists, so create once without, then edit via a second scenario
      const s = await api<SimScenario>("/sim/scenarios", { method: "POST", body: JSON.stringify({ name, generate: { seed }, seed, disruptions: dis.map((n) => ({ node_id: n, p_fail: 1 })) }) });
      setCur(s); setRes(null); refresh();
    } catch (e) { fail(e); } finally { setBusy(false); }
  };
  const run = async () => {
    if (!cur) return; setBusy(true);
    try { setRes((await api<{ results: SimResults }>(`/sim/scenarios/${cur.id}/run`, { method: "POST", body: JSON.stringify({ trials }) })).results); setErr(null); } catch (e) { fail(e); } finally { setBusy(false); }
  };

  const nodes = cur?.network?.nodes ?? [];
  return (
    <div className="flex flex-col gap-3 h-full min-h-0">
      <h1 className="text-[18px]">Simulation Laboratory</h1>
      <p role="note" className="text-[12px] border border-yellow-500/50 text-yellow-200 rounded-sm px-2 py-1 max-w-3xl">
        SIMULATED — hypothetical scenarios on synthetic supply networks. Not a prediction of real-world events. Inputs (failure rates, recovery times) are scenario assumptions, not estimates from data.
      </p>
      {err && <p role="alert" className="text-red-400 text-[12px]">{err}</p>}
      <div className="grid grid-cols-[300px_1fr] gap-3 min-h-0 flex-1">
        <div className="flex flex-col gap-3 overflow-auto">
          <Panel title="New scenario">
            <div className="flex flex-col gap-2">
              <input aria-label="name" className={sel} value={name} onChange={(e) => setName(e.target.value)} />
              <label className="text-[11px] text-fg-dim">network seed <input aria-label="seed" type="number" className={`${sel} w-20 ml-1`} value={seed} onChange={(e) => setSeed(Number(e.target.value))} /></label>
              <p className="text-[11px] text-fg-faint">Pick a seed to generate a synthetic 4-tier network, run it as a baseline, then create variants that fail specific nodes (node ids look like T1N2).</p>
              <input aria-label="failed nodes" className={sel} placeholder="nodes to fail, e.g. T0N1,T1N2" value={dis.join(",")} onChange={(e) => setDis(e.target.value.split(",").map((x) => x.trim()).filter(Boolean))} />
              <button className={btn} disabled={busy || !can("sim:run") || name.length < 2} onClick={create}>Create scenario</button>
            </div>
          </Panel>
          <Panel title={`Scenarios (${list.length})`}>
            {list.length === 0 && <Empty>None yet.</Empty>}
            <ul>{list.map((s) => <li key={s.id}><button className="text-left text-[12px] w-full hover:bg-ink-700 px-1" onClick={() => pick(s.id)}>{s.name} <span className="text-fg-faint">{s.nodes} nodes · {s.disruptions.length} disrupted</span></button></li>)}</ul>
          </Panel>
        </div>
        <div className="flex flex-col gap-3 overflow-auto">
          {!cur ? <Panel title="Select a scenario"><Empty>Create or open a scenario.</Empty></Panel> : (<>
            <Panel title={`${cur.name} (seed ${cur.seed})`} right={<span className="flex gap-2 items-center"><label className="text-[11px]">trials <select aria-label="trials" className={sel} value={trials} onChange={(e) => setTrials(Number(e.target.value))}>{[1000, 5000, 20000].map((t) => <option key={t}>{t}</option>)}</select></label><button className={btn} disabled={busy || !can("sim:run")} onClick={run}>{busy ? "Running…" : "Run simulation"}</button></span>}>
              <p className="text-[11px] text-fg-dim">Nodes: {nodes.map((n) => n.id).join(" ")}. Disrupted: {cur.disruptions.map((d) => d.node_id).join(", ") || "none (baseline)"}.</p>
            </Panel>
            {res && (<>
              <Panel title="Delivery fraction (share of end nodes operational)">
                <p className="text-[12px]">Baseline {pct(res.delivery_fraction.baseline_mean)} → scenario <b>{pct(res.delivery_fraction.scenario_mean)}</b>; change <b>{pct(res.delivery_fraction.delta_mean)}</b> (95% CI {pct(res.delivery_fraction.delta_ci95[0])} to {pct(res.delivery_fraction.delta_ci95[1])}).</p>
                <p className="text-[11px] text-fg-faint">Scenario 5th/50th/95th percentile: {res.delivery_fraction.scenario_p5_p50_p95.map(pct).join(" / ")} · {res.trials} trials, seed {res.seed} · {res.delivery_fraction.ci_method}</p>
                <p className="text-[11px] mt-1">Restoration after disruption: median {res.restoration_days.median_given_down} d, 90th percentile {res.restoration_days.p90_given_down} d ({res.restoration_days.trials} event trials; {pct(res.restoration_days.share_with_any_sink_down_at_start)} start with an end node down).</p>
              </Panel>
              <div className="grid grid-cols-2 gap-3">
                <Panel title="Single points of failure" bodyClass="p-3">{res.single_points_of_failure.length === 0 ? <Empty>None: every node is redundant.</Empty> : <ul className="text-[11px]">{res.single_points_of_failure.map((s) => <li key={s.id}>{s.id} loses {s.sinks_lost}/{s.of_sinks} end nodes alone</li>)}</ul>}</Panel>
                <Panel title="Sensitivity (double a node's failure rate)" bodyClass="p-3"><ul className="text-[11px]">{res.sensitivity_one_at_a_time.map((s) => <li key={s.id}>{s.id}: delivery {pct(s.delivery_change)} (p {s.p_fail_from}→{s.p_fail_to})</li>)}</ul></Panel>
              </div>
              <Panel title="Most unavailable nodes" bodyClass="p-3"><table className="w-full text-[11px]"><thead><tr className="text-left text-fg-faint"><th>node</th><th>unavailable (95% CI)</th><th>baseline</th></tr></thead><tbody>{res.node_unavailability.slice(0, 10).map((n) => <tr key={n.id}><td>{n.id}{n.is_sink ? " (end)" : ""}</td><td>{pct(n.unavailable)} ({pct(n.unavailable_ci95[0])}–{pct(n.unavailable_ci95[1])})</td><td>{pct(n.baseline_unavailable)}</td></tr>)}</tbody></table></Panel>
              <Panel title="Assumptions" bodyClass="p-3"><ul className="list-disc ml-4 text-[11px]">{res.assumptions.map((a) => <li key={a}>{a}</li>)}</ul></Panel>
            </>)}
          </>)}
        </div>
      </div>
    </div>
  );
}
