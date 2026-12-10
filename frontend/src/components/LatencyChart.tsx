import * as d3 from "d3";
import { useEffect, useRef } from "react";
import type { Histogram } from "../lib/types";

/** Horizontal p50/p95/p99 bars per route, drawn from live server-side histograms. */
export function LatencyChart({ data }: { data: Record<string, Histogram> }) {
  const ref = useRef<SVGSVGElement>(null);
  const rows = Object.entries(data).filter(([k]) => k.startsWith("http.latency.")).map(([k, h]) => ({ route: k.replace("http.latency.", ""), ...h }))
    .sort((a, b) => b.count - a.count).slice(0, 8);

  useEffect(() => {
    const svg = d3.select(ref.current);
    svg.selectAll("*").remove();
    if (!rows.length) return;
    const W = 640, rowH = 26, M = { l: 220, r: 150, t: 14, b: 4 }, H = M.t + rows.length * rowH + M.b;
    svg.attr("viewBox", `0 0 ${W} ${H}`);
    const max = Math.max(1, d3.max(rows, (r) => r.p99_ms) ?? 1);
    const x = d3.scaleSqrt().domain([0, max]).range([0, W - M.l - M.r]);
    const g = svg.append("g").attr("transform", `translate(${M.l},${M.t})`);
    rows.forEach((r, i) => {
      const y = i * rowH;
      svg.append("text").attr("x", M.l - 8).attr("y", M.t + y + 12).attr("text-anchor", "end").attr("fill", "#8696a7").attr("font-size", 10.5).attr("font-family", "monospace").text(r.route.length > 34 ? "…" + r.route.slice(-33) : r.route);
      g.append("rect").attr("x", 0).attr("y", y + 3).attr("height", 5).attr("width", x(r.p99_ms)).attr("fill", "#f0505c").attr("opacity", 0.55);
      g.append("rect").attr("x", 0).attr("y", y + 3).attr("height", 5).attr("width", x(r.p95_ms)).attr("fill", "#f5a524").attr("opacity", 0.8);
      g.append("rect").attr("x", 0).attr("y", y + 3).attr("height", 5).attr("width", x(r.p50_ms)).attr("fill", "#2dd4ee");
      g.append("text").attr("x", x(r.p99_ms) + 6).attr("y", y + 9).attr("fill", "#c8d3de").attr("font-size", 10).attr("font-family", "monospace").text(`${r.p95_ms.toFixed(1)}ms · n=${r.count}`);
    });
  }, [rows]);

  if (!rows.length) return <p className="text-fg-faint text-[12px] italic">No requests recorded yet.</p>;
  return (
    <div>
      <svg ref={ref} role="img" aria-label="Request latency percentiles by route" className="w-full" />
      <div className="flex gap-4 text-[10.5px] text-fg-dim mt-1">
        <span><i className="inline-block w-2 h-2 bg-cyan-atlas mr-1" />p50</span>
        <span><i className="inline-block w-2 h-2 bg-uncertain mr-1" />p95</span>
        <span><i className="inline-block w-2 h-2 bg-anomaly/60 mr-1" />p99</span>
        <span className="ml-auto">in-process reservoir, last ≤2048 samples/route</span>
      </div>
    </div>
  );
}
