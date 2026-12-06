/**
 * NEXUS CODE — TypeScript client for the public developer API.
 *
 * Dependency-free (uses the global `fetch`, available on Node 18+, Deno, Bun and
 * modern browsers). The client raises {@link NexusAPIError} for non-2xx
 * responses, preserving the server error `code` so callers can branch on it.
 *
 * This talks to the NEXUS public API, never directly to model providers.
 */

export interface NexusClientOptions {
  /** Bearer token for the NEXUS API (omit only for loopback-only servers). */
  token?: string;
  /** Per-request timeout in milliseconds. Default: 120000. */
  timeout?: number;
  /** Custom fetch implementation (for tests or non-global environments). */
  fetch?: typeof fetch;
}

export interface Project {
  id: string;
  name: string;
  root_path: string | null;
  created_at: string;
  updated_at: string;
  metadata: Record<string, unknown>;
}

export interface Session {
  id: string;
  project_id: string | null;
  title: string;
  status: string;
  created_at: string;
  updated_at: string;
  metadata: Record<string, unknown>;
}

export interface Task {
  id: string;
  project_id: string | null;
  session_id: string | null;
  parent_id: string | null;
  title: string;
  description: string;
  category: string | null;
  status: string;
  agent_role: string | null;
  depends_on: string[];
  result: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface UsageRow {
  name: string;
  requests: number;
  input_tokens: number;
  output_tokens: number;
  estimated_cost: number;
  errors: number;
}

export interface StreamEvent {
  type: string;
  data: Record<string, unknown>;
}

/** Error raised for a non-2xx NEXUS API response. */
export class NexusAPIError extends Error {
  readonly statusCode: number;
  readonly code: string;
  readonly details: Record<string, unknown>;

  constructor(statusCode: number, code: string, message: string, details: Record<string, unknown> = {}) {
    super(`[${statusCode} ${code}] ${message}`);
    this.name = "NexusAPIError";
    this.statusCode = statusCode;
    this.code = code;
    this.details = details;
  }
}

type Json = Record<string, unknown>;

export class NexusClient {
  readonly baseUrl: string;
  private readonly token?: string;
  private readonly timeout: number;
  private readonly fetchImpl: typeof fetch;

  constructor(baseUrl = "http://127.0.0.1:8765", options: NexusClientOptions = {}) {
    this.baseUrl = baseUrl.replace(/\/+$/, "");
    this.token = options.token;
    this.timeout = options.timeout ?? 120_000;
    const f = options.fetch ?? globalThis.fetch;
    if (!f) {
      throw new Error("No global fetch available; pass options.fetch explicitly.");
    }
    this.fetchImpl = f;
  }

  // -- plumbing --------------------------------------------------------- //
  private headers(): Record<string, string> {
    const headers: Record<string, string> = { Accept: "application/json" };
    if (this.token) headers.Authorization = `Bearer ${this.token}`;
    return headers;
  }

  private async request<T>(
    method: string,
    path: string,
    options: { json?: unknown; headers?: Record<string, string> } = {},
  ): Promise<T> {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), this.timeout);
    const headers: Record<string, string> = { ...this.headers(), ...(options.headers ?? {}) };
    let body: string | undefined;
    if (options.json !== undefined) {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify(options.json);
    }
    let response: Response;
    try {
      response = await this.fetchImpl(`${this.baseUrl}${path}`, {
        method,
        headers,
        body,
        signal: controller.signal,
      });
    } finally {
      clearTimeout(timer);
    }

