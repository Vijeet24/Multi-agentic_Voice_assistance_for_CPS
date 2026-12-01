import type { HealthStatus, QueryResponse, RealtimeSnapshot } from "./types";

async function readError(response: Response): Promise<string> {
  try {
    const payload = (await response.json()) as { detail?: unknown };
    if (typeof payload.detail === "string") return payload.detail;
    if (payload.detail) return JSON.stringify(payload.detail);
  } catch {
    /* ignore */
  }
  return `${response.status} ${response.statusText}`;
}

export async function fetchHealth(): Promise<HealthStatus> {
  const response = await fetch("/api/health");
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return (await response.json()) as HealthStatus;
}

export async function submitQuery(
  query: string,
  conversationId: string | null,
): Promise<QueryResponse> {
  const response = await fetch("/api/query", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      query,
      conversation_id: conversationId,
    }),
  });
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return (await response.json()) as QueryResponse;
}

export async function fetchRealtime(): Promise<RealtimeSnapshot> {
  const response = await fetch("/api/realtime");
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return (await response.json()) as RealtimeSnapshot;
}
