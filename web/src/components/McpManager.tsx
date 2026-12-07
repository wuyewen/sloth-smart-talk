// MCP 管理页：维护 Server 配置、工具风险等级、连通性诊断与调用调试。
import { useCallback, useEffect, useState } from 'react';
import EChart from '../EChart';
import {
  api,
  asText,
  findEChartOption,
  type AuthMethod,
  type DiagnosticResult,
  type Json,
  type McpServer,
  type McpServerInput,
  type McpTool,
  type RefreshResult,
  type ToolInvokeResponse,
} from '../api';

interface Props {
  onOpenSnapshot: (id: string) => void;
  onOpenAuthMethods: () => void;
}

// 支持的三种传输方式，表单按 stdio/HTTP 两类展示不同字段。
type Transport = 'streamable_http' | 'sse' | 'stdio';

// Server 表单：HTTP 用 endpoint_url，stdio 用 command/args；提交时按类型裁剪。
interface ServerForm {
  name: string;
  server_alias: string;
  domain_description: string;
  transport_type: Transport;
  endpoint_url: string;
  command: string;
  args: string;
  timeout_ms: string;
  permission_mode: 'read_only' | 'confirm_write';
  auth_method_id: string;
}

// 新建表单的默认值：streamable_http、10 秒超时、写操作需确认。
function emptyForm(): ServerForm {
  return {
    name: '',
    server_alias: '',
    domain_description: '',
    transport_type: 'streamable_http',
    endpoint_url: '',
    command: '',
    args: '',
    timeout_ms: '10000',
    permission_mode: 'confirm_write',
    auth_method_id: '',
  };
}

// 编辑态回填：args 数组按行展示，超时统一转成字符串。
function formFromServer(server: McpServer): ServerForm {
  const form = emptyForm();
  return {
    ...form,
    name: server.name,
    server_alias: server.server_alias,
    domain_description: server.domain_description || '',
    transport_type: (server.transport_type as Transport) || 'streamable_http',
    endpoint_url: server.endpoint_url || '',
    command: server.command || '',
    args: (server.args || []).join('\n'),
    timeout_ms: String(server.timeout_ms ?? 10000),
    permission_mode: (server.permission_mode as ServerForm['permission_mode']) || 'confirm_write',
    auth_method_id: server.auth_method_id || '',
  };
}

// 调试参数必须是 JSON 对象，数组或标量直接报错。
function parseObject(text: string, label: string): Json {
  if (!text.trim()) return {};
  try {
    const value = JSON.parse(text) as unknown;
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('格式错误');
    return value as Json;
  } catch {
    throw new Error(`${label} 必须是 JSON 对象`);
  }
}

// 提交载荷按传输类型只带必要字段；编辑时不再修改不可变的 server_alias。
function buildPayload(form: ServerForm, editing: boolean): McpServerInput {
  const payload: McpServerInput = {
    name: form.name.trim() || form.server_alias.trim(),
    domain_description: form.domain_description.trim(),
    transport_type: form.transport_type,
    permission_mode: form.permission_mode,
    timeout_ms: Number(form.timeout_ms) || 10000,
    auth_method_id: form.auth_method_id,
  };
  if (!editing) payload.server_alias = form.server_alias.trim();
  if (form.transport_type === 'stdio') {
    payload.command = form.command.trim();
    payload.args = form.args.split('\n').map((item) => item.trim()).filter(Boolean);
  } else {
    payload.endpoint_url = form.endpoint_url.trim();
  }
  return payload;
}

// 诊断阶段中文标签，未识别阶段原样展示。
const PHASE_LABELS: Record<string, string> = {
  network_auth: '网络 / 认证',
  protocol_handshake: '协议握手',
  schema_namespace: 'Schema 与命名空间',
};

