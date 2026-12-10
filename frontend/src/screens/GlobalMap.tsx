import * as d3 from "d3";
import { feature } from "topojson-client";
import type { GeometryCollection, Topology } from "topojson-specification";
import { useEffect, useRef, useState } from "react";
import { Empty, Panel } from "../components/Panel";
import { api, ApiError } from "../lib/api";
import type { GeoFeature } from "../lib/types";

/**
 * Equirectangular plot of Location entities that carry coordinates in the data, over bundled Natural Earth 1:110m country
 * outlines (public domain, via the world-atlas package). Outlines are context only; they are low-resolution and say nothing
 * about the data. Tile maps, clustering and event layers are not built (see PROJECT_STATUS.md).
 */
export function GlobalMap() {
  const ref = useRef<SVGSVGElement>(null);
  const [feats, setFeats] = useState<GeoFeature[] | null>(null);
  const [land, setLand] = useState<GeoJSON.FeatureCollection | null>(null);
  const [hover, setHover] = useState<GeoFeature | null>(null);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    api<{ features: GeoFeature[] }>("/map/features").then((r) => setFeats(r.features)).catch((e) => setErr(e instanceof ApiError ? e.message : "failed to load"));
  }, []);

  useEffect(() => {
    import("world-atlas/countries-110m.json").then((m) => {
      const topo = (m.default ?? m) as unknown as Topology<{ countries: GeometryCollection }>;
      setLand(feature(topo, topo.objects.countries) as unknown as GeoJSON.FeatureCollection);
    }).catch(() => setLand(null)); // basemap is optional; points still render
  }, []);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const svg = d3.select(el);
    svg.selectAll("*").remove();
    if (!feats?.length) return;
    const W = 960, H = 480;
    svg.attr("viewBox", `0 0 ${W} ${H}`);
    const proj = d3.geoEquirectangular().fitSize([W, H], { type: "Sphere" } as d3.GeoPermissibleObjects);
    const path = d3.geoPath(proj);
    const root = svg.append("g");
    svg.call(d3.zoom<SVGSVGElement, unknown>().scaleExtent([1, 30]).on("zoom", (ev) => root.attr("transform", ev.transform.toString())));
    root.append("path").datum({ type: "Sphere" } as d3.GeoPermissibleObjects).attr("d", path).attr("fill", "#0b1220").attr("stroke", "#334155");
    if (land) root.append("path").datum(land as d3.GeoPermissibleObjects).attr("d", path).attr("fill", "#162033").attr("stroke", "#2b3a52").attr("stroke-width", 0.4);
    root.append("path").datum(d3.geoGraticule10()).attr("d", path).attr("fill", "none").attr("stroke", "#1e293b").attr("stroke-width", 0.5);
    root.append("g").selectAll("circle").data(feats).join("circle")
      .attr("cx", (f) => proj(f.geometry.coordinates)?.[0] ?? 0).attr("cy", (f) => proj(f.geometry.coordinates)?.[1] ?? 0)
      .attr("r", 3).attr("fill", "#6ee7b7").attr("fill-opacity", 0.75).attr("stroke", (f) => (f.properties.origin === "SOURCE" ? "#0b1220" : "#f8fafc"))
      .attr("stroke-width", 0.6).on("mouseenter", (_, f) => setHover(f)).on("mouseleave", () => setHover(null));
  }, [feats, land]);

  const synth = feats?.filter((f) => f.properties.origin !== "SOURCE").length ?? 0;
  return (
    <div className="grid gap-4 grid-cols-12 auto-rows-min">
      <header className="col-span-12"><h1 className="text-[18px]">Global Map</h1>
        <p className="text-fg-faint text-[12px]">Location entities that have coordinates in the ingested data. Country outlines are Natural Earth 1:110m (context only). Clustering and event layers are not implemented yet.</p></header>
      <Panel title={feats ? `${feats.length.toLocaleString()} locations plotted` : "Locations"} className="col-span-12" bodyClass="p-2"
        right={<span className="text-[10.5px] text-fg-faint">{hover ? `${hover.properties.name}${hover.properties.country ? ` · ${hover.properties.country}` : ""} · ${hover.properties.origin}` : synth ? `${synth} SYNTHETIC (white outline)` : ""}</span>}>
        {err ? <div role="alert" className="text-anomaly text-[12px]">{err}</div> : !feats ? <Empty>Loading…</Empty> : feats.length === 0 ? <Empty>No Location entities with coordinates yet. Load data in Data Operations (synthetic data includes locations).</Empty> :
          <svg ref={ref} role="img" aria-label="Plot of location coordinates" className="w-full bg-ink-900/60 rounded-sm" />}
      </Panel>
    </div>
  );
}
