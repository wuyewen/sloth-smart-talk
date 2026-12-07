// 认证方式管理页：集中维护 MCP Server 使用的凭证，前端只展示脱敏值。
import { useCallback, useEffect, useState } from 'react';
import { api, type AuthMethod, type AuthMethodInput, type AuthType, type Json } from '../api';

// 支持的认证类型及其中文说明，选项顺序与后端枚举一致。
const AUTH_TYPES: AuthType[] = ['NONE', 'API_KEY', 'BEARER', 'CUSTOM_HEADER', 'OAUTH2'];
const AUTH_TYPE_LABELS: Record<AuthType, string> = {
  NONE: 'NONE（无需凭证）',
  API_KEY: 'API_KEY（请求头密钥）',
  BEARER: 'BEARER（Bearer Token）',
  CUSTOM_HEADER: 'CUSTOM_HEADER（自定义请求头）',
  OAUTH2: 'OAUTH2（授权码 / 客户端凭证）',
};
// OAuth2 的非敏感文本字段，留空字段不会写入配置。
const OAUTH_TEXT_FIELDS = [
  'authorization_url',
  'token_url',
  'client_id',
  'scope',
  'audience',
  'redirect_uri',
  'resource',
  'grant_type',
] as const;
type OAuthTextField = (typeof OAUTH_TEXT_FIELDS)[number];

// 自定义请求头行：value 是用户输入，masked 是后端返回的脱敏展示值。
interface HeaderRow {
  id: number;
  name: string;
  value: string;
  masked: string;
}

// 表单模型：同时承载五类认证配置，切换类型时只读取对应字段。
interface MethodForm {
  name: string;
  auth_type: AuthType;
  description: string;
  enabled: boolean;
  header_name: string;
  prefix: string;
  key: string;
  token: string;
  headers: HeaderRow[];
  authorization_url: string;
  token_url: string;
  client_id: string;
  client_secret: string;
  scope: string;
  audience: string;
  redirect_uri: string;
  resource: string;
  grant_type: string;
}

// 把配置值安全转成字符串，避免 null/undefined 进入输入框。
function text(value: unknown): string {
  if (typeof value === 'string') return value;
  if (value === null || value === undefined) return '';
  return String(value);
}

// 列表与输入框仅展示脱敏值，真实凭证始终由后端保存。
// The API already returns masked secrets; this also covers header values that
// do not look like secrets to the backend masker.
function mask(value: unknown): string {
  const raw = text(value);
  if (!raw) return '';
  if (/^[*]+$/.test(raw) || /^.{3}---.{4}$/.test(raw)) return raw;
  if (raw.length <= 8) return '*'.repeat(raw.length);
  return `${raw.slice(0, 3)}---${raw.slice(-4)}`;
}

// 从配置中取出自定义请求头，非对象值忽略。
function headerEntries(config: Json): [string, string][] {
  const headers = config.headers;
  if (!headers || typeof headers !== 'object' || Array.isArray(headers)) return [];
  return Object.entries(headers as Record<string, unknown>).map(([name, value]) => [name, text(value)]);
}

// 新建表单的默认值：默认启用、认证类型为 NONE。
function emptyForm(): MethodForm {
  return {
    name: '',
    auth_type: 'NONE',
    description: '',
    enabled: true,
    header_name: 'X-API-Key',
    prefix: '',
    key: '',
    token: '',
    headers: [],
    authorization_url: '',
    token_url: '',
    client_id: '',
    client_secret: '',
    scope: '',
    audience: '',
    redirect_uri: '',
    resource: '',
    grant_type: '',
  };
}

// 编辑态回填：凭证字段留空，只用 masked 展示当前值。
function formFromMethod(method: AuthMethod): MethodForm {
  const config = method.config || {};
  const form = emptyForm();
  return {
    ...form,
    name: method.name,
    auth_type: method.auth_type,
    description: method.description || '',
    enabled: method.enabled,
    header_name: text(config.header_name) || 'X-API-Key',
    prefix: text(config.prefix),
    authorization_url: text(config.authorization_url),
    token_url: text(config.token_url),
    client_id: text(config.client_id),
    scope: text(config.scope),
    audience: text(config.audience),
    redirect_uri: text(config.redirect_uri),
    resource: text(config.resource),
    grant_type: text(config.grant_type),
    headers: headerEntries(config).map(([name, value], index) => ({
      id: index + 1,
      name,
      value: '',
      masked: mask(value),
    })),
  };
}

