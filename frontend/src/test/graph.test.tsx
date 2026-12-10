import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { EntityGraph } from "../screens/EntityGraph";
import { GlobalMap } from "../screens/GlobalMap";
import { useAuth } from "../stores/auth";

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
afterEach(() => { vi.restoreAllMocks(); useAuth.setState({ token: null, me: null }); });

const sub = {
  nodes: [{ id: "a", type: "Company", name: "Alpha Ltd", origin: "SYNTHETIC", epistemic_status: "UNKNOWN", dataset_id: "d" },
    { id: "b", type: "Company", name: "Beta Ltd", origin: "SYNTHETIC", epistemic_status: "UNKNOWN", dataset_id: "d" }],
  edges: [{ id: "r1", type: "OWNS", source: "a", target: "b", valid_from: "2010-01-01T00:00:00Z", valid_to: "2015-01-01T00:00:00Z", recorded_at: "2020-01-01T00:00:00Z",
    superseded_at: null, confidence: null, confidence_method: null, epistemic_status: "INFERRED", origin: "SYNTHETIC", properties: {} }],
  truncated: false,
};

function mock(urls: string[] = []) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    const u = String(url); urls.push(u);
    if (u.includes("/graph/hubs")) return json({ items: [{ id: "a", name: "Alpha Ltd", type: "Company", origin: "SYNTHETIC", degree: 7 }] });
    if (u.includes("/graph/neighbourhood")) return json(sub);
    if (u.includes("/graph/timeline")) return json({ versions: [{ ...sub.edges[0], supersedes_id: null, current: true }] });
    return json({});
  });
}

describe("EntityGraph", () => {
  it("starts from live hubs, draws the neighbourhood and shows bitemporal edge details", async () => {
    const urls: string[] = []; mock(urls);
    render(<EntityGraph />);
    await userEvent.click(await screen.findByRole("button", { name: /Alpha Ltd 7/ }));
    expect(await screen.findByText(/2 nodes · 1 relationships/)).toBeInTheDocument();
    expect(screen.getByRole("img", { name: /relationship graph/i })).toBeInTheDocument();
    expect(screen.getByText("OWNS")).toBeInTheDocument();
    expect(screen.getByText(/valid 2010-01-01 → 2015-01-01 · recorded 2020-01-01/)).toBeInTheDocument();
    expect(screen.getAllByText("SYNTHETIC").length).toBeGreaterThan(0);
    await userEvent.click(screen.getByRole("button", { name: "Show full history" }));
    expect(await screen.findByText(/History — 1 versions/)).toBeInTheDocument();
  });

  it("sends the chosen valid/known dates and relationship-type filter to the API", async () => {
    const urls: string[] = []; mock(urls);
    render(<EntityGraph />);
    await userEvent.type(screen.getByLabelText("Valid at"), "2012-06-01");
    await userEvent.type(screen.getByLabelText("Known at"), "2021-01-01");
    await userEvent.type(screen.getByLabelText("Relationship types"), "OWNS");
    await userEvent.click(await screen.findByRole("button", { name: /Alpha Ltd 7/ }));
    await waitFor(() => expect(urls.some((u) => u.includes("/graph/neighbourhood"))).toBe(true));
    const u = decodeURIComponent(urls.filter((x) => x.includes("/graph/neighbourhood")).pop()!);
    expect(u).toContain("valid_at=2012-06-01T00:00:00Z");
    expect(u).toContain("known_at=2021-01-01T00:00:00Z");
    expect(u).toContain("types=OWNS");
  });

  it("surfaces API errors", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => String(url).includes("/graph/hubs") ? json({ items: [{ id: "a", name: "Alpha Ltd", type: "Company", origin: "SOURCE", degree: 1 }] })
      : json({ title: "Not found", detail: "entity not found" }, 404));
    render(<EntityGraph />);
    await userEvent.click(await screen.findByRole("button", { name: /Alpha Ltd/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("entity not found");
  });
});

describe("GlobalMap", () => {
  it("plots only returned features and says the outlines are context only", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(json({ features: [
      { type: "Feature", geometry: { type: "Point", coordinates: [-0.1, 51.5] }, properties: { id: "1", name: "Port", origin: "SYNTHETIC", country: "GB" } }] }));
    render(<GlobalMap />);
    expect(await screen.findByText("1 locations plotted")).toBeInTheDocument();
    expect(screen.getByText(/Natural Earth 1:110m \(context only\)\. Clustering and event layers are not implemented/)).toBeInTheDocument();
  });
  it("shows an honest empty state", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(json({ features: [] }));
    render(<GlobalMap />);
    expect(await screen.findByText(/No Location entities with coordinates yet/)).toBeInTheDocument();
  });
});
