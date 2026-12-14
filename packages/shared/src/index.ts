export type BlockType = "heading" | "paragraph" | "task";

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
  fetchImpl?: typeof fetch;
}

export function createInboxClient({ baseUrl, fetchImpl }: InboxClientOptions) {
  const root = baseUrl.replace(/\/+$/, "");
  const request = async <T>(path: string, init?: RequestInit): Promise<T> => {
    const fetcher = fetchImpl ?? globalThis.fetch;
    if (!fetcher) throw new Error("fetch is not available in this runtime");
    const response = await fetcher(`${root}${path}`, {
      ...init,
      headers: {
        "Content-Type": "application/json",
        ...(init?.headers ?? {}),
      },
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
  };
}

export type InboxClient = ReturnType<typeof createInboxClient>;
