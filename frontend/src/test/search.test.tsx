import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Search } from "../screens/Search";

const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
afterEach(() => vi.restoreAllMocks());

describe("Search", () => {
  it("searches entity names, inspects provenance, and says what it is not", async () => {
    const urls: string[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
      const u = String(url); urls.push(u);
      if (u.includes("/provenance")) return json({ records: [{ source: "GLEIF", external_id: "L1", ingested_at: "2026-01-02T00:00:00Z", content_hash: "abcdef1234567890" }] });
      return json({ total: 1, items: [{ id: "e1", type: "Company", name: "Acme Ltd", attributes: { country: "GB" }, origin: "SOURCE", epistemic_status: "UNKNOWN", dataset_id: "d" }] });
    });
    render(<Search />);
    expect(screen.getByText(/full-text, fuzzy or semantic search/i)).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("query"), "acme");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    await userEvent.click(await screen.findByRole("button", { name: /Acme Ltd/ }));
    expect(await screen.findByText(/GLEIF · id L1/)).toBeInTheDocument();
    expect(urls.some((u) => u.includes("q=acme"))).toBe(true);
  });
});
