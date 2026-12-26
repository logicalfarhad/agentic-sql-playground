// The backend contract (backend/app/main.py).
export type Mode = 'supervisor' | 'swarm' | 'planner' | 'deep';
export type Cell = string | number | boolean | null | object;
export type Row = Record<string, Cell>;

export type ToolStep = { tool: string; args: Record<string, unknown>; ok: boolean };
export type ChartSpec = { chart_type: 'bar' | 'line' | 'pie'; x: string; y: string; title?: string; description?: string };
// A planner step ({step, sql, answer}) or a deep-agent todo ({content}).
export type PlanItem = { step?: string; content?: string; status: string; sql?: string | null };

export type Interrupt = { id: string } & (
  | { type: 'sql_approval'; sql: string; reason: string; estimated_cost?: number }
  | { type: 'clarify'; question: string; options?: string[] }
  | { type: 'profile_approval'; table: string; reason: string }
);

export type ChatResponse = {
  query: string;
  queryResult: Row[] | false;
  truncated?: boolean; // the backend's row cap cut queryResult; missing in older saved chats
  sql: string | null;
  trace: ToolStep[];
  examples: string[];
  route: string[];
  mode: Mode;
  chart: ChartSpec | null;
  plan: PlanItem[] | null;
  model: string;
  thread_id: string;
  checkpoint_id: string | null;
  status: 'done' | 'interrupted';
  interrupt: Interrupt | null;
};

export type SchemaTable = {
  table: string;
  description: string | null;
  columns: { name: string; type: string; description: string | null }[];
};

const STATUS_TEXT: Record<number, string> = {
  502: 'The backend is not reachable. Check that its container is running, then try again.',
  504: 'The answer took too long and the connection was closed. Try again, or pick a faster model.',
};

async function request<T>(path: string, body?: unknown): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, body === undefined ? undefined : {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
  } catch {
    throw new Error('Could not reach the server. Check that the app is running, then try again.');
  }
  // A proxy error is an HTML page, so the body isn't always JSON.
  const data = await response.json().catch(() => null);
  if (!response.ok || data === null) {
    const detail = typeof data?.detail === 'string' ? data.detail : null;
    throw new Error(detail ?? STATUS_TEXT[response.status] ?? `The server answered with an error (HTTP ${response.status}).`);
  }
  return data as T;
}

type Common = { thread_id: string; user_id: string; mode: Mode; model?: string; review_sql: boolean };

export const api = {
  models: () => request<{ models: string[]; default: string }>('/models'),
  schema: () => request<SchemaTable[]>('/schema'),
  chat: (body: Common & { query: string }) => request<ChatResponse>('/chat', body),
  resume: (body: Common & { interrupt_id: string; value: unknown }) => request<ChatResponse>('/resume', body),
  feedback: (body: { thread_id: string; checkpoint_id: string | null; user_id: string; mode: Mode; model?: string }) =>
    request<{ saved: boolean }>('/feedback', body),
};
