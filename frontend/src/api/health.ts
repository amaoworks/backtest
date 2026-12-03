import { z } from "zod";
import type { operations } from "./schema";

type HealthResponse =
  operations["getHealth"]["responses"][200]["content"]["application/json"];

const healthSchema = z.object({ status: z.literal("ok") });

export async function getHealth(signal?: AbortSignal): Promise<HealthResponse> {
  const response = await fetch("/api/health", { signal });
  if (!response.ok) {
    throw new Error(`Health check failed (${response.status})`);
  }
  const body: unknown = await response.json();
  return healthSchema.parse(body);
}
