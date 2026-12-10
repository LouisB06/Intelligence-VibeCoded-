import * as d3 from "d3";
import { useEffect, useRef } from "react";
import type { GEdge, GNode } from "../lib/types";

const TYPE_COLOR: Record<string, string> = {
  Person: "#7dd3fc", Company: "#a78bfa", Organisation: "#c4b5fd", Supplier: "#f0abfc", Location: "#6ee7b7", Asset: "#fcd34d",
  Event: "#fda4af", Document: "#cbd5e1", Infrastructure: "#fdba74", Transaction: "#94a3b8",
};
// Edge colour encodes epistemic status (never decorative): see Badges.tsx.
const EPI_COLOR: Record<string, string> = { VERIFIED: "#34d399", INFERRED: "#60a5fa", HYPOTHESIS: "#fbbf24", UNKNOWN: "#64748b" };
export const typeColor = (t: string) => TYPE_COLOR[t] ?? "#94a3b8";
export const epiColor = (s: string) => EPI_COLOR[s] ?? "#64748b";

interface Props { nodes: GNode[]; edges: GEdge[]; centre: string | null; selected: string | null; onSelect: (id: string) => void; onCentre: (id: string) => void }

/** Force-directed layout. Data comes from the API; the simulation only decides positions. */
export function GraphCanvas({ nodes, edges, centre, selected, onSelect, onCentre }: Props) {
  const ref = useRef<SVGSVGElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const svg = d3.select(el);
    svg.selectAll("*").remove();
    if (!nodes.length) return;
    const W = 900, H = 560;
    svg.attr("viewBox", `0 0 ${W} ${H}`);
    const ns = nodes.map((n) => ({ ...n })) as (GNode & d3.SimulationNodeDatum)[];
    const idx = new Map(ns.map((n) => [n.id, n]));
    const es = edges.filter((e) => idx.has(String(e.source)) && idx.has(String(e.target))).map((e) => ({ ...e, source: String(e.source), target: String(e.target) }));
    const root = svg.append("g");
    svg.call(d3.zoom<SVGSVGElement, unknown>().scaleExtent([0.3, 4]).on("zoom", (ev) => root.attr("transform", ev.transform.toString())));
    const link = root.append("g").selectAll("line").data(es).join("line")
      .attr("stroke", (e) => epiColor(e.epistemic_status)).attr("stroke-width", 1.4).attr("stroke-opacity", 0.8)
      .attr("stroke-dasharray", (e) => (e.valid_to ? "4 3" : null));
    link.append("title").text((e) => `${e.type} · ${e.epistemic_status}${e.valid_from ? ` · from ${e.valid_from.slice(0, 10)}` : ""}${e.valid_to ? ` to ${e.valid_to.slice(0, 10)}` : ""}`);
    const node = root.append("g").selectAll("g").data(ns).join("g").style("cursor", "pointer")
      .on("click", (_, n) => onSelect(n.id)).on("dblclick", (_, n) => onCentre(n.id));
    node.append("circle").attr("r", (n) => (n.id === centre ? 11 : 8)).attr("fill", (n) => typeColor(n.type))
      .attr("stroke", (n) => (n.id === selected ? "#22d3ee" : n.origin === "SOURCE" ? "#0b1220" : "#f8fafc"))
      .attr("stroke-width", (n) => (n.id === selected ? 3 : n.origin === "SOURCE" ? 1 : 1.5))
      .attr("stroke-dasharray", (n) => (n.origin === "SOURCE" ? null : "2 2")); // dashed ring = SYNTHETIC / SIMULATED
    node.append("title").text((n) => `${n.name} (${n.type}) · ${n.origin}`);
    node.append("text").text((n) => (n.name.length > 22 ? n.name.slice(0, 21) + "…" : n.name)).attr("x", 12).attr("y", 4).attr("font-size", 10).attr("fill", "#cbd5e1");
    const sim = d3.forceSimulation(ns).force("link", d3.forceLink(es).id((d) => (d as GNode).id).distance(70)).force("charge", d3.forceManyBody().strength(-220))
      .force("center", d3.forceCenter(W / 2, H / 2)).force("collide", d3.forceCollide(16)).stop();
    for (let i = 0; i < 200; i++) sim.tick(); // settle deterministically; no endless animation
    link.attr("x1", (e) => (e.source as unknown as d3.SimulationNodeDatum).x ?? 0).attr("y1", (e) => (e.source as unknown as d3.SimulationNodeDatum).y ?? 0)
      .attr("x2", (e) => (e.target as unknown as d3.SimulationNodeDatum).x ?? 0).attr("y2", (e) => (e.target as unknown as d3.SimulationNodeDatum).y ?? 0);
    node.attr("transform", (n) => `translate(${n.x ?? 0},${n.y ?? 0})`);
    return () => { sim.stop(); };
  }, [nodes, edges, centre, selected, onSelect, onCentre]);
  return <svg ref={ref} role="img" aria-label="Entity relationship graph" className="w-full h-[560px] bg-ink-900/60 rounded-sm" />;
}