// 列表摘要按认证类型展示，并对密钥做脱敏。
function configSummary(method: AuthMethod): string {
  const config = method.config || {};
  // 按认证类型生成不同摘要，未知类型兜底为无需凭证。
  switch (method.auth_type) {
    case 'API_KEY':
      return [
        `Header ${text(config.header_name) || 'X-API-Key'}`,
        text(config.prefix) ? `前缀 ${text(config.prefix)}` : '',
        config.key ? `Key ${mask(config.key)}` : '',
      ].filter(Boolean).join(' · ');
    case 'BEARER':
      return config.token ? `Token ${mask(config.token)}` : '未配置 Token';
    case 'CUSTOM_HEADER': {
      const entries = headerEntries(config);
      return entries.length
        ? `请求头 ${entries.map(([name, value]) => `${name}: ${mask(value)}`).join('；')}`
        : '未配置请求头';
    }
    case 'OAUTH2':
      return [
        `Token URL ${text(config.token_url) || '—'}`,
        config.client_id ? `Client ID ${text(config.client_id)}` : '',
        config.client_secret ? `Secret ${mask(config.client_secret)}` : '',
      ].filter(Boolean).join(' · ');
    default:
      return '无需凭证';
  }
}

// 时间展示：无效时间原样返回，避免界面显示 Invalid Date。
function formatTime(value?: string): string {
  if (!value) return '—';
  const time = new Date(value);
  return Number.isNaN(time.getTime()) ? value : time.toLocaleString();
}

// 判断配置是否被修改；密钥类字段只有输入新值才算变更。
function configTouched(form: MethodForm, original: AuthMethod | null): boolean {
  if (!original) return true;
  const config = original.config || {};
  // 只有当前认证类型对应的配置变化才算 touched。
  switch (form.auth_type) {
    case 'API_KEY':
      return (
        form.header_name !== (text(config.header_name) || 'X-API-Key') ||
        form.prefix !== text(config.prefix) ||
        Boolean(form.key)
      );
    case 'BEARER':
      return Boolean(form.token);
    case 'CUSTOM_HEADER': {
      const before = headerEntries(config);
      if (before.length !== form.headers.length) return true;
      return form.headers.some(
        (row, index) => row.name !== before[index][0] || Boolean(row.value),
      );
    }
    case 'OAUTH2':
      return OAUTH_TEXT_FIELDS.some((field) => form[field] !== text(config[field]))
        || Boolean(form.client_secret);
    default:
      return false;
  }
}

// 变更凭证时按类型校验必填项，返回缺失字段的中文提示。
function missingCredential(form: MethodForm, original: AuthMethod | null): string {
  const config = original?.config || {};
  // 必填校验随认证类型变化。
  switch (form.auth_type) {
    case 'API_KEY':
      return form.key.trim() ? '' : 'API Key';
    case 'BEARER':
      return form.token.trim() ? '' : 'Bearer Token';
    case 'CUSTOM_HEADER': {
      if (!form.headers.some((row) => row.name.trim())) return '至少一个请求头名称';
      if (form.headers.some((row) => row.name.trim() && !row.value.trim())) {
        return '所有请求头的值';
      }
      return '';
    }
    case 'OAUTH2':
      if (!form.token_url.trim()) return 'Token URL';
      if (config.client_secret && !form.client_secret.trim()) return 'Client Secret';
      return '';
    default:
      return '';
  }
}