export default function McpManager({ onOpenSnapshot, onOpenAuthMethods }: Props) {
  // 列表与选中态：servers/selectedId 决定右侧详情，tools 随选中 Server 重新加载。
  // 编辑与操作态：editing/busy/error/notice 控制表单与按钮禁用。
  // 诊断/调试态：testResult/refreshResult/invoke*/oauth* 保存各操作面板的数据。
  const [servers, setServers] = useState<McpServer[]>([]);
  const [authMethods, setAuthMethods] = useState<AuthMethod[]>([]);
  const [authLoading, setAuthLoading] = useState(true);
  const [selectedId, setSelectedId] = useState('');
  const [tools, setTools] = useState<McpTool[]>([]);
  const [form, setForm] = useState<ServerForm>(emptyForm());
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [testResult, setTestResult] = useState<DiagnosticResult | null>(null);
  const [refreshResult, setRefreshResult] = useState<RefreshResult | null>(null);
  const [invokeTool, setInvokeTool] = useState<McpTool | null>(null);
  const [invokeArgs, setInvokeArgs] = useState('{}');
  const [invokeResult, setInvokeResult] = useState<ToolInvokeResponse | null>(null);
  const [oauthState, setOauthState] = useState('');
  const [oauthCode, setOauthCode] = useState('');

  // 已停用的认证方式仍可在下拉中显示，便于编辑旧配置；保存时会拦截。
  const selected = servers.find((server) => server.id === selectedId) || null;
  const selectableMethods = authMethods.filter(
    (method) => method.enabled || method.id === form.auth_method_id,
  );
  const selectedMethod = authMethods.find((method) => method.id === form.auth_method_id) || null;
  const oauthSelected = selected?.auth_type === 'OAUTH2';

  // 拉取 Server 列表；preferredId 用于创建/更新后回选目标项。
  const loadServers = useCallback(async (preferredId?: string) => {
    try {
      setError('');
      const items = await api.listServers();
      setServers(items);
      const nextId = preferredId && items.some((item) => item.id === preferredId) ? preferredId : items[0]?.id || '';
      setSelectedId(nextId);
      if (!nextId) {
        setEditing(false);
        setForm(emptyForm());
      }
      return items;
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
      return [];
    }
  }, []);

  // 加载当前 Server 的工具注册表。
  const loadTools = useCallback(async (serverId: string) => {
    try {
      setTools(await api.listTools(serverId));
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    }
  }, []);

  // 加载认证方式下拉数据，并在失败时保留空列表。
  const loadAuthMethods = useCallback(async () => {
    setAuthLoading(true);
    try {
      setAuthMethods(await api.listAuthMethods());
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setAuthLoading(false);
    }
  }, []);

  // 首次挂载并行加载 Server 与认证方式。
  useEffect(() => {
    void loadServers();
    void loadAuthMethods();
  }, [loadServers, loadAuthMethods]);

  // 切换 Server：清空上一个 Server 的诊断/调试面板并重新加载工具。
  useEffect(() => {
    if (!selectedId) {
      setTools([]);
      return;
    }
    setTestResult(null);
    setRefreshResult(null);
    setInvokeResult(null);
    setInvokeTool(null);
    setOauthState('');
    void loadTools(selectedId);
  }, [selectedId, loadTools]);

  // 非编辑态下，用最新 Server 数据回填表单，避免列表刷新后展示旧值。
  useEffect(() => {
    const server = servers.find((item) => item.id === selectedId);
    if (server && !editing) setForm(formFromServer(server));
  }, [servers, selectedId, editing]);

  // 选中 Server 时退出编辑并清除提示。
  function selectServer(id: string) {
    setSelectedId(id);
    setEditing(false);
    setNotice('');
  }

  // 新建 Server：清空选中项与工具/诊断面板，进入表单态。
  function startCreate() {
    setSelectedId('');
    setEditing(true);
    setForm(emptyForm());
    setTools([]);
    setTestResult(null);
    setRefreshResult(null);
    setNotice('');
  }

  // 通用字段更新器，保持其他表单字段不变。
  function update<K extends keyof ServerForm>(key: K, value: ServerForm[K]) {
    setForm((prev) => ({ ...prev, [key]: value }));
  }

  // 保存前校验认证方式：未选择或已停用都不允许提交。
  async function save() {
    if (!form.auth_method_id) {
      setError('请选择已配置的认证方式。');
      return;
    }
    if (selectedMethod && !selectedMethod.enabled) {
      setError('所选认证方式已停用，请先在“认证方式管理”中启用或另选一个。');
      return;
    }
    setBusy('save');
    setError('');
    setNotice('');
    try {
      const payload = buildPayload(form, editing && Boolean(selected));
      // 新建后回选新 Server；更新时保留当前选中项。
      if (!editing || !selected) {
        const created = await api.createServer(payload);
        await loadServers(created.id);
        setEditing(false);
        setNotice('MCP Server 已创建，请刷新工具并配置风险等级。');
      } else {
        await api.updateServer(selected.id, payload);
        await loadServers(selected.id);
        setEditing(false);
        setNotice('配置已保存。');
      }
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setBusy('');
    }
  }

  // Server 级操作状态机：删除需确认；test/refresh 只更新对应结果面板，其余操作刷新列表。
  async function serverAction(id: string, action: 'enable' | 'disable' | 'delete' | 'test' | 'refresh') {
    if (action === 'delete' && !window.confirm('确定删除这个 MCP Server 及其工具配置吗？')) return;
    setBusy(`${action}-${id}`);
    setError('');
    setNotice('');
    try {
      if (action === 'enable' || action === 'disable') {
        // 启停：操作后刷新列表并保留当前选中。
        await (action === 'enable' ? api.enableServer(id) : api.disableServer(id));
        await loadServers(id);
      } else if (action === 'delete') {
        // 删除：回到列表默认选中项。
        await api.deleteServer(id);
        await loadServers();
      } else if (action === 'test') {
        // 连通性测试：只替换诊断结果。
        setTestResult(await api.testServer(id));
      } else {
        // 刷新工具：同时更新工具表、刷新统计与 Server 状态。
        const result = await api.refreshTools(id);
        setRefreshResult(result);
        await loadTools(id);
        await loadServers(id);
      }
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setBusy('');
    }
  }

  // 工具风险/启停即时保存，成功后只替换本地列表中的对应行。
  async function patchTool(tool: McpTool, patch: { risk_level?: string; enabled?: boolean }) {
    if (!selected) return;
    setError('');
    try {
      const updated = await api.patchTool(selected.id, tool.id, patch);
      setTools((prev) => prev.map((item) => (item.id === updated.id ? updated : item)));
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    }
  }

  // 打开调试面板：按 schema 预填必填参数，无字段时用 value 占位。
  function startInvoke(tool: McpTool) {
    setInvokeTool(tool);
    setInvokeResult(null);
    const schema = tool.normalized_schema || {};
    const properties = schema.properties && typeof schema.properties === 'object' ? schema.properties as Json : {};
    const required = Array.isArray(schema.required) ? schema.required.map(String) : [];
    const args: Json = {};
    for (const key of required) args[key] = '';
    if (Object.keys(properties).length === 0) args.value = '';
    setInvokeArgs(JSON.stringify(args, null, 2));
  }

  // 执行调试调用：写操作触发审批时给出提示，结果保留在面板中。
  async function invoke() {
    if (!selected || !invokeTool) return;
    setBusy('invoke');
    setError('');
    setInvokeResult(null);
    try {
      const args = parseObject(invokeArgs, '调用参数');
      const result = await api.invokeTool(selected.id, invokeTool.id, args);
      setInvokeResult(result);
      if (result.approval_required) setNotice('该调用需要审批，请到审批中心处理后重试。');
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setBusy('');
    }
  }

  // OAuth2 第一步：获取 state 并打开授权页，回填 state 等待回调。
  async function authorize() {
    if (!selected) return;
    setBusy('oauth');
    setError('');
    try {
      const result = await api.oauthAuthorize(selected.id);
      setOauthState(result.state);
      window.open(result.authorization_url, '_blank', 'noopener,noreferrer');
      setNotice('已在新窗口打开授权页面，回调后填入 code 完成绑定。');
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setBusy('');
    }
  }

  // OAuth2 第二步：用 state + code 完成绑定。
  async function callback() {
    if (!selected) return;
    setBusy('oauth');
    setError('');
    try {
      await api.oauthCallback(selected.id, oauthCode.trim(), oauthState.trim());
      setNotice('OAuth2 授权已完成。');
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setBusy('');
    }
  }

  // 调用结果可含 ECharts 配置与大快照 ID，分别触发图表和快照入口。
  const chart = invokeResult ? findEChartOption(invokeResult) : null;
  const invokeSummary = invokeResult ? invokeResult.summary : undefined;
  const snapshotId = invokeSummary && typeof invokeSummary === 'object'
    ? (invokeSummary as Json).snapshot_id
    : undefined;

  // 页面按“表单编辑 / Server 详情 / 工具注册表 / 调用调试”分段渲染；弹窗由父组件控制。
  return (
    <div className="page">
      <header className="page-header">
        <div>
          <h1>MCP 管理</h1>
          <p className="muted">配置数据源、校验连通性、管理工具风险等级并调试真实调用。</p>
        </div>
        <button className="btn btn-primary" onClick={startCreate}>
          ＋ 新增 Server
        </button>
      </header>

      {error && <div className="inline-error">{error}</div>}
      {notice && <div className="inline-notice">{notice}</div>}

      <div className="mcp-layout">
        <section className="server-list panel">
          <h2>Server 列表</h2>
          {servers.length === 0 && <p className="muted">暂无 MCP Server，先新增一个。</p>}
          {servers.map((server) => (
            <div
              key={server.id}
              className={`server-row ${selectedId === server.id ? 'active' : ''}`}
            >
              <button className="server-name" onClick={() => selectServer(server.id)}>
                <strong>{server.name}</strong>
                <span className="muted block">{server.server_alias}</span>
              </button>
              <span className={`chip ${server.enabled ? 'chip-completed' : 'chip-failed'}`}>
                {server.enabled ? '已启用' : '已停用'}
              </span>
              <div className="server-actions">
                <button
                  className="btn btn-small"
                  disabled={busy === `test-${server.id}`}
                  onClick={() => void serverAction(server.id, 'test')}
                >
                  测试
                </button>
                <button
                  className="btn btn-small"
                  disabled={busy === `refresh-${server.id}`}
                  onClick={() => void serverAction(server.id, 'refresh')}
                >
                  刷新
                </button>
                <button
                  className="btn btn-small"
                  disabled={busy === `enable-${server.id}` || busy === `disable-${server.id}`}
                  onClick={() => void serverAction(server.id, server.enabled ? 'disable' : 'enable')}
                >
                  {server.enabled ? '停用' : '启用'}
                </button>
                <button
                  className="btn btn-small btn-danger"
                  disabled={busy === `delete-${server.id}`}
                  onClick={() => void serverAction(server.id, 'delete')}
                >
                  删除
                </button>
              </div>
              {server.last_error && <div className="muted small">{server.last_error}</div>}
            </div>
          ))}
        </section>

        <section className="server-detail panel">
          <div className="detail-header">
            <div>
              <h2>{editing ? (selected ? '编辑 Server' : '新增 Server') : selected?.name || 'Server 配置'}</h2>
              <p className="muted small">
                {selected ? `别名 ${selected.server_alias} · 状态 ${selected.status || '未知'}` : '填写连接信息后保存'}
              </p>
            </div>
            {selected && !editing && (
              <button className="btn btn-small" onClick={() => setEditing(true)}>
                编辑
              </button>
            )}
          </div>

          {(!selected || editing) && (
            <div className="form-grid">
              <label>
                <span>名称</span>
                <input value={form.name} onChange={(event) => update('name', event.target.value)} placeholder="销售数据服务" />
              </label>
              <label>
                <span>别名（唯一，创建后不可修改）</span>
                <input
                  value={form.server_alias}
                  disabled={editing && Boolean(selected)}
                  onChange={(event) => update('server_alias', event.target.value)}
                  placeholder="sales"
                />
              </label>
              <label className="span-2">
                <span>业务域描述</span>
                <input
                  value={form.domain_description}
                  onChange={(event) => update('domain_description', event.target.value)}
                  placeholder="订单、销售、客户等数据的权威来源"
                />
              </label>
              <label>
                <span>传输方式</span>
                <select
                  value={form.transport_type}
                  onChange={(event) => update('transport_type', event.target.value as Transport)}
                >
                  <option value="streamable_http">streamable_http</option>
                  <option value="sse">sse</option>
                  <option value="stdio">stdio</option>
                </select>
              </label>
              <label>
                <span>超时（毫秒）</span>
                <input
                  type="number"
                  min={1000}
                  value={form.timeout_ms}
                  onChange={(event) => update('timeout_ms', event.target.value)}
                />
              </label>
              {form.transport_type === 'stdio' ? (
                <>
                  <label className="span-2">
                    <span>启动命令</span>
                    <input value={form.command} onChange={(event) => update('command', event.target.value)} />
                  </label>
                  <label className="span-2">
                    <span>命令参数（每行一个）</span>
                    <textarea rows={3} value={form.args} onChange={(event) => update('args', event.target.value)} />
                  </label>
                </>
              ) : (
                <label className="span-2">
                  <span>Endpoint URL</span>
                  <input
                    value={form.endpoint_url}
                    onChange={(event) => update('endpoint_url', event.target.value)}
                    placeholder="https://example.com/mcp"
                  />
                </label>
              )}
              <label>
                <span>权限模式</span>
                <select
                  value={form.permission_mode}
                  onChange={(event) => update('permission_mode', event.target.value as ServerForm['permission_mode'])}
                >
                  <option value="read_only">read_only（只读免审批）</option>
                  <option value="confirm_write">confirm_write（写操作需确认）</option>
                </select>
              </label>
              <label>
                <span>认证方式</span>
                <select
                  value={form.auth_method_id}
                  onChange={(event) => update('auth_method_id', event.target.value)}
                >
                  <option value="">请选择认证方式</option>
                  {selectableMethods.map((method) => (
                    <option key={method.id} value={method.id}>
                      {method.name}（{method.auth_type}{method.enabled ? '' : ' · 已停用'}）
                    </option>
                  ))}
                </select>
              </label>
              <p className="muted small span-2 auth-select-hint">
                凭证统一在“认证方式管理”中维护，此处只选择已配置的认证方式。
              </p>
              {!authLoading && selectableMethods.length === 0 && (
                <div className="inline-notice span-2 auth-empty">
                  <span>还没有可用的认证方式，请先到“认证方式管理”创建并启用。</span>
                  <button
                    className="btn btn-small"
                    onClick={() => {
                      setEditing(false);
                      onOpenAuthMethods();
                    }}
                  >
                    前往创建
                  </button>
                </div>
              )}
              {selectedMethod && !selectedMethod.enabled && (
                <p className="error-text small span-2">所选认证方式已停用，保存前请先启用。</p>
              )}
              <div className="form-actions span-2">
                <button className="btn btn-primary" disabled={busy === 'save'} onClick={() => void save()}>
                  {busy === 'save' ? '保存中…' : '保存配置'}
                </button>
                {editing && selected && (
                  <button className="btn" onClick={() => { setEditing(false); setForm(formFromServer(selected)); }}>
                    取消
                  </button>
                )}
              </div>
            </div>
          )}

          {selected && !editing && (
            <div className="detail-view">
              <dl className="detail-list">
                <div><dt>业务域</dt><dd>{selected.domain_description || '未填写'}</dd></div>
                <div><dt>传输方式</dt><dd>{selected.transport_type}</dd></div>
                <div><dt>地址</dt><dd>{selected.endpoint_url || selected.command || '—'}</dd></div>
                <div><dt>权限模式</dt><dd>{selected.permission_mode}</dd></div>
                <div>
                  <dt>认证方式</dt>
                  <dd>
                    {selected.auth_method_name || '—'}
                    {selected.auth_type && <span className="muted block small">{selected.auth_type}</span>}
                  </dd>
                </div>
                <div><dt>更新时间</dt><dd>{selected.updated_at ? new Date(selected.updated_at).toLocaleString() : '—'}</dd></div>
              </dl>

              <div className="detail-actions">
                <button className="btn" disabled={busy === `test-${selected.id}`} onClick={() => void serverAction(selected.id, 'test')}>
                  连通性测试
                </button>
                <button className="btn" disabled={busy === `refresh-${selected.id}`} onClick={() => void serverAction(selected.id, 'refresh')}>
                  刷新工具
                </button>
                {oauthSelected && (
                  <button className="btn" disabled={busy === 'oauth'} onClick={() => void authorize()}>
                    OAuth2 授权
                  </button>
                )}
              </div>

              {testResult && (
                <div className="test-result">
                  <h3>连通性测试{testResult.success ? '通过' : '未通过'}</h3>
                  {testResult.phases.map((phase) => (
                    <div className={`phase ${phase.success ? 'ok' : 'bad'}`} key={phase.phase}>
                      <strong>{PHASE_LABELS[phase.phase] || phase.phase}</strong>
                      <span>{phase.success ? '成功' : '失败'}</span>
                      {phase.latency_ms !== undefined && <span className="muted">{phase.latency_ms} ms</span>}
                      {phase.http_status !== undefined && <span className="muted">HTTP {phase.http_status}</span>}
                      {phase.tool_count !== undefined && <span className="muted">工具 {phase.tool_count} 个</span>}
                      {phase.error ? <pre>{asText(phase.error)}</pre> : null}
                      {phase.warnings && phase.warnings.length > 0 && (
                        <pre>{phase.warnings.join('\n')}</pre>
                      )}
                    </div>
                  ))}
                </div>
              )}

              {refreshResult && (
                <div className="inline-notice">
                  发现 {refreshResult.discovered} 个工具：新增 {refreshResult.added}、更新 {refreshResult.updated}、移除 {refreshResult.removed}。
                </div>
              )}

              {oauthSelected && (
                <div className="oauth-box">
                  <h3>OAuth2 回调</h3>
                  <div className="form-grid">
                    <label>
                      <span>State</span>
                      <input value={oauthState} onChange={(event) => setOauthState(event.target.value)} placeholder="授权后返回" />
                    </label>
                    <label>
                      <span>Code</span>
                      <input value={oauthCode} onChange={(event) => setOauthCode(event.target.value)} />
                    </label>
                  </div>
                  <button className="btn btn-small" disabled={busy === 'oauth' || !oauthState || !oauthCode} onClick={() => void callback()}>
                    完成授权
                  </button>
                </div>
              )}
            </div>
          )}
        </section>
      </div>

      {selected && !editing && (
        <section className="panel tools-panel">
          <div className="detail-header">
            <div>
              <h2>工具注册表</h2>
              <p className="muted small">共 {tools.length} 个工具。风险等级和启停状态可即时修改。</p>
            </div>
          </div>
          {tools.length === 0 && <p className="muted">还没有工具，点击“刷新工具”从 MCP Server 发现工具。</p>}
          <div className="tool-table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>工具</th>
                  <th>风险等级</th>
                  <th>状态</th>
                  <th>说明</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {tools.map((tool) => (
                  <tr key={tool.id}>
                    <td>
                      <strong>{tool.original_tool_name}</strong>
                      <div className="muted small">{tool.namespaced_tool_name}</div>
                    </td>
                    <td>
                      <select
                        value={tool.risk_level}
                        onChange={(event) => void patchTool(tool, { risk_level: event.target.value })}
                      >
                        <option value="READ">READ</option>
                        <option value="WRITE">WRITE</option>
                        <option value="DANGEROUS">DANGEROUS</option>
                      </select>
                      {tool.risk_explicit && <div className="muted small">已手动指定</div>}
                    </td>
                    <td>
                      <label className="inline-check">
                        <input
                          type="checkbox"
                          checked={tool.enabled}
                          onChange={(event) => void patchTool(tool, { enabled: event.target.checked })}
                        />
                        启用
                      </label>
                      <div className={`muted small ${tool.available ? '' : 'error-text'}`}>
                        {tool.available ? 'Schema 可用' : tool.unavailable_reason || 'Schema 异常'}
                      </div>
                    </td>
                    <td className="tool-desc">{tool.description || '—'}</td>
                    <td>
                      <button className="btn btn-small" onClick={() => startInvoke(tool)}>调试调用</button>
                      <details className="schema-details">
                        <summary>Schema</summary>
                        <pre>{asText(tool.normalized_schema || tool.original_schema)}</pre>
                      </details>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {invokeTool && (
        <section className="panel invoke-panel">
          <div className="detail-header">
            <div>
              <h2>调用调试：{invokeTool.namespaced_tool_name}</h2>
              <p className="muted small">参数为 JSON 对象；写操作可能需要先在审批中心批准。</p>
            </div>
            <button className="btn btn-ghost" onClick={() => setInvokeTool(null)}>关闭</button>
          </div>
          <textarea rows={7} value={invokeArgs} onChange={(event) => setInvokeArgs(event.target.value)} />
          <div className="tool-actions">
            <button className="btn btn-primary" disabled={busy === 'invoke'} onClick={() => void invoke()}>
              {busy === 'invoke' ? '调用中…' : '执行调用'}
            </button>
          </div>
          {invokeResult && (
            <div className="invoke-result">
              <h3>调用结果</h3>
              {invokeResult.approval_required && (
                <div className="inline-notice">
                  需要审批，审批 ID：{invokeResult.approval_id}
                </div>
              )}
              <pre className="code-block">{asText(invokeResult)}</pre>
              {chart && <EChart option={chart} />}
              {typeof snapshotId === 'string' && snapshotId && (
                <button className="btn btn-small" onClick={() => onOpenSnapshot(snapshotId)}>
                  查看数据快照
                </button>
              )}
            </div>
          )}
        </section>
      )}
    </div>
  );
}
