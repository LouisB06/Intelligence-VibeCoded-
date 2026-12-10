import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Discovery } from "../screens/Discovery";
import { useAuth } from "../stores/auth";

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
afterEach(() => { vi.restoreAllMocks(); useAuth.setState({ token: null, me: null }); });

const anomaly = { id: "an1", method: "ownership_cycle", severity: "HIGH", status: "NEW", origin: "SYNTHETIC", explanation: "3 entities own each other in a circle", entities: [{ id: "e1", name: "Shell Co" }], n_entities: 3, observations: [{ members: 3 }], detected_at: "2026-01-01T00:00:00Z", reviewed_by: null, note: null, confidence: null, confidence_method: null };

function mock(calls: { url: string; init?: RequestInit }[]) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (url, init) => {
    const u = String(url); calls.push({ url: u, init });
    if (u.includes("/anomalies/an1/action")) return json({ ...anomaly, status: "DISMISSED" });
    if (u.includes("/anomalies")) return json({ total: 1, items: [anomaly], methods: ["ownership_cycle"] });
    if (u.includes("/discovery/evaluation")) return json({ basis: "planted anomalies in SYNTHETIC data", items: [{ metric: "hub_director:recall", planted: 5, found: 5, recall: 1, flagged: 52, flagged_touching_planted: 5, precision: 0.096 }] });
    if (u.includes("/datasets")) return json({ items: [{ id: "d1", name: "demo", origin: "SYNTHETIC", classification: "x", description: "" }] });
    return json({});
  });
}
const asAnalyst = () => useAuth.setState({ token: "t", me: { id: "u", username: "a", role: "analyst", permissions: ["anomaly:review", "entity:read"] } as never });

describe("Discovery", () => {
  it("lists anomalies with the not-wrongdoing caveat, no confidence, and honest evaluation", async () => {
    asAnalyst(); mock([]);
    render(<Discovery />);
    expect(await screen.findByText(/3 entities own each other/)).toBeInTheDocument();
    expect(screen.getByText(/Unusual is not wrongdoing/)).toBeInTheDocument();
    expect(await screen.findByText("10%")).toBeInTheDocument(); // precision shown, not hidden
    expect(screen.getByText(/planted anomalies in SYNTHETIC data/)).toBeInTheDocument();
    expect(screen.queryByText(/confidence:/i)).toBeNull();
  });

  it("dismisses an anomaly through the audited action endpoint", async () => {
    asAnalyst(); const calls: { url: string; init?: RequestInit }[] = []; mock(calls);
    render(<Discovery />);
    await userEvent.click(await screen.findByRole("button", { name: "Dismiss" }));
    await waitFor(() => expect(calls.some((c) => c.url.includes("/anomalies/an1/action") && String(c.init?.body).includes("DISMISS"))).toBe(true));
  });

  it("hides review actions from users without anomaly:review", async () => {
    useAuth.setState({ token: "t", me: { id: "u", username: "v", role: "viewer", permissions: ["entity:read"] } as never }); mock([]);
    render(<Discovery />);
    await screen.findByText(/3 entities own each other/);
    expect(screen.queryByRole("button", { name: "Dismiss" })).toBeNull();
    expect(screen.getByRole("button", { name: "Run detectors" })).toBeDisabled();
  });
});
