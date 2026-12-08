import { useCallback, useEffect, useRef, useState } from 'react';
import { api, subscribeRun, type ChatMessage, type Conversation } from './api';
import Approvals from './components/Approvals';
import AuthMethods from './components/AuthMethods';
import ChatPanel from './components/ChatPanel';
import McpManager from './components/McpManager';
import Sidebar, { type View } from './components/Sidebar';
import SnapshotView from './components/SnapshotView';
import { applyRunEvent, createRun, type LiveRun } from './runState';

function messageOf(text: string, id: string): ChatMessage {
  return {
    id,
    role: 'USER',
    message_type: 'TEXT',
    content: text,
    created_at: new Date().toISOString(),
  };
}

export default function App() {
  const [view, setView] = useState<View>('chat');
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [run, setRun] = useState<LiveRun | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [pendingCount, setPendingCount] = useState(0);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [snapshotId, setSnapshotId] = useState<string | null>(null);
  const [authChecked, setAuthChecked] = useState(false);
  const [needLogin, setNeedLogin] = useState(false);
  const [tokenInput, setTokenInput] = useState('');
  const [loginError, setLoginError] = useState('');

  const unsubscribeRef = useRef<(() => void) | null>(null);
  const runRef = useRef<LiveRun | null>(null);
  const finalizedRef = useRef<Set<string>>(new Set());

  const loadConversations = useCallback(async () => {
    try {
      setConversations(await api.listConversations());
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    }
  }, []);

  const loadApprovalCount = useCallback(async () => {
    try {
      const items = await api.listApprovals();
      setPendingCount(items.filter((item) => item.status === 'PENDING').length);
    } catch {
      setPendingCount(0);
    }
  }, []);

  useEffect(() => {
    let active = true;
    void (async () => {
      try {
        await api.me();
        if (!active) return;
        setAuthChecked(true);
        void loadConversations();
        void loadApprovalCount();
      } catch {
        if (!active) return;
        setAuthChecked(true);
        setNeedLogin(true);
      }
    })();
    const timer = window.setInterval(() => void loadApprovalCount(), 10000);
    return () => {
      active = false;
      window.clearInterval(timer);
      unsubscribeRef.current?.();
    };
  }, [loadConversations, loadApprovalCount]);

  async function loadMessages(id: string) {
    try {
      setMessages(await api.listMessages(id));
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    }
  }

  async function finalize(conversationId: string, runId: string) {
    if (finalizedRef.current.has(runId)) return;
    finalizedRef.current.add(runId);
    unsubscribeRef.current?.();
    unsubscribeRef.current = null;
    await Promise.all([loadMessages(conversationId), loadConversations(), loadApprovalCount()]);
    runRef.current = null;
    setRun(null);
    setLoading(false);
  }

  async function send(text: string) {
    const question = text.trim();
    if (!question || loading) return;
    setError('');
    try {
      const response = await api.chat(question, activeId || undefined);
      const conversationId = response.conversation_id;
      if (!activeId) {
        setActiveId(conversationId);
        void loadConversations();
      }
      setMessages((prev) => [...prev, messageOf(question, `local-${response.run_id}`)]);
      const fresh = createRun(response.run_id, conversationId);
      runRef.current = fresh;
      setRun(fresh);
      setLoading(true);
      unsubscribeRef.current = subscribeRun(response.run_id, {
        onEvent: (event) => {
          const current = runRef.current;
          if (!current || current.runId !== response.run_id) return;
          const next = applyRunEvent(current, event);
          runRef.current = next;
          setRun(next);
          if (next.terminal) void finalize(conversationId, response.run_id);
        },
        onError: (message) => {
          setError(message);
          setLoading(false);
        },
      });
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
      setLoading(false);
    }
  }

  async function cancel() {
    const current = runRef.current;
    if (!current) return;
    try {
      await api.cancelRun(current.runId);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    }
  }

  function retry() {
    const failed = runRef.current?.toolCalls.find((call) => call.status === 'failed');
    if (failed) void send(`请重试调用 ${failed.name}，其他条件保持不变。`);
  }

  function newChat() {
    if (loading) return;
    unsubscribeRef.current?.();
    unsubscribeRef.current = null;
    setActiveId(null);
    setMessages([]);
    setRun(null);
    runRef.current = null;
    setError('');
    setView('chat');
    setSidebarOpen(false);
  }

  function selectConversation(id: string | null) {
    if (id === null) {
      newChat();
      return;
    }
    if (loading || id === activeId) return;
    unsubscribeRef.current?.();
    unsubscribeRef.current = null;
    setActiveId(id);
    setMessages([]);
    setRun(null);
    runRef.current = null;
    setError('');
    setView('chat');
    setSidebarOpen(false);
    void loadMessages(id);
  }

  function changeView(next: View) {
    setView(next);
    setSidebarOpen(false);
  }

  async function rename(id: string, title: string) {
    await api.renameConversation(id, title);
    await loadConversations();
  }

  async function remove(id: string) {
    await api.deleteConversation(id);
    await loadConversations();
    if (activeId === id) {
      setActiveId(null);
      setMessages([]);
    }
  }

  async function submitLogin() {
    setLoginError('');
    try {
      await api.login(tokenInput.trim());
      setTokenInput('');
      setNeedLogin(false);
      void loadConversations();
      void loadApprovalCount();
    } catch (caught) {
      setLoginError(caught instanceof Error ? caught.message : String(caught));
    }
  }

  if (!authChecked) {
    return <div style={{ padding: 32, textAlign: 'center' }}>正在检查登录状态…</div>;
  }

  if (needLogin) {
    return (
      <div style={{ minHeight: '100vh', display: 'grid', placeItems: 'center', padding: 24 }}>
        <div style={{ width: 360, display: 'grid', gap: 12 }}>
          <h1 style={{ fontSize: 22, margin: 0 }}>Sloth Smart Talk</h1>
          <p style={{ color: '#888', margin: 0 }}>当前服务启用了访问令牌，请输入 API Token 后继续。</p>
          <input
            type="password"
            value={tokenInput}
            placeholder="API Token"
            onChange={(event) => setTokenInput(event.target.value)}
            onKeyDown={(event) => { if (event.key === 'Enter') void submitLogin(); }}
            style={{ padding: '10px 12px', border: '1px solid #ccc', borderRadius: 6 }}
          />
          <button className="btn" onClick={() => void submitLogin()}>登录</button>
          {loginError && <p style={{ color: '#d33', margin: 0 }}>{loginError}</p>}
        </div>
      </div>
    );
  }

  return (
    <div className="shell">
      <Sidebar
        conversations={conversations}
        activeId={activeId}
        view={view}
        pendingCount={pendingCount}
        open={sidebarOpen}
        busy={loading}
        onToggle={() => setSidebarOpen((prev) => !prev)}
        onNewChat={newChat}
        onSelect={selectConversation}
        onView={changeView}
        onRename={rename}
        onDelete={remove}
      />
      {sidebarOpen && <div className="sidebar-backdrop" onClick={() => setSidebarOpen(false)} />}

      <main className="main">
        <header className="topbar">
          <button className="icon-btn menu-btn" onClick={() => setSidebarOpen(true)} aria-label="打开侧栏">
            ☰
          </button>
          <div className="topbar-title">
            <strong>{view === 'chat' ? (activeId ? conversations.find((item) => item.id === activeId)?.title || '会话' : '新会话') : view === 'mcp' ? 'MCP 管理' : view === 'auth' ? '认证方式管理' : '审批中心'}</strong>
            <span className="muted block">同源安全访问 · MCP Agent 工作台</span>
          </div>
          {pendingCount > 0 && (
            <button className="btn btn-small btn-warn" onClick={() => changeView('approvals')}>
              {pendingCount} 项待审批
            </button>
          )}
        </header>

        <div className="main-content">
          {view === 'chat' && (
            <ChatPanel
              messages={messages}
              run={run}
              loading={loading}
              error={error}
              onSend={(text) => void send(text)}
              onCancel={() => void cancel()}
              onRetry={retry}
              onOpenSnapshot={setSnapshotId}
              onOpenApprovals={() => changeView('approvals')}
            />
          )}
          {view === 'mcp' && (
            <McpManager
              onOpenSnapshot={setSnapshotId}
              onOpenAuthMethods={() => changeView('auth')}
            />
          )}
          {view === 'auth' && <AuthMethods />}
          {view === 'approvals' && <Approvals onChanged={() => void loadApprovalCount()} />}
        </div>
      </main>

      {snapshotId && <SnapshotView snapshotId={snapshotId} onClose={() => setSnapshotId(null)} />}
    </div>
  );
}
