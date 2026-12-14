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
  tasks: string[];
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

export interface ChatMessage {
  role: "user" | "assistant";
  content: string;
  id?: number;
  created_at?: string;
}

export interface ChatResponse {
  reply: string;
  model: typeof AI_MODEL;
}

export interface ApiErrorBody {
  detail?: string;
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
      throw new ApiError(detail || `HTTP ${response.status}`, response.status);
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
    clearChatHistory: async () => {
      return request<{ ok: boolean }>("/api/chat/history", { method: "DELETE" });
    },
  };
}

export type InboxClient = ReturnType<typeof createInboxClient>;
