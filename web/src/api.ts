export type Json = Record<string, unknown>;

export interface Conversation {
  id: string;
  title: string;
  rolling_summary?: string;
  last_active_at: string;
  created_at: string;
}

export interface ChatMessage {
  id: string;
  role: string;
  message_type: string;
  content: unknown;
  tool_call_id?: string;
  tool_name?: string;
  snapshot_id?: string;
  trace_id?: string;
  metadata?: Json;
  status?: string;
  created_at?: string;
}

export interface ChatResponse {
  run_id: string;
  trace_id: string;
  conversation_id: string;
  status: string;
  stream_url: string;
}

export interface RunEvent {
  type: string;
  event_seq?: number;
  run_id?: string;
  [key: string]: unknown;
}

export type AuthType = 'NONE' | 'API_KEY' | 'BEARER' | 'CUSTOM_HEADER' | 'OAUTH2';

export interface AuthMethod {
  id: string;
  name: string;
  auth_type: AuthType;
  description?: string;
  config: Json;
  enabled: boolean;
  created_at?: string;
  updated_at?: string;
}

export interface AuthMethodInput {
  name?: string;
  auth_type?: AuthType;
  description?: string;
  config?: Json;
  enabled?: boolean;
}

export interface McpServer {
  id: string;
  name: string;
  server_alias: string;
  domain_description?: string;
  transport_type: string;
  endpoint_url?: string;
  command?: string;
  args?: string[];
  env?: Json;
  timeout_ms?: number;
  failure_threshold?: number;
  permission_mode: string;
  auth_method_id: string;
  auth_method_name?: string;
  auth_type?: string;
  headers?: Json;
  enabled: boolean;
  status?: string;
  last_error?: string;
  created_at?: string;
  updated_at?: string;
}

export interface McpServerInput {
  name?: string;
  server_alias?: string;
  domain_description?: string;
  transport_type?: string;
  endpoint_url?: string;
  command?: string;
  args?: string[];
  env?: Json;
  timeout_ms?: number;
  failure_threshold?: number;
  permission_mode?: string;
  auth_method_id?: string;
  headers?: Json;
  enabled?: boolean;
}

export interface McpTool {
  id: string;
  server_id: string;
  original_tool_name: string;
  namespaced_tool_name: string;
  description?: string;
  original_schema?: Json;
  normalized_schema?: Json;
  risk_level: 'READ' | 'WRITE' | 'DANGEROUS' | string;
  risk_explicit?: boolean;
  enabled: boolean;
  available: boolean;
  unavailable_reason?: string;
  last_discovered_at?: string;
}

export interface DiagnosticPhase {
  phase: string;
  success: boolean;
  latency_ms?: number;
  http_status?: number;
  error?: unknown;
  detail?: string;
  protocol_version?: string;
  capabilities?: unknown;
  tool_count?: number;
  namespace_preview?: string[];
  duplicate_tool_names?: string[];
  warnings?: string[];
}

export interface DiagnosticResult {
  server_alias?: string;
  success: boolean;
  phases: DiagnosticPhase[];
}

export interface RefreshResult {
  discovered: number;
  added: number;
  updated: number;
  removed: number;
  namespace_preview?: string[];
  warnings?: string[];
}

export interface Approval {
  approval_id: string;
  run_id: string;
  conversation_id?: string;
  tool_name: string;
  arguments: Json;
  status: string;
  expires_at: string;
  approved_by?: string;
  approved_at?: string;
}

export interface SnapshotMeta {
  snapshot_id: string;
  conversation_id?: string;
  server_alias?: string;
  tool_name?: string;
  row_count: number;
  schema_meta?: Json;
  expires_at: string;
  created_at: string;
}

export interface SnapshotRows {
  snapshot_id: string;
  total: number;
  offset: number;
  limit: number;
  rows: Json[];
}

