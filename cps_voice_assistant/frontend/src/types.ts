export type ChatMessage = {
  id: string;
  role: "user" | "assistant";
  content: string;
  timestamp: string;
  durationMs?: number;
  error?: boolean;
  agent?: string;
  roleName?: string;
  sources?: string[];
  charts?: string[];
  mode?: string;
  /** Newly arrived answer: revealed progressively. */
  fresh?: boolean;
};

export type HealthStatus = {
  status: string;
  agent_system: string;
  detail?: string;
  realtime_connected?: boolean;
  agents?: string[];
  mode?: string;
};

export type QueryResponse = {
  answer: string;
  conversation_id?: string;
  duration_ms?: number;
  agent?: string;
  role?: string;
  sources?: string[];
  charts?: string[];
  mode?: string;
};

export type RealtimeSnapshot = {
  live?: boolean;
  connected?: boolean;
  updated_at?: string | null;
  topics?: Record<string, { received_at?: string; payload?: unknown }>;
};

export type VoiceState = "idle" | "listening" | "processing" | "speaking" | "error";
