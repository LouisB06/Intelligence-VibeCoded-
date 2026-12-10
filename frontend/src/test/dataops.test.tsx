import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { IngestPanel } from "../components/IngestPanel";
import { ResolutionPanel } from "../components/ResolutionPanel";
import { useAuth } from "../stores/auth";

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const me = (permissions: string[]) => useAuth.setState({ token: "t", me: { id: "1", username: "a", role: "analyst", permissions } });
afterEach(() => { vi.restoreAllMocks(); useAuth.setState({ token: null, me: null }); });

const job = { id: "j1", status: "SUCCEEDED", source: "gleif/lei-records", dataset: "gleif-open-data", dataset_id: "d1", records_total: 300, records_accepted: 298, records_rejected: 2,
  records_duplicate: 0, quality_score: 0.9743, started_at: null, finished_at: null, duration_s: 4.4, throughput_rps: 68.2, error_summary: null, created_at: "2026-12-10T14:00:00Z" };

describe("IngestPanel", () => {
  it("renders live job figures from the API and starts a GLEIF collection", async () => {
    me(["ingest:run", "dataset:read"]);
    const f = vi.spyOn(globalThis, "fetch").mockImplementation(async (url, init) => {
      if (String(url).includes("/collect/gleif")) return json({ job_id: "j2" }, 202);
      void init; return json({ items: [job] });
    });
    render(<IngestPanel />);
    expect(await screen.findByText("298 / 300")).toBeInTheDocument();
    expect(screen.getByText("0.974")).toBeInTheDocument();
    expect(screen.getByText("68.2")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Load real data/ }));
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("GLEIF collection started"));
    const call = f.mock.calls.find((c) => String(c[0]).includes("/collect/gleif"))!;
    expect(JSON.parse((call[1] as RequestInit).body as string)).toEqual({ country: "GB", max_records: 500 });
  });

  it("hides the actions for roles without ingest:run and shows an empty state", async () => {
    me(["dataset:read"]);
    vi.spyOn(globalThis, "fetch").mockResolvedValue(json({ items: [] }));
    render(<IngestPanel />);
    expect(await screen.findByText(/No ingestion jobs yet/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Load real data/ })).toBeNull();
    expect(screen.getByText(/requires ingest:run/)).toBeInTheDocument();
  });

  it("surfaces API errors instead of failing silently", async () => {
    me(["ingest:run"]);
    vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => String(url).includes("/collect/") ? json({ title: "Forbidden", detail: "host not allowed" }, 403) : json({ items: [] }));
    render(<IngestPanel />);
    await userEvent.click(await screen.findByRole("button", { name: /Load real data/ }));
    expect(await screen.findByText("host not allowed")).toBeInTheDocument();
  });
});

const cand = { id: "c1", status: "PENDING", posterior: 0.973, score: 5, model_version: "v", decision_note: null,
  a: { id: "a", type: "Person", name: "Ann Archer", attributes: { email: "ann@x.test" }, origin: "SYNTHETIC", epistemic_status: "UNKNOWN", dataset_id: "d1" },
  b: { id: "b", type: "Person", name: "Anne Archer", attributes: {}, origin: "SYNTHETIC", epistemic_status: "UNKNOWN", dataset_id: "d1" } };

function mockEr() {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (url, init) => {
    const u = String(url);
    if (u.endsWith("/datasets")) return json({ items: [{ id: "d1", name: "synthetic-core", origin: "SYNTHETIC", classification: "U", description: "" }] });
    if (u.includes("/resolution/candidates/c1/decision")) return json({ ok: 1 });
    if (u.includes("/resolution/candidates/c1")) return json({ ...cand, explanation: { summary: "Posterior 0.973 …", prior: 0.1, total_weight_log2: 5, model_version: "v", caveats: ["Field independence is assumed"],
      fields: [{ field: "email", a: "ann@x.test", b: null, level: null, label: "missing on at least one side", m: null, u: null, weight_log2: 0, effect: "no evidence" },
        { field: "person_name", a: "Ann Archer", b: "Anne Archer", level: 2, label: "close", m: 0.4, u: 0.001, weight_log2: 8.6, effect: "supports match" }] } });
    if (u.includes("/resolution/candidates")) return json({ items: [cand] });
    void init; return json({});
  });
}

describe("ResolutionPanel", () => {
  it("shows evidence per field and lets a reviewer confirm", async () => {
    me(["entity:read", "entity:resolve", "entity:merge:approve"]);
    const f = mockEr();
    render(<ResolutionPanel />);
    await userEvent.click(await screen.findByText(/Ann Archer/));
    expect(await screen.findByText("+8.6")).toBeInTheDocument();
    expect(screen.getByText("missing on at least one side")).toBeInTheDocument();
    expect(screen.getByText(/Field independence is assumed/)).toBeInTheDocument();
    expect(screen.getAllByText("SYNTHETIC").length).toBeGreaterThan(0);
    await userEvent.click(screen.getByRole("button", { name: "Confirm same entity" }));
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent(/audit log/));
    const call = f.mock.calls.find((c) => String(c[0]).includes("/decision"))!;
    expect(JSON.parse((call[1] as RequestInit).body as string)).toEqual({ decision: "CONFIRM" });
  });

  it("does not offer a merge to an analyst", async () => {
    me(["entity:read", "entity:resolve"]);
    mockEr();
    render(<ResolutionPanel />);
    await userEvent.click(await screen.findByText(/Ann Archer/));
    expect(await screen.findByRole("button", { name: "Not the same" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Confirm same entity" })).toBeNull();
    expect(screen.getByText(/requires the reviewer role/)).toBeInTheDocument();
  });
});

describe("ResolutionPanel dataset switching", () => {
  it("ignores a slow response for a dataset that is no longer selected", async () => {
    me(["entity:read", "entity:resolve"]);
    let releaseFirst: (r: Response) => void = () => {};
    let calls = 0;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
      const u = String(url);
      if (u.endsWith("/datasets")) return json({ items: [{ id: "d1", name: "one", origin: "SOURCE", classification: "U", description: "" }, { id: "d2", name: "two", origin: "SOURCE", classification: "U", description: "" }] });
      if (u.includes("dataset_id=d1")) { calls++; return new Promise<Response>((res) => { releaseFirst = res; }); }
      if (u.includes("dataset_id=d2")) return json({ items: [] });
      return json({});
    });
    render(<ResolutionPanel />);
    await waitFor(() => expect(calls).toBe(1));
    await userEvent.selectOptions(screen.getByLabelText("Dataset"), "d2");
    expect(await screen.findByText(/No pending candidates/)).toBeInTheDocument();
    releaseFirst(json({ items: [cand] })); // stale response arrives late
    await new Promise((r) => setTimeout(r, 30));
    expect(screen.queryByText(/Ann Archer/)).toBeNull();
  });
});
