export interface ApiErrorDetails {
  field?: string;
  row?: number;
  [key: string]: unknown;
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly details?: ApiErrorDetails,
  ) {
    super(message);
  }
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body && !(init.body instanceof FormData)) {
    headers.set("content-type", "application/json");
  }
  if ((init.method ?? "GET") !== "GET") {
    headers.set("x-requested-with", "backtest");
  }
  const response = await fetch(path, { ...init, headers });
  if (!response.ok) {
    const body: unknown = await response.json().catch(() => null);
    const error =
      body && typeof body === "object" && "error" in body
        ? (
            body as {
              error: {
                code?: string;
                message?: string;
                details?: ApiErrorDetails;
              };
            }
          ).error
        : undefined;
    throw new ApiError(
      response.status,
      error?.code ?? "INTERNAL",
      error?.message ?? response.statusText,
      error?.details,
    );
  }
  if (response.status === 204) {
    return undefined as T;
  }
  const type = response.headers.get("content-type") ?? "";
  if (type.includes("text/csv")) {
    return (await response.text()) as T;
  }
  return (await response.json()) as T;
}
