export type BlockType = "heading" | "paragraph" | "task";

export const AI_MODEL = "deepseek-v4.1-flash" as const;

export interface Block {
  id: string;
  type: BlockType;
  text: string;
  checked?: boolean;
}

export interface InboxPage {
  id: string;
  title: string;
  summary: string;
  tags: string[];
  blocks: Block[];
  created_at: string;
  updated_at: string;
  source: "ai";
}

export interface CreatePageInput {
  text: string;
  title?: string;
}

export interface HealthResponse {
  status: "ok";
  service: string;
  ai: {
    model: string;
    mode: "live" | "mock";
    configured: boolean;
  };
}

export interface AuthStatus {
  authenticated: boolean;
}

export interface LoginInput {
  username: string;
  password: string;
}

export interface LoginResponse {
  authenticated: boolean;
  access_token: string;
}

export interface Proposal {
  id: string;
  preview: string;
}

export interface ChatMessage {
  tools?: string[];
  sources?: { page_id: string; title: string; fragment: string; updated_at: string }[];
  action?: Proposal;
  role: "user" | "assistant";
  content: string;
  id?: number;
  created_at?: string;
}

export interface ChatResponse {
  reply: string;
  action?: Proposal | null;
  model: typeof AI_MODEL;
}

export interface ApiErrorBody {
  detail?: unknown;
}


export interface MonitoringRequest {
  id: string;
  created_at: string;
  kind: string;
  model: string;
  status: string;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  cost_usd: number;
  duration_ms: number;
  tools: string[];
  error_type?: string | null;
  retries: number;
}

export interface MonitoringSummary {
  period: string;
  generated_at: string;
  requests: number;
  errors: number;
  error_rate: number;
  retries: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  cost_usd: number;
  avg_duration_ms: number;
  p95_duration_ms: number;
  tools: { tool: string; count: number }[];
  kinds: Record<string, number>;
  top_expensive: MonitoringRequest[];
  top_slowest: MonitoringRequest[];
  avg_queue_ms: number;
  max_queue_ms: number;
  cache: { hits: number; saved_tokens: number; saved_cost_usd: number; entries: number };
}

export interface MeasurementReport {
  period: string;
  generated_at: string;
  baseline_day33: {
    period: string; requests: number; errors: number; error_rate: number;
    retries: number; total_tokens: number; cost_usd: number;
    avg_duration_ms: number; p95_duration_ms: number; captured_at: string;
  };
  current: {
    requests: number; errors: number; error_rate: number; retries: number;
    total_tokens: number; cost_usd: number; avg_duration_ms: number;
    p95_duration_ms: number; avg_queue_ms: number; max_queue_ms: number;
    cache: { hits: number; saved_tokens: number; saved_cost_usd: number; entries: number };
  };
  limits: LimitsStatus;
  models: Record<string, number>;
  checks: {
    cache: { enabled: boolean; hits: number; saved_cost_usd: number; saved_tokens: number };
    cheap_model: { model: string; requests: number; configured: boolean };
    prompt: { version: string; blocks_removed: boolean };
    limits: { user_daily_limit: number; daily_budget_usd: number };
    reliability: { errors: number; error_rate: number; retries: number; avg_queue_ms: number; max_queue_ms: number };
  };
  comparison: {
    cost_per_request_before: number;
    cost_per_request_after: number;
    delta_pct: number | null;
    note: string;
  };
}

export interface LimitsStatus {
  user_requests_today: number;
  user_daily_limit: number;
  requests_remaining: number | null;
  limited_requests_today: number;
  daily_cost_usd: number;
  daily_budget_usd: number;
  budget_remaining_usd: number | null;
  reset_at: string;
}

export interface MonitoringReport {
  id: number;
  created_at: string;
  kind: string;
  period: string;
  text: string;
  channel: string;
  delivered: boolean;
  delivery_error?: string | null;
  payload?: unknown;
}

export interface MonitoringAlert {
  id: number;
  created_at: string;
  kind: string;
  severity: string;
  message: string;
  channel: string;
  delivered: boolean;
  delivery_error?: string | null;
  payload?: unknown;
}

export interface MonitoringStatus {
  status: string;
  service: string;
  watcher: {
    enabled: boolean;
    check_interval_s: number;
    report_interval_s: number;
    error_rate_threshold: number;
    min_requests: number;
    alert_cooldown_s: number;
    budget_usd: number;
    webhook_configured: boolean;
  };
  prometheus: { metrics_path: string; scrape_interval_s: number; ready: boolean };
  latest_report: MonitoringReport | null;
  latest_alert: MonitoringAlert | null;
}

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

