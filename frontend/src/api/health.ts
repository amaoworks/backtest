import { z } from "zod";

const componentSchema = z.object({
  status: z.enum(["ok", "down"]),
  detail: z.string().nullable().optional(),
});

const healthSchema = z.object({
  status: z.enum(["ok", "degraded"]),
  database: componentSchema,
  worker: componentSchema,
  opend: componentSchema,
});

export type HealthResponse = z.infer<typeof healthSchema>;

export async function getHealth(signal?: AbortSignal): Promise<HealthResponse> {
  const response = await fetch("/api/health", { signal });
  if (!response.ok) {
    throw new Error(`Health check failed (${response.status})`);
  }
  return healthSchema.parse(await response.json());
}