export interface ToolInvokeResponse {
  approval_required?: boolean;
  approval_id?: string;
  [key: string]: unknown;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(path, {
    ...init,
    credentials: 'same-origin',
    headers: {
      'Content-Type': 'application/json',
      ...(init.headers || {}),
    },
  });
  if (!response.ok) {
    let detail = `请求失败（${response.status}）`;
    try {
      const body = await response.json();
      const text = (body as Json).detail;
      if (typeof text === 'string' && text) detail = text;
    } catch {
      /* use the status message */
    }
    throw new Error(detail);
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

function post<T>(path: string, body: unknown = {}): Promise<T> {
  return request<T>(path, { method: 'POST', body: JSON.stringify(body) });
}

export const api = {
  login: (token: string) => post<{ status: string }>('/api/auth/login', { token }),
  logout: () => post<{ status: string }>('/api/auth/logout'),
  me: () => request<{ user_id: string; username: string; role: string }>('/api/auth/me'),
  chat: (message: string, conversationId?: string) =>
    post<ChatResponse>('/api/chat', {
      message,
      conversation_id: conversationId || null,
      stream: true,
    }),
  cancelRun: (runId: string) => post(`/api/runs/${encodeURIComponent(runId)}/cancel`),

  listConversations: () => request<Conversation[]>('/api/conversations'),
  createConversation: () => post<Conversation>('/api/conversations'),
  renameConversation: (id: string, title: string) =>
    request<Conversation>(`/api/conversations/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: JSON.stringify({ title }),
    }),
  deleteConversation: (id: string) =>
    request(`/api/conversations/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  listMessages: (id: string) =>
    request<ChatMessage[]>(`/api/conversations/${encodeURIComponent(id)}/messages`),

  listAuthMethods: () => request<AuthMethod[]>('/api/auth-methods'),
  getAuthMethod: (id: string) =>
    request<AuthMethod>(`/api/auth-methods/${encodeURIComponent(id)}`),
  createAuthMethod: (payload: AuthMethodInput) =>
    post<AuthMethod>('/api/auth-methods', payload),
  updateAuthMethod: (id: string, payload: AuthMethodInput) =>
    request<AuthMethod>(`/api/auth-methods/${encodeURIComponent(id)}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  deleteAuthMethod: (id: string) =>
    request(`/api/auth-methods/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  enableAuthMethod: (id: string) =>
    post<AuthMethod>(`/api/auth-methods/${encodeURIComponent(id)}/enable`),
  disableAuthMethod: (id: string) =>
    post<AuthMethod>(`/api/auth-methods/${encodeURIComponent(id)}/disable`),

  listServers: () => request<McpServer[]>('/api/mcp/servers'),
  createServer: (payload: McpServerInput) => post<McpServer>('/api/mcp/servers', payload),
  updateServer: (id: string, payload: McpServerInput) =>
    request<McpServer>(`/api/mcp/servers/${encodeURIComponent(id)}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  deleteServer: (id: string) =>
    request(`/api/mcp/servers/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  enableServer: (id: string) => post<McpServer>(`/api/mcp/servers/${encodeURIComponent(id)}/enable`),
  disableServer: (id: string) => post<McpServer>(`/api/mcp/servers/${encodeURIComponent(id)}/disable`),
  testServer: (id: string) =>
    post<DiagnosticResult>(`/api/mcp/servers/${encodeURIComponent(id)}/test`),
  refreshTools: (id: string) =>
    post<RefreshResult>(`/api/mcp/servers/${encodeURIComponent(id)}/refresh-tools`),
  listTools: (id: string) => request<McpTool[]>(`/api/mcp/servers/${encodeURIComponent(id)}/tools`),
  patchTool: (serverId: string, toolId: string, patch: { risk_level?: string; enabled?: boolean }) =>
    request<McpTool>(`/api/mcp/servers/${encodeURIComponent(serverId)}/tools/${encodeURIComponent(toolId)}`, {
      method: 'PATCH',
      body: JSON.stringify(patch),
    }),
  invokeTool: (serverId: string, toolId: string, args: Json, approvalId?: string) =>
    post<ToolInvokeResponse>(
      `/api/mcp/servers/${encodeURIComponent(serverId)}/tools/${encodeURIComponent(toolId)}/invoke`,
      { arguments: args, approval_id: approvalId || null },
    ),
  oauthAuthorize: (serverId: string) =>
    post<{ state: string; authorization_url: string }>(
      `/api/mcp/servers/${encodeURIComponent(serverId)}/oauth/authorize`,
    ),
  oauthCallback: (serverId: string, code: string, state: string) =>
    post<{ authorized: boolean }>(`/api/mcp/servers/${encodeURIComponent(serverId)}/oauth/callback`, {
      code,
      state,
    }),

  listApprovals: () => request<Approval[]>('/api/approvals'),
  decideApproval: (id: string, decision: 'approve' | 'reject') =>
    post<Approval>(`/api/approvals/${encodeURIComponent(id)}/${decision}`),

  getSnapshot: (id: string) => request<SnapshotMeta>(`/api/snapshots/${encodeURIComponent(id)}`),
  getSnapshotRows: (id: string, offset: number, limit: number) =>
    request<SnapshotRows>(
      `/api/snapshots/${encodeURIComponent(id)}/rows?offset=${offset}&limit=${limit}`,
    ),
  snapshotExportUrl: (id: string) => `/api/snapshots/${encodeURIComponent(id)}/export`,
};

const EVENT_TYPES = [
  'run_started',
  'status',
  'plan_summary',
  'tool_call_started',
  'tool_call_completed',
  'tool_call_failed',
  'approval_required',
  'context_compressed',
  'answer_delta',
  'run_completed',
  'run_failed',
  'run_cancelled',
];

const TERMINAL_TYPES = new Set(['run_completed', 'run_failed', 'run_cancelled']);

export function subscribeRun(
  runId: string,
  handlers: { onEvent: (event: RunEvent) => void; onError?: (message: string) => void },
): () => void {
  let seq = 0;
  let retries = 0;
  let closed = false;
  let timer: number | undefined;
  let source: EventSource | null = null;

  const open = () => {
    if (closed) return;
    source = new EventSource(`/api/runs/${encodeURIComponent(runId)}/events?event_seq=${seq}`);
    for (const type of EVENT_TYPES) {
      source.addEventListener(type, (raw) => {
        const message = raw as MessageEvent<string>;
        let event: RunEvent;
        try {
          event = JSON.parse(message.data) as RunEvent;
        } catch {
          return;
        }
        const nextSeq = Number(event.event_seq || 0);
        if (nextSeq && nextSeq <= seq) return;
        if (nextSeq) seq = nextSeq;
        handlers.onEvent(event);
        if (TERMINAL_TYPES.has(event.type)) close();
      });
    }
    source.onerror = () => {
      if (closed) return;
      source?.close();
      source = null;
      if (retries < 4) {
        retries += 1;
        timer = window.setTimeout(open, Math.min(1000 * retries, 5000));
      } else {
        handlers.onError?.('事件流连接中断，请刷新会话查看最新结果');
        close();
      }
    };
  };

  const close = () => {
    closed = true;
    if (timer !== undefined) window.clearTimeout(timer);
    source?.close();
    source = null;
  };

  open();
  return close;
}

export function findEChartOption(value: unknown, depth = 0): Json | null {
  if (depth > 6 || value === null || value === undefined) return null;
  if (typeof value === 'string') {
    const trimmed = value.trim();
    if (!trimmed.startsWith('{') && !trimmed.startsWith('[')) return null;
    try {
      return findEChartOption(JSON.parse(trimmed) as unknown, depth + 1);
    } catch {
      return null;
    }
  }
  if (Array.isArray(value)) {
    for (const item of value) {
      const found = findEChartOption(item, depth + 1);
      if (found) return found;
    }
    return null;
  }
  if (typeof value !== 'object') return null;
  const obj = value as Json;
  const keys = ['echarts_option', 'echartsOption', 'chart_option', 'chartOption', 'option'];
  for (const key of keys) {
    const candidate = obj[key];
    if (isChartOption(candidate)) return candidate as Json;
  }
  if (isChartOption(obj)) return obj;
  for (const item of Object.values(obj)) {
    const found = findEChartOption(item, depth + 1);
    if (found) return found;
  }
  return null;
}

function isChartOption(value: unknown): boolean {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return false;
  const obj = value as Json;
  return 'series' in obj && ('xAxis' in obj || 'yAxis' in obj || 'radar' in obj || 'angleAxis' in obj);
}

export function asText(value: unknown): string {
  if (typeof value === 'string') return value;
  if (value === null || value === undefined) return '';
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}