export interface InboxClientOptions {
  baseUrl: string;
  token?: string;
  fetchImpl?: typeof fetch;
}

export type ImpactKey = "shift" | "bridge" | "mvp";
export type ImpactNode = { id: string; label: string; page: string; due: string };
export type ImpactEdge = { start: string; end: string; page: string; quote: string; kind: "text" | "ai" | "saved" };
export type ImpactMap = {
  nodes: ImpactNode[]; edges: ImpactEdge[]; versions: Record<string, string>;
  source: string; release: string; event: string; delay: number; mode: "mock" | "live" | "manual";
  advice: Partial<Record<ImpactKey, string>>;
  sources: { page_id: string; title: string; fragment: string; updated_at: string }[];
};
export type ImpactPlan = Pick<ImpactMap, "source" | "release" | "versions" | "delay" | "event"> & {
  dates: Record<string, string>; links: [string, string][]; bridge: number;
};
export type ImpactChoice = {
  key: ImpactKey; title: string; release_due: string; proof: string; delta: Record<string, number>;
  dependencies: Record<string, string[]>;
  extra_in_receipt: boolean;
  changes: {id: string; before: string; after: string}[]; extra: {text: string; due: string}[];
};
export type Forecast = { depth: Record<string, number>; scenarios: ImpactChoice[]; expires: number };

export function initialPlan(map: ImpactMap): ImpactPlan {
  const { source, release, delay, event, versions } = map;
  return { source, release, delay, event, versions, bridge: Math.min(2, delay),
    dates: Object.fromEntries(map.nodes.map(n => [n.id, n.due])), links: map.edges.map(e => [e.start, e.end]) };
}

export const assumptions: Record<ImpactKey, string> = {
  shift: "Весь объём сохраняется. Сдвигаем зависимые сроки без сокращения интервалов.",
  bridge: "После подготовки замены можно продолжить работу. Оригинал подключаем и проверяем отдельно.",
  mvp: "Выпуск без зависимой части возможен. Завершаем её после первого релиза.",
};

export function impactChanges(map: ImpactMap, plan: ImpactPlan, choice: ImpactChoice): string[] {
  const lines = choice.changes.map(c => {
    const n = map.nodes.find(item => item.id === c.id)!;
    return `${n.label}: ${n.due || "без срока"} → ${c.after}`;
  });
  if (choice.extra_in_receipt) {
    lines.push("Чтобы не превысить лимит в 24 задачи, новые задачи будут в отдельной заметке.");
  }
  lines.push(...choice.extra.map(t => `+ ${t.text} · ${t.due}`));
  const names = new Map(map.nodes.map(n => [n.id, n.label]));
  choice.extra.forEach((t, i) => names.set(`new:${i}`, t.text));
  for (const [id, parents] of Object.entries(choice.dependencies)) {
    lines.push(`${names.get(id)} ← ${parents.map(p => names.get(p)).join(", ") || "без предшественников в выборке"}`);
  }
  lines.push(`+ Заметка «Эффект бабочки · ${choice.title}»: ${plan.event} Срок релиза: ${choice.release_due}.`);
  lines.push("Предыдущее решение по этому релизу, если оно есть, будет отмечено как заменённое.");
  return lines;
}

