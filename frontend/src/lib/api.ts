const API_URL =
  process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000";

export type ApiError = Error & {
  status: number;
  detail?: unknown;
};

export interface Ticket {
  id: string;
  user_id: string;
  title: string;
  description: string | null;
  severity: string | null;
  status: string;
  draft_resolution: string | null;
  langgraph_thread_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface TicketCreate {
  title: string;
  description?: string | null;
}

export interface TicketUpdate {
  status?: string;
  severity?: string;
  draft_resolution?: string | null;
}

export interface ApprovalRequest {
  approved: boolean;
  edited_resolution?: string | null;
}

export interface ApprovalResponse {
  status: string;
  draft_resolution: string | null;
}

export interface Runbook {
  id: string;
  title: string;
  filename: string;
  created_at: string;
}

export interface RunbookSearchRequest {
  query: string;
  top_k: number;
}

export interface RunbookSearchResult {
  content: string;
  runbook_title: string;
  similarity: number;
}

export interface TriageEvent {
  event: string;
  data: unknown;
}

export async function apiRequest<T>(
  path: string,
  init: RequestInit = {},
): Promise<T> {
  const headers = new Headers(init.headers);
  const token =
    typeof window !== "undefined"
      ? localStorage.getItem("opspilot_token")
      : null;

  if (token) headers.set("Authorization", `Bearer ${token}`);

  const response = await fetch(`${API_URL}${path}`, {
    ...init,
    headers,
  });

  let payload: unknown = null;
  const contentType = response.headers.get("content-type") ?? "";
  if (contentType.includes("application/json")) {
    payload = await response.json();
  } else if (response.status !== 204) {
    payload = await response.text();
  }

  if (!response.ok) {
    const detail =
      typeof payload === "object" && payload !== null && "detail" in payload
        ? (payload as { detail: unknown }).detail
        : payload;
    const error = new Error(
      typeof detail === "string" ? detail : "The API request failed",
    ) as ApiError;
    error.status = response.status;
    error.detail = detail;
    throw error;
  }
  return payload as T;
}

export function jsonRequestInit(method: string, body: unknown): RequestInit {
  return {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  };
}

export const listTickets = () => apiRequest<Ticket[]>("/tickets");
export const createTicket = (data: TicketCreate) =>
  apiRequest<Ticket>("/tickets", jsonRequestInit("POST", data));
export const getTicket = (ticketId: string) =>
  apiRequest<Ticket>(`/tickets/${ticketId}`);
export const updateTicket = (ticketId: string, data: TicketUpdate) =>
  apiRequest<Ticket>(
    `/tickets/${ticketId}`,
    jsonRequestInit("PATCH", data),
  );
export const approveTicket = (ticketId: string, data: ApprovalRequest) =>
  apiRequest<ApprovalResponse>(
    `/tickets/${ticketId}/approve`,
    jsonRequestInit("POST", data),
  );

export const listRunbooks = () => apiRequest<Runbook[]>("/runbooks");
export const uploadRunbook = (title: string, file: File) => {
  const form = new FormData();
  form.set("title", title);
  form.set("file", file);
  return apiRequest<Runbook>("/runbooks/upload", {
    method: "POST",
    body: form,
  });
};
export const searchRunbooks = (data: RunbookSearchRequest) =>
  apiRequest<RunbookSearchResult[]>(
    "/runbooks/search",
    jsonRequestInit("POST", data),
  );

export async function streamTicketTriage(
  ticketId: string,
  token: string,
  onEvent: (event: TriageEvent) => void,
): Promise<void> {
  const response = await fetch(`${API_URL}/tickets/${ticketId}/triage`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!response.ok) {
    let detail: unknown;
    try {
      detail = await response.json();
    } catch {
      detail = await response.text();
    }
    const error = new Error(
      typeof detail === "object" &&
        detail !== null &&
        "detail" in detail &&
        typeof (detail as { detail: unknown }).detail === "string"
        ? (detail as { detail: string }).detail
        : "Triage request failed",
    ) as ApiError;
    error.status = response.status;
    error.detail = detail;
    throw error;
  }
  if (!response.body) throw new Error("The triage stream has no response body");

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let frameEvent = "";
  let dataLines: string[] = [];

  const dispatch = () => {
    if (!dataLines.length) return;
    const raw = dataLines.join("\n");
    let parsed: unknown = raw;
    try {
      parsed = JSON.parse(raw);
    } catch {
      // SSE data may be plain text.
    }
    onEvent({ event: frameEvent || "message", data: parsed });
  };

  const consume = (text: string) => {
    buffer += text.replace(/\r\n/g, "\n");
    let boundary = buffer.indexOf("\n\n");
    while (boundary >= 0) {
      const frame = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      frameEvent = "";
      dataLines = [];
      for (const line of frame.split("\n")) {
        if (line.startsWith("event:")) frameEvent = line.slice(6).trim();
        if (line.startsWith("data:")) dataLines.push(line.slice(5).trimStart());
      }
      dispatch();
      boundary = buffer.indexOf("\n\n");
    }
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    consume(decoder.decode(value, { stream: true }));
  }
  consume(decoder.decode());
  if (buffer.trim()) consume("\n\n");
}