// 根据当前认证类型组装提交给后端的配置对象。
function buildConfig(form: MethodForm): Json {
  // 按认证类型裁剪配置，避免把无关字段提交给后端。
  switch (form.auth_type) {
    case 'API_KEY':
      return {
        header_name: form.header_name.trim() || 'X-API-Key',
        prefix: form.prefix,
        key: form.key,
      };
    case 'BEARER':
      return { token: form.token };
    case 'CUSTOM_HEADER':
      return {
        headers: Object.fromEntries(
          form.headers
            .filter((row) => row.name.trim())
            .map((row) => [row.name.trim(), row.value]),
        ),
      };
    case 'OAUTH2': {
      const config: Json = {};
      for (const field of OAUTH_TEXT_FIELDS) {
        const value = form[field as OAuthTextField].trim();
        if (value) config[field] = value;
      }
      if (form.client_secret) config.client_secret = form.client_secret;
      return config;
    }
    default:
      return {};
  }
}

export default function AuthMethods() {
  // methods/selectedId/original/form 构成列表 + 编辑表单状态；editing 区分查看与编辑。
  // loading/busy/error/notice 分别控制加载态、按钮禁用、错误与成功提示。
  const [methods, setMethods] = useState<AuthMethod[]>([]);
  const [selectedId, setSelectedId] = useState('');
  const [original, setOriginal] = useState<AuthMethod | null>(null);
  const [form, setForm] = useState<MethodForm>(emptyForm());
  const [editing, setEditing] = useState(false);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  // 列表选中项；编辑态以 original 为准，不受列表刷新影响。
  const selected = methods.find((method) => method.id === selectedId) || null;

  // 拉取列表并尽量保留 preferredId；删除或新建后用它回选目标项。
  const loadMethods = useCallback(async (preferredId?: string) => {
    setLoading(true);
    try {
      const items = await api.listAuthMethods();
      setMethods(items);
      const nextId = preferredId && items.some((item) => item.id === preferredId)
        ? preferredId
        : items[0]?.id || '';
      setSelectedId(nextId);
      return items;
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
      return [];
    } finally {
      setLoading(false);
    }
  }, []);

  // 首次挂载加载认证方式列表。
  useEffect(() => {
    void loadMethods();
  }, [loadMethods]);

  // 进入新建：清空原始数据与表单，重置错误/提示。
  function startCreate() {
    setOriginal(null);
    setForm(emptyForm());
    setEditing(true);
    setError('');
    setNotice('');
  }

  // 进入编辑：从选中认证方式回填表单，注意密钥字段留空。
  function startEdit(method: AuthMethod) {
    setOriginal(method);
    setForm(formFromMethod(method));
    setSelectedId(method.id);
    setEditing(true);
    setError('');
    setNotice('');
  }

  // 取消编辑：恢复原始表单或空表单，不提交任何变更。
  function cancelEdit() {
    setEditing(false);
    setOriginal(null);
    setForm(original ? formFromMethod(original) : emptyForm());
  }

  // 通用字段更新器，保持其他表单字段不变。
  function update<K extends keyof MethodForm>(key: K, value: MethodForm[K]) {
    setForm((prev) => ({ ...prev, [key]: value }));
  }

  // 自定义请求头按行 ID 局部更新。
  function updateHeader(id: number, key: 'name' | 'value', value: string) {
    setForm((prev) => ({
      ...prev,
      headers: prev.headers.map((row) => (row.id === id ? { ...row, [key]: value } : row)),
    }));
  }

  // 新增一行空请求头，用时间戳作为临时行 ID。
  function addHeader() {
    setForm((prev) => ({
      ...prev,
      headers: [...prev.headers, { id: Date.now(), name: '', value: '', masked: '' }],
    }));
  }

  // 删除指定请求头行。
  function removeHeader(id: number) {
    setForm((prev) => ({ ...prev, headers: prev.headers.filter((row) => row.id !== id) }));
  }

  // 保存前校验名称与凭证；仅当类型或配置变化时才提交 auth_type/config。
  async function save() {
    if (!form.name.trim()) {
      setError('请填写认证方式名称。');
      return;
    }
    // 未修改配置时只更新名称/描述/状态，避免覆盖后端已保存的密钥。
    const authTypeChanged = Boolean(original && original.auth_type !== form.auth_type);
    const touched = configTouched(form, original);
    if (!original || authTypeChanged || touched) {
      const missing = missingCredential(form, original);
      if (missing) {
        setError(
          `请填写${missing}。密钥输入框留空表示不修改；${authTypeChanged ? '修改认证类型需要重新填写凭证。' : '修改认证参数需要重新填写凭证。'}`,
        );
        return;
      }
    }
    const payload: AuthMethodInput = {
      name: form.name.trim(),
      description: form.description.trim(),
      enabled: form.enabled,
    };
    if (!original || authTypeChanged || touched) {
      payload.auth_type = form.auth_type;
      payload.config = buildConfig(form);
    }
    setBusy('save');
    setError('');
    setNotice('');
    try {
      const saved = original
        ? await api.updateAuthMethod(original.id, payload)
        : await api.createAuthMethod(payload);
      await loadMethods(saved.id);
      setEditing(false);
      setOriginal(null);
      setForm(emptyForm());
      setNotice(original ? '认证方式已更新。' : '认证方式已创建。');
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setBusy('');
    }
  }

  // 启用/停用：若正在编辑同一项则退出编辑，刷新后保留选中。
  async function toggle(method: AuthMethod) {
    setBusy(`${method.enabled ? 'disable' : 'enable'}-${method.id}`);
    setError('');
    setNotice('');
    try {
      await (method.enabled
        ? api.disableAuthMethod(method.id)
        : api.enableAuthMethod(method.id));
      if (editing && original?.id === method.id) {
        setEditing(false);
        setOriginal(null);
      }
      await loadMethods(method.id);
      setNotice(method.enabled ? '认证方式已停用。' : '认证方式已启用。');
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setBusy('');
    }
  }

  // 删除前二次确认；若被 MCP Server 引用则提示先修改引用。
  async function remove(method: AuthMethod) {
    if (!window.confirm(`确定删除认证方式“${method.name}”吗？`)) return;
    setBusy(`delete-${method.id}`);
    setError('');
    setNotice('');
    try {
      await api.deleteAuthMethod(method.id);
      if (editing && original?.id === method.id) {
        setEditing(false);
        setOriginal(null);
      }
      await loadMethods();
      setNotice('认证方式已删除。');
    } catch (caught) {
      const detail = caught instanceof Error ? caught.message : String(caught);
      setError(detail.includes('使用')
        ? `${detail}。请先修改引用该认证方式的 MCP Server。`
        : detail);
    } finally {
      setBusy('');
    }
  }

  // 当前原始配置的脱敏值，用作密码框 placeholder。
  const config = original?.config || {};
  const keyMask = mask(config.key);
  const tokenMask = mask(config.token);
  const clientSecretMask = mask(config.client_secret);

  // 页面在“查看选中项 / 编辑表单 / 空状态”之间切换；错误与通知始终显示在列表上方。
  return (
    <div className="page">
      <header className="page-header">
        <div>
          <h1>认证方式管理</h1>
          <p className="muted">集中配置 MCP Server 使用的凭证；列表与表单仅显示脱敏值。</p>
        </div>
        <button className="btn btn-primary" onClick={startCreate}>＋ 新增认证方式</button>
      </header>

      {error && <div className="inline-error">{error}</div>}
      {notice && <div className="inline-notice">{notice}</div>}

      <div className="auth-layout">
        <section className="panel auth-list">
          <h2>认证方式列表</h2>
          {loading && <div className="loading">加载中…</div>}
          {!loading && methods.length === 0 && (
            <p className="muted">暂无认证方式，先新增一个供 MCP Server 使用。</p>
          )}
          {methods.map((method) => (
            <div
              key={method.id}
              className={`auth-row ${selectedId === method.id && !editing ? 'active' : ''}`}
            >
              <button className="auth-row-main" onClick={() => startEdit(method)}>
                <strong>{method.name}</strong>
                <span className="muted small block">{AUTH_TYPE_LABELS[method.auth_type] || method.auth_type}</span>
                <span className="muted small block">{method.description || '暂无描述'}</span>
                <span className="auth-summary small block">{configSummary(method)}</span>
                <span className="muted small block">创建于 {formatTime(method.created_at)}</span>
              </button>
              <span className={`chip ${method.enabled ? 'chip-completed' : 'chip-failed'}`}>
                {method.enabled ? '已启用' : '已停用'}
              </span>
              <div className="auth-actions">
                <button className="btn btn-small" onClick={() => startEdit(method)}>编辑</button>
                <button
                  className="btn btn-small"
                  disabled={busy.startsWith(`${method.enabled ? 'disable' : 'enable'}-${method.id}`)}
                  onClick={() => void toggle(method)}
                >
                  {method.enabled ? '停用' : '启用'}
                </button>
                <button
                  className="btn btn-small btn-danger"
                  disabled={busy === `delete-${method.id}`}
                  onClick={() => void remove(method)}
                >
                  删除
                </button>
              </div>
            </div>
          ))}
        </section>

        <section className="panel auth-editor">
          <div className="detail-header">
            <div>
              <h2>{editing ? (original ? `编辑：${original.name}` : '新增认证方式') : selected?.name || '认证方式配置'}</h2>
              <p className="muted small">
                {editing ? '凭证以脱敏形式展示，留空表示不修改。' : '选择左侧列表中的认证方式可查看与编辑。'}
              </p>
            </div>
            {editing && (
              <button className="btn btn-small" onClick={cancelEdit}>取消</button>
            )}
          </div>

          {!editing && selected && (
            <div className="detail-view">
              <dl className="detail-list">
                <div><dt>名称</dt><dd>{selected.name}</dd></div>
                <div><dt>类型</dt><dd>{AUTH_TYPE_LABELS[selected.auth_type] || selected.auth_type}</dd></div>
                <div className="span-2"><dt>描述</dt><dd>{selected.description || '—'}</dd></div>
                <div className="span-2"><dt>配置摘要</dt><dd>{configSummary(selected)}</dd></div>
                <div><dt>状态</dt><dd>{selected.enabled ? '已启用' : '已停用'}</dd></div>
                <div><dt>更新时间</dt><dd>{formatTime(selected.updated_at)}</dd></div>
              </dl>
              <button className="btn btn-primary" onClick={() => startEdit(selected)}>编辑认证方式</button>
            </div>
          )}

          {!editing && !selected && !loading && (
            <p className="muted">还没有选中的认证方式，点击“新增认证方式”开始配置。</p>
          )}

          {editing && (
            <div className="form-grid">
              <label className="span-2">
                <span>名称（唯一）</span>
                <input
                  value={form.name}
                  onChange={(event) => update('name', event.target.value)}
                  placeholder="例如：生产环境 API Key"
                />
              </label>
              <label>
                <span>认证类型</span>
                <select
                  value={form.auth_type}
                  onChange={(event) => update('auth_type', event.target.value as AuthType)}
                >
                  {AUTH_TYPES.map((type) => (
                    <option key={type} value={type}>{AUTH_TYPE_LABELS[type]}</option>
                  ))}
                </select>
              </label>
              <div className="auth-check">
                <span>状态</span>
                <label className="inline-check">
                  <input
                    type="checkbox"
                    checked={form.enabled}
                    onChange={(event) => update('enabled', event.target.checked)}
                  />
                  启用
                </label>
              </div>
              <label className="span-2">
                <span>描述</span>
                <input
                  value={form.description}
                  onChange={(event) => update('description', event.target.value)}
                  placeholder="用途、所属系统等说明"
                />
              </label>

              {original && (
                <p className="auth-hint span-2 small">
                  密钥输入框留空表示不修改；修改认证类型需要重新填写凭证。
                </p>
              )}

              {form.auth_type === 'API_KEY' && (
                <>
                  <label>
                    <span>Header 名称</span>
                    <input
                      value={form.header_name}
                      onChange={(event) => update('header_name', event.target.value)}
                      placeholder="X-API-Key"
                    />
                  </label>
                  <label>
                    <span>前缀（可选）</span>
                    <input
                      value={form.prefix}
                      onChange={(event) => update('prefix', event.target.value)}
                      placeholder="Bearer 或 sk-"
                    />
                  </label>
                  <label className="span-2">
                    <span>API Key{original ? '（留空表示不修改）' : ''}</span>
                    <input
                      type="password"
                      autoComplete="new-password"
                      value={form.key}
                      onChange={(event) => update('key', event.target.value)}
                      placeholder={keyMask ? `当前：${keyMask}` : '必填'}
                    />
                  </label>
                </>
              )}

              {form.auth_type === 'BEARER' && (
                <label className="span-2">
                  <span>Bearer Token{original ? '（留空表示不修改）' : ''}</span>
                  <input
                    type="password"
                    autoComplete="new-password"
                    value={form.token}
                    onChange={(event) => update('token', event.target.value)}
                    placeholder={tokenMask ? `当前：${tokenMask}` : '必填'}
                  />
                </label>
              )}

              {form.auth_type === 'CUSTOM_HEADER' && (
                <div className="span-2 auth-headers">
                  <span className="auth-field-label">自定义请求头</span>
                  {form.headers.length === 0 && <p className="muted small">至少添加一个请求头。</p>}
                  {form.headers.map((row) => (
                    <div className="auth-header-row" key={row.id}>
                      <input
                        value={row.name}
                        onChange={(event) => updateHeader(row.id, 'name', event.target.value)}
                        placeholder="Header 名称"
                      />
                      <input
                        type="password"
                        autoComplete="new-password"
                        value={row.value}
                        onChange={(event) => updateHeader(row.id, 'value', event.target.value)}
                        placeholder={row.masked ? `当前：${row.masked}（留空不修改）` : 'Header 值'}
                      />
                      <button
                        className="btn btn-small btn-danger"
                        onClick={() => removeHeader(row.id)}
                        aria-label="删除请求头"
                      >
                        ✕
                      </button>
                    </div>
                  ))}
                  <button className="btn btn-small" onClick={addHeader}>＋ 添加请求头</button>
                </div>
              )}

              {form.auth_type === 'OAUTH2' && (
                <>
                  <label className="span-2">
                    <span>Authorization URL</span>
                    <input
                      value={form.authorization_url}
                      onChange={(event) => update('authorization_url', event.target.value)}
                    />
                  </label>
                  <label>
                    <span>Token URL（必填）</span>
                    <input
                      value={form.token_url}
                      onChange={(event) => update('token_url', event.target.value)}
                    />
                  </label>
                  <label>
                    <span>Grant Type</span>
                    <input
                      value={form.grant_type}
                      onChange={(event) => update('grant_type', event.target.value)}
                      placeholder="client_credentials"
                    />
                  </label>
                  <label>
                    <span>Client ID</span>
                    <input
                      value={form.client_id}
                      onChange={(event) => update('client_id', event.target.value)}
                    />
                  </label>
                  <label>
                    <span>Client Secret{original ? '（留空表示不修改）' : ''}</span>
                    <input
                      type="password"
                      autoComplete="new-password"
                      value={form.client_secret}
                      onChange={(event) => update('client_secret', event.target.value)}
                      placeholder={clientSecretMask ? `当前：${clientSecretMask}` : '可选'}
                    />
                  </label>
                  <label>
                    <span>Scope</span>
                    <input
                      value={form.scope}
                      onChange={(event) => update('scope', event.target.value)}
                    />
                  </label>
                  <label>
                    <span>Audience</span>
                    <input
                      value={form.audience}
                      onChange={(event) => update('audience', event.target.value)}
                    />
                  </label>
                  <label>
                    <span>Redirect URI</span>
                    <input
                      value={form.redirect_uri}
                      onChange={(event) => update('redirect_uri', event.target.value)}
                    />
                  </label>
                  <label>
                    <span>Resource</span>
                    <input
                      value={form.resource}
                      onChange={(event) => update('resource', event.target.value)}
                    />
                  </label>
                </>
              )}

              <div className="form-actions span-2">
                <button
                  className="btn btn-primary"
                  disabled={busy === 'save'}
                  onClick={() => void save()}
                >
                  {busy === 'save' ? '保存中…' : '保存认证方式'}
                </button>
                {editing && original && (
                  <button className="btn" onClick={cancelEdit}>取消</button>
                )}
              </div>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
