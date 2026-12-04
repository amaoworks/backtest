import { afterEach, expect, it, vi } from "vitest";
import { getHealth } from "../../src/api/health";

const healthy = {
  status: "ok",
  database: { status: "ok", detail: null },
  worker: { status: "down", detail: "没有 worker 心跳" },
  opend: { status: "down", detail: "尚未检查富途行情" },
};

afterEach(() => {
  vi.unstubAllGlobals();
});

it("reads the API health response", async () => {
  const fetch = vi.fn().mockResolvedValue(Response.json(healthy));
  vi.stubGlobal("fetch", fetch);

  await expect(getHealth()).resolves.toEqual(healthy);
  expect(fetch).toHaveBeenCalledWith("/api/health", { signal: undefined });
});

it("does not treat a successful response with an invalid body as healthy", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(Response.json({ status: "unavailable" })),
  );

  await expect(getHealth()).rejects.toThrow();
});
