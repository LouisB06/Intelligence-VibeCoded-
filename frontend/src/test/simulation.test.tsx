import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SimulationLab } from "../screens/SimulationLab";
import { useAuth } from "../stores/auth";

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
afterEach(() => { vi.restoreAllMocks(); useAuth.setState({ token: null, me: null }); });

const sc = { id: "s1", name: "Kill T0N1", seed: 1, nodes: 3, banner: "SIMULATED", disruptions: [{ node_id: "T0N1", p_fail: 1 }], network: { nodes: [{ id: "T0N1", name: "n", p_fail: 0.1, recovery_days: 5 }] } };
const res = { simulated: true, banner: "SIMULATED", seed: 1, trials: 5000, sinks: 2, nodes_total: 3,
  delivery_fraction: { baseline_mean: 0.95, scenario_mean: 0.5, delta_mean: -0.45, delta_ci95: [-0.47, -0.43], scenario_p5_p50_p95: [0.5, 0.5, 1], ci_method: "paired difference" },
  node_unavailability: [{ id: "T0N1", name: "n", unavailable: 1, unavailable_ci95: [0.99, 1], baseline_unavailable: 0.1, is_sink: false }],
  restoration_days: { trials: 500, share_with_any_sink_down_at_start: 0.4, median_given_down: 6.1, p90_given_down: 14, model: "m" },
  single_points_of_failure: [{ id: "T0N1", name: "n", sinks_lost: 1, of_sinks: 2 }], sensitivity_one_at_a_time: [], assumptions: ["node failures are independent"] };

describe("SimulationLab", () => {
  it("always carries the SIMULATED banner and shows uncertainty, SPOFs and assumptions after a run", async () => {
    useAuth.setState({ token: "t", me: { id: "u", username: "a", role: "analyst", permissions: ["sim:run", "entity:read"] } as never });
    vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
      const u = String(url);
      if (u.endsWith("/run")) return json({ results: res });
      if (u.endsWith("/sim/scenarios/s1")) return json(sc);
      if (u.endsWith("/sim/scenarios")) return json({ items: [sc] });
      return json({});
    });
    render(<SimulationLab />);
    expect(screen.getByRole("note")).toHaveTextContent(/Not a prediction of real-world events/);
    await userEvent.click(await screen.findByRole("button", { name: /Kill T0N1/ }));
    await userEvent.click(await screen.findByRole("button", { name: "Run simulation" }));
    expect(await screen.findByText(/95% CI -47.0% to -43.0%/)).toBeInTheDocument();
    expect(screen.getByText(/T0N1 loses 1\/2 end nodes alone/)).toBeInTheDocument();
    expect(screen.getByText("node failures are independent")).toBeInTheDocument();
  });

  it("disables running for users without sim:run", async () => {
    useAuth.setState({ token: "t", me: { id: "u", username: "v", role: "viewer", permissions: ["entity:read"] } as never });
    vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => String(url).endsWith("/sim/scenarios/s1") ? json(sc) : json({ items: [sc] }));
    render(<SimulationLab />);
    await userEvent.click(await screen.findByRole("button", { name: /Kill T0N1/ }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Run simulation" })).toBeDisabled());
    expect(screen.getByRole("button", { name: "Create scenario" })).toBeDisabled();
  });
});