export function createInboxClient({ baseUrl, token, fetchImpl }: InboxClientOptions) {
  const root = baseUrl.replace(/\/+$/, "");
  let authToken = token ?? "";

  const request = async <T>(path: string, init?: RequestInit): Promise<T> => {
    const fetcher = fetchImpl ?? globalThis.fetch;
    if (!fetcher) throw new Error("fetch is not available in this runtime");
    const headers: Record<string, string> = {
      "Content-Type": "application/json",
      ...((init?.headers as Record<string, string> | undefined) ?? {}),
    };
    if (authToken) headers.Authorization = `Bearer ${authToken}`;
    const response = await fetcher(`${root}${path}`, {
      ...init,
      headers,
    });
    let payload: unknown = null;
    try {
      payload = await response.json();
    } catch {
      payload = null;
    }
    if (!response.ok) {
      const detail = (payload as ApiErrorBody | null)?.detail;
      throw new ApiError(typeof detail === "string" ? detail : "Запрос не выполнен. Проверьте данные.", response.status);
    }
    return payload as T;
  };

  return {
    health: () => request<HealthResponse>("/api/health"),
    login: async (input: LoginInput) => {
      const data = await request<LoginResponse>("/api/auth/login", {
        method: "POST",
        body: JSON.stringify(input),
      });
      authToken = data.access_token;
      return data;
    },
    me: () => request<AuthStatus>("/api/auth/me"),
    logout: async () => {
      try {
        await request<{ ok: boolean }>("/api/auth/logout", { method: "POST" });
      } finally {
        authToken = "";
      }
    },
    analyzeImpact: (pages: string[], event: string, manual = false) =>
      request<ImpactMap>("/api/butterfly/analyze", { method: "POST", body: JSON.stringify({pages, event, manual}) }),
    previewImpact: (plan: ImpactPlan) =>
      request<Forecast>("/api/butterfly/preview", { method: "POST", body: JSON.stringify(plan) }),
    applyImpact: (plan: ImpactPlan, choice: ImpactChoice, expires: number) =>
      request<{page: {id: string}; receipt: string}>("/api/butterfly/apply", {
        method: "POST", body: JSON.stringify({plan, key: choice.key, proof: choice.proof, expires, confirm: true}),
      }),
    listPages: async () => {
      const data = await request<{ pages: InboxPage[] }>("/api/pages");
      return data.pages;
    },
    getPage: async (id: string) => {
      const data = await request<{ page: InboxPage }>(`/api/pages/${id}`);
      return data.page;
    },
    createPage: async (input: CreatePageInput) => {
      const data = await request<{ page: InboxPage }>("/api/pages", {
        method: "POST",
        body: JSON.stringify(input),
      });
      return data.page;
    },
    createPages: async (inputs: CreatePageInput[]) => {
      const data = await request<{ pages: InboxPage[] }>("/api/pages/bulk", {
        method: "POST",
        body: JSON.stringify({ pages: inputs }),
      });
      return data.pages;
    },
    chat: async (message: string, history: ChatMessage[] = []) => {
      return request<ChatResponse>("/api/chat", {
        method: "POST",
        body: JSON.stringify({ message, history }),
      });
    },
    chatHistory: async (limit = 100) => {
      const data = await request<{ messages: ChatMessage[] }>(
        `/api/chat/history?limit=${limit}`,
      );
      return data.messages;
    },
    decide: (id: string, approve: boolean) =>
      request<{ reply: string; page: InboxPage | null }>("/api/chat/decision", {
        method: "POST", body: JSON.stringify({ id, approve }),
      }),
    deleteItem: (page: InboxPage, taskId?: string) => {
      const task = taskId ? `/tasks/${encodeURIComponent(taskId)}` : "";
      return request<{ ok: boolean }>(`/api/pages/${encodeURIComponent(page.id)}${task}`, {
        method: "DELETE", body: JSON.stringify({ confirm: true, version: page.updated_at }),
      });
    },
    deleteAll: () => request<{ ok: boolean }>("/api/workspace", {
      method: "DELETE", body: JSON.stringify({ confirm: true }),
    }),
    clearChatHistory: async () => {
      return request<{ ok: boolean }>("/api/chat/history", { method: "DELETE" });
    },
    monitoringSummary: (period = "24h") =>
      request<MonitoringSummary>(`/api/monitoring/summary?period=${encodeURIComponent(period)}`),
    monitoringStatus: () => request<MonitoringStatus>("/api/monitoring/status"),
    limitsStatus: () => request<LimitsStatus>("/api/limits/status"),
    monitoringMeasure: () =>
      request<MeasurementReport>("/api/monitoring/measure", { method: "POST" }),
    monitoringReports: async (limit = 3) => {
      const data = await request<{ reports: MonitoringReport[] }>(
        `/api/monitoring/reports?limit=${limit}`,
      );
      return data.reports;
    },
    monitoringAlerts: async (limit = 5) => {
      const data = await request<{ alerts: MonitoringAlert[] }>(
        `/api/monitoring/alerts?limit=${limit}`,
      );
      return data.alerts;
    },
    generateMonitoringReport: () =>
      request<{ report: MonitoringReport }>("/api/monitoring/report", { method: "POST" }),
    checkMonitoringAlerts: () =>
      request<{ alerts: MonitoringAlert[] }>("/api/monitoring/check", { method: "POST" }),
  };
}

export type InboxClient = ReturnType<typeof createInboxClient>;
