export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export type ReadyResponse = {
  status: "ok" | "degraded";
  checks: Record<string, string>;
};

export async function getReady(signal?: AbortSignal): Promise<ReadyResponse> {
  const res = await fetch(`${API_URL}/health/ready`, { signal, cache: "no-store" });
  // 503 still carries the per-service checks in its body.
  return (await res.json()) as ReadyResponse;
}