    if (!response.ok) {
      await this.raise(response);
    }
    if (response.status === 204 || response.headers.get("content-length") === "0") {
      return undefined as T;
    }
    const text = await response.text();
    return (text ? JSON.parse(text) : undefined) as T;
  }

  private async raise(response: Response): Promise<never> {
    let code = "http_error";
    let message = response.statusText;
    let details: Record<string, unknown> = {};
    try {
      const body = (await response.json()) as Json;
      const detail = (body.detail ?? body) as Json;
      if (detail && typeof detail === "object" && !Array.isArray(detail)) {
        code = String(detail.code ?? code);
        message = String(detail.error ?? message);
        details = (detail.details as Record<string, unknown>) ?? {};
      } else {
        message = String(detail);
      }
    } catch {
      /* non-JSON error body */
    }
    throw new NexusAPIError(response.status, code, message, details);
  }

  private query(params: Record<string, string | number | boolean | undefined>): string {
    const search = new URLSearchParams();
    for (const [key, value] of Object.entries(params)) {
      if (value !== undefined) search.set(key, String(value));
    }
    const qs = search.toString();
    return qs ? `?${qs}` : "";
  }

  // -- meta ------------------------------------------------------------- //
  health(): Promise<Json> {
    return this.request("GET", "/health");
  }

  version(): Promise<Json> {
    return this.request("GET", "/version");
  }

  // -- projects --------------------------------------------------------- //
  createProject(name: string, options: Partial<Pick<Project, "id" | "root_path">> & { metadata?: Json } = {}): Promise<Project> {
    return this.request("POST", "/projects", { json: { name, ...options } as never });
  }

  listProjects(): Promise<Project[]> {
    return this.request("GET", "/projects");
  }

  getProject(projectId: string): Promise<Project> {
    return this.request("GET", `/projects/${projectId}`);
  }

  deleteProject(projectId: string): Promise<{ deleted: boolean; project_id: string }> {
    return this.request("DELETE", `/projects/${projectId}`);
  }

  // -- sessions --------------------------------------------------------- //
  createSession(options: { project_id?: string; title?: string; metadata?: Json } = {}): Promise<Session> {
    return this.request("POST", "/sessions", { json: options as never });
  }

  listSessions(projectId?: string): Promise<Session[]> {
    return this.request("GET", `/sessions${this.query({ project_id: projectId })}`);
  }

  getSession(sessionId: string): Promise<Session> {
    return this.request("GET", `/sessions/${sessionId}`);
  }

  // -- providers -------------------------------------------------------- //
  listProviders(): Promise<Json[]> {
    return this.request("GET", "/providers");
  }

  addProvider(config: Json & { id: string; provider_type: string }): Promise<Json> {
    return this.request("POST", "/providers", { json: config as never });
  }

  setProviderEnabled(providerId: string, enabled: boolean): Promise<Json> {
    return this.request("PATCH", `/providers/${providerId}`, { json: { enabled } as never });
  }

  deleteProvider(providerId: string): Promise<{ deleted: boolean; provider_id: string }> {
    return this.request("DELETE", `/providers/${providerId}`);
  }

  testProvider(providerId: string, model?: string): Promise<Json> {
    return this.request("POST", `/providers/${providerId}/test${this.query({ model })}`);
  }

  refreshModels(providerId: string): Promise<Json> {
    return this.request("POST", `/providers/${providerId}/models/refresh`);
  }

  // -- models ----------------------------------------------------------- //
  listModels(providerId?: string): Promise<Json[]> {
    return this.request("GET", `/models${this.query({ provider_id: providerId })}`);
  }

  preferModel(providerId: string, modelId: string, preferred = true): Promise<Json> {
    return this.request("POST", `/models/${providerId}/${modelId}/prefer${this.query({ preferred })}`);
  }

  // -- routing / generation --------------------------------------------- //
  routingDecision(profile: Json): Promise<Json> {
    return this.request("POST", "/routing/decision", { json: profile as never });
  }

  generate(messages: Json[], options: Json = {}): Promise<Json> {
    return this.request("POST", "/generate", { json: { messages, ...options } as never });
  }

  runTask(goal: string, options: Json = {}): Promise<Json> {
    return this.request("POST", "/tasks", { json: { goal, ...options } as never });
  }

  // -- tasks ------------------------------------------------------------ //
  listTasks(filters: { project_id?: string; status?: string } = {}): Promise<Task[]> {
    return this.request("GET", `/tasks${this.query(filters)}`);
  }

  getTask(taskId: string): Promise<Task> {
    return this.request("GET", `/tasks/${taskId}`);
  }

  cancelTask(runId: string): Promise<{ cancelled: boolean; run_id: string }> {
    return this.request("POST", `/tasks/${runId}/cancel`);
  }

  // -- agents ----------------------------------------------------------- //
  listAgents(): Promise<Json[]> {
    return this.request("GET", "/agents");
  }

  setAgentModel(role: string, preference: Json): Promise<Json> {
    return this.request("POST", `/agents/${role}/model`, { json: preference as never });
  }

  // -- memory ----------------------------------------------------------- //
  listMemory(projectId: string, category?: string): Promise<Json[]> {
    return this.request("GET", `/memory${this.query({ project_id: projectId, category })}`);
  }

  remember(projectId: string, category: string, key: string, value: string, extra: Json = {}): Promise<Json> {
    return this.request("POST", "/memory", {
      json: { project_id: projectId, category, key, value, ...extra } as never,
    });
  }

  forget(projectId: string, key: string, category?: string): Promise<{ removed: number }> {
    return this.request("DELETE", `/memory${this.query({ project_id: projectId, key, category })}`);
  }

  // -- usage ------------------------------------------------------------ //
  usage(by: "provider" | "model" | "agent" | "project" | "time" = "provider"): Promise<{ by: string; rows: UsageRow[] }> {
    return this.request("GET", `/usage${this.query({ by })}`);
  }

  // -- events (SSE) ----------------------------------------------------- //
  /** Yield parsed events from `/events` until the stream closes. */
  async *events(sessionId?: string): AsyncGenerator<StreamEvent> {
    const response = await this.fetchImpl(`${this.baseUrl}/events${this.query({ session_id: sessionId })}`, {
      headers: { ...this.headers(), Accept: "text/event-stream" },
    });
    if (!response.ok) await this.raise(response);
    if (!response.body) return;

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let eventName = "message";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop() ?? "";
      for (const line of lines) {
        if (line.startsWith(":")) continue;
        if (line.startsWith("event:")) {
          eventName = line.slice("event:".length).trim();
        } else if (line.startsWith("data:")) {
          const raw = line.slice("data:".length).trim();
          let data: Record<string, unknown>;
          try {
            data = JSON.parse(raw) as Record<string, unknown>;
          } catch {
            data = { raw };
          }
          yield { type: eventName, data };
        } else if (line === "") {
          eventName = "message";
        }
      }
    }
  }
}

export default NexusClient;
