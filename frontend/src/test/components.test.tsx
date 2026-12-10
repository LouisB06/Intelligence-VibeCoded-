import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { EpistemicBadge, OriginBadge, StatusDot } from "../components/Badges";
import { LatencyChart } from "../components/LatencyChart";
import { NotImplemented } from "../components/NotImplemented";
import { Shell, NAV } from "../components/Shell";
import { relTime } from "../lib/format";
import { CommandCentre } from "../screens/CommandCentre";
import { Login } from "../screens/Login";
import { useAuth } from "../stores/auth";
import { useSystem } from "../stores/system";

afterEach(() => { vi.restoreAllMocks(); useAuth.setState({ token: null, me: null }); });

describe("epistemic vocabulary", () => {
  it("renders all four statuses with explanatory titles", () => {
    render(<>{(["VERIFIED", "INFERRED", "HYPOTHESIS", "UNKNOWN"] as const).map((s) => <EpistemicBadge key={s} status={s} />)}</>);
    for (const s of ["VERIFIED", "INFERRED", "HYPOTHESIS", "UNKNOWN"]) expect(screen.getByText(s)).toHaveAttribute("title");
  });
  it("labels synthetic/simulated origins and hides plain source", () => {
    const { container, rerender } = render(<OriginBadge origin="SOURCE" />);
    expect(container).toBeEmptyDOMElement();
    rerender(<OriginBadge origin="SIMULATED" />);
    expect(screen.getByText("SIMULATED")).toHaveAttribute("title", expect.stringContaining("not a real-world prediction"));
  });
  it("status dot is accessible", () => { render(<StatusDot status="NOT_CONFIGURED" />); expect(screen.getByLabelText("NOT_CONFIGURED")).toBeInTheDocument(); });
});

describe("NotImplemented", () => {
  it("states phase and refuses to show data", () => {
    render(<NotImplemented title="X" spec={{ phase: 4, summary: "s", capabilities: ["c1"], endpoints: ["GET /a"] }} />);
    expect(screen.getByText(/not implemented/i)).toBeInTheDocument();
    expect(screen.getByText(/Phase 4/)).toBeInTheDocument();
    expect(screen.getByText(/does not display placeholder statistics/i)).toBeInTheDocument();
  });
});

describe("Shell navigation", () => {
  it("exposes all nine screens, none marked unbuilt", () => {
    useAuth.setState({ token: "t", me: { id: "1", username: "alice", role: "admin", permissions: [] } });
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response("{}", { status: 200 }));
    render(<MemoryRouter><Shell /></MemoryRouter>);
    expect(NAV).toHaveLength(9);
    for (const n of NAV) expect(screen.getByRole("link", { name: new RegExp(n.label) })).toBeInTheDocument();
    expect(screen.queryAllByTitle(/Not implemented/)).toHaveLength(0);
    expect(NAV.every((n) => n.phase === 0)).toBe(true);
  });
});

describe("LatencyChart", () => {
  it("shows an empty state, then draws from histograms", () => {
    const { rerender } = render(<LatencyChart data={{}} />);
    expect(screen.getByText(/No requests recorded/)).toBeInTheDocument();
    rerender(<LatencyChart data={{ "http.latency.GET /api/v1/x": { count: 3, mean_ms: 2, p50_ms: 1, p95_ms: 4, p99_ms: 5, buckets_le_ms: {} } }} />);
    expect(screen.getByRole("img", { name: /latency percentiles/i })).toBeInTheDocument();
  });
});

describe("CommandCentre reads live store state (no hardcoded figures)", () => {
  it("renders probe results and counters from the store", () => {
    useAuth.setState({ me: { id: "1", username: "a", role: "admin", permissions: ["system:read", "audit:read", "ontology:read"] } });
    useSystem.setState({
      services: [{ name: "database", status: "UP", latency_ms: 1.2, detail: "sqlite", required: true }, { name: "kafka", status: "NOT_CONFIGURED", latency_ms: null, detail: "", required: false }],
      metrics: { counters: { "http.status.2xx": 41, "http.status.5xx": 2 }, histograms: {} },
      queues: { ingestion_jobs_queued: 0, ingestion_jobs_running: 0, ingestion_jobs_failed: 3, agent_tasks_awaiting_approval: 0, agent_tasks_failed: 0, outbox_unprocessed: 0 },
      audit: [], ontology: null, lastUpdated: Date.now(),
    });
    render(<CommandCentre />);
    expect(screen.getByText("43")).toBeInTheDocument(); // 41 + 2 requests
    expect(screen.getByText("not configured")).toBeInTheDocument();
    expect(screen.getByText("3")).toBeInTheDocument();  // failed ingestion jobs
    expect(screen.getAllByText(/Not implemented — Phase/)).toHaveLength(4);
  });
});

describe("Login", () => {
  it("authenticates and stores the session", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(new Response(JSON.stringify({ access_token: "T", expires_in: 3600 }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ id: "1", username: "alice", role: "admin", permissions: [] }), { status: 200 }));
    render(<Login />);
    await userEvent.type(screen.getByLabelText(/username/i), "alice");
    await userEvent.type(screen.getByLabelText(/password/i), "pw");
    await userEvent.click(screen.getByRole("button", { name: /authenticate/i }));
    await vi.waitFor(() => expect(useAuth.getState().me?.username).toBe("alice"));
    expect(useAuth.getState().token).toBe("T");
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
  it("shows server error and keeps the user signed out", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ title: "Authentication required", detail: "incorrect username or password" }), { status: 401 }));
    render(<Login />);
    await userEvent.type(screen.getByLabelText(/username/i), "x");
    await userEvent.type(screen.getByLabelText(/password/i), "y");
    await userEvent.click(screen.getByRole("button", { name: /authenticate/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent("incorrect username or password");
    expect(useAuth.getState().token).toBeNull();
  });
});

describe("format", () => {
  it("relTime", () => { const now = Date.parse("2026-01-01T00:10:00Z"); expect(relTime("2026-01-01T00:09:30Z", now)).toBe("30s ago"); expect(relTime("2026-01-01T00:00:00Z", now)).toBe("10m ago"); });
});
