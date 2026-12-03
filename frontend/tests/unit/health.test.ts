import { afterEach, expect, it, vi } from "vitest";
import { getHealth } from "../../src/api/health";

afterEach(() => {
  vi.unstubAllGlobals();
});

it("reads the API health response", async () => {
  const fetch = vi.fn().mockResolvedValue(Response.json({ status: "ok" }));
  vi.stubGlobal("fetch", fetch);

  await expect(getHealth()).resolves.toEqual({ status: "ok" });
  expect(fetch).toHaveBeenCalledWith("/api/health", { signal: undefined });
});

it("does not treat a successful response with an invalid body as healthy", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(Response.json({ status: "unavailable" })),
  );

  await expect(getHealth()).rejects.toThrow();
});
