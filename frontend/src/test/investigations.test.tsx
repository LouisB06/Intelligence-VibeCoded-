import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Investigations } from "../screens/Investigations";
import { useAuth } from "../stores/auth";

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
afterEach(() => { vi.restoreAllMocks(); useAuth.setState({ token: null, me: null }); });

const detail = (status: string, creator = "creator") => ({ id: "i1", title: "Case 1", objective: "look", status, created_by: creator, dataset_scope: ["d"], tasks: [
  { id: "t1", agent: "graph_explorer", tool: "graph.neighbourhood", status: "SUCCEEDED", depends_on: [], attempts: 1, requires_approval: false, approved_by: null, error: null, result: {} },
  { id: "t2", agent: "escalation_officer", tool: "anomaly.escalate", status: "AWAITING_APPROVAL", depends_on: [], attempts: 0, requires_approval: true, approved_by: null, error: null, result: null }] });
const findings = { claims: [{ text: "Alpha has 2 direct relationships", method: "graph", epistemic: "UNKNOWN", evidence_ids: ["e1"], agent: "graph_explorer" }], rejected: [{ reason: "no evidence cited", text: "x" }],
  summary: { outcome: "FINDINGS", information_gaps: ["no pending duplicate candidates"], statement: "None is VERIFIED", accepted_claims: 1, rejected_claims: 1 }, hypotheses: [] };

function mock(calls: { url: string; body?: string }[]) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (url, init) => {
    const u = String(url); calls.push({ url: u, body: init?.body as string });
    if (u.endsWith("/decision")) return json(detail("COMPLETED"));
    if (u.endsWith("/findings")) return json(findings);
    if (u.endsWith("/evidence")) return json({ items: [{ id: "e1", kind: "OBSERVATION", excerpt: "graph neighbourhood of Alpha", created_by: "agent:graph_explorer" }] });
    if (u.endsWith("/investigations/i1")) return json(detail("AWAITING_APPROVAL"));
    if (u.endsWith("/investigations")) return json({ items: [{ id: "i1", title: "Case 1", status: "AWAITING_APPROVAL" }] });
    if (u.includes("/datasets")) return json({ items: [{ id: "d", name: "demo", origin: "SYNTHETIC", classification: "x", description: "" }] });
    return json({});
  });
}
const as = (role: string, perms: string[], id = "me") => useAuth.setState({ token: "t", me: { id, username: role, role, permissions: perms } as never });

describe("Investigations", () => {
  it("shows findings with evidence counts, rejected claims, gaps and the not-verified statement", async () => {
    as("reviewer", ["investigation:write", "agent:approve", "entity:read"]); mock([]);
    render(<Investigations />);
    await userEvent.click(await screen.findByRole("button", { name: /Case 1/ }));
    expect(await screen.findByText("Alpha has 2 direct relationships")).toBeInTheDocument();
    expect(screen.getByText(/None is VERIFIED/)).toBeInTheDocument();
    expect(screen.getByText(/1 claim\(s\) rejected by the evidence gate: no evidence cited/)).toBeInTheDocument();
    expect(screen.getByText("no pending duplicate candidates")).toBeInTheDocument();
    expect(screen.getByText(/graph neighbourhood of Alpha/)).toBeInTheDocument();
  });

  it("lets an authorised non-creator approve a consequential task", async () => {
    as("reviewer", ["investigation:write", "agent:approve", "entity:read"]); const calls: { url: string; body?: string }[] = []; mock(calls);
    render(<Investigations />);
    await userEvent.click(await screen.findByRole("button", { name: /Case 1/ }));
    await userEvent.click(await screen.findByRole("button", { name: "Approve" }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/tasks/t2/decision") && c.body?.includes("APPROVE"))).toBe(true));
  });

  it("hides approve for the creator and for users without agent:approve", async () => {
    as("analyst", ["investigation:write", "entity:read"], "creator"); mock([]);
    render(<Investigations />);
    await userEvent.click(await screen.findByRole("button", { name: /Case 1/ }));
    expect(await screen.findByText("needs another reviewer")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
  });
});
