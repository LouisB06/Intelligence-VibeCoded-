import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "../lib/api";
import { useAuth } from "../stores/auth";

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

describe("api client", () => {
  beforeEach(() => { sessionStorage.clear(); useAuth.setState({ token: null, me: null }); });
  afterEach(() => vi.restoreAllMocks());

  it("sends the bearer token", async () => {
    useAuth.setState({ token: "tok" });
    const f = vi.spyOn(globalThis, "fetch").mockResolvedValue(json(200, { ok: 1 }));
    await api("/x");
    expect(new Headers((f.mock.calls[0]![1] as RequestInit).headers).get("Authorization")).toBe("Bearer tok");
    expect(f.mock.calls[0]![0]).toBe("/api/v1/x");
  });

  it("maps problem+json errors", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(json(422, { title: "Validation failed", detail: "bad", request_id: "r1", errors: [{ path: "a" }] }));
    await expect(api("/x")).rejects.toMatchObject({ status: 422, title: "Validation failed", message: "bad", requestId: "r1" });
  });

  it("logs out on 401 when a session existed", async () => {
    useAuth.setState({ token: "stale" }); sessionStorage.setItem("atlas.token", "stale");
    vi.spyOn(globalThis, "fetch").mockResolvedValue(json(401, { title: "Authentication required", detail: "expired" }));
    await expect(api("/x")).rejects.toBeInstanceOf(ApiError);
    expect(useAuth.getState().token).toBeNull();
    expect(sessionStorage.getItem("atlas.token")).toBeNull();
  });

  it("reports network failure as status 0", async () => {
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new TypeError("fail"));
    await expect(api("/x")).rejects.toMatchObject({ status: 0 });
  });
});

describe("auth store permissions", () => {
  it("can() reflects server-provided permissions only", () => {
    expect(useAuth.getState().can("system:read")).toBe(false);
    useAuth.setState({ me: { id: "1", username: "a", role: "admin", permissions: ["system:read"] } });
    expect(useAuth.getState().can("system:read")).toBe(true);
    expect(useAuth.getState().can("audit:read")).toBe(false);
  });
});
