// 侧栏：切换功能视图、管理会话列表，并展示待审批数量。
import { useState } from 'react';
import type { Conversation } from '../api';

// 主界面四个视图，侧栏导航与父组件共享该联合类型。
export type View = 'chat' | 'mcp' | 'auth' | 'approvals';

interface Props {
  conversations: Conversation[];
  activeId: string | null;
  view: View;
  pendingCount: number;
  open: boolean;
  busy: boolean;
  onToggle: () => void;
  onNewChat: () => void;
  onSelect: (id: string | null) => void;
  onView: (view: View) => void;
  onRename: (id: string, title: string) => Promise<void>;
  onDelete: (id: string) => Promise<void>;
}

const DAY = 24 * 60 * 60 * 1000;

// 按最后活动时间将会话归到今天/昨天/近 7 天/更早。
function groupOf(value: string): string {
  const time = new Date(value).getTime();
  const now = new Date();
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  if (Number.isNaN(time)) return '更早';
  if (time >= today) return '今天';
  if (time >= today - DAY) return '昨天';
  if (time >= today - 7 * DAY) return '近 7 天';
  return '更早';
}

export default function Sidebar({
  conversations,
  activeId,
  view,
  pendingCount,
  open,
  busy,
  onToggle,
  onNewChat,
  onSelect,
  onView,
  onRename,
  onDelete,
}: Props) {
  // editingId/draft 控制重命名输入框；actionError 汇总重命名或删除失败。
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draft, setDraft] = useState('');
  const [actionError, setActionError] = useState('');

  // 按固定顺序渲染分组，只保留有数据的分组。
  const groups = conversations.reduce<Record<string, Conversation[]>>((acc, item) => {
    const key = groupOf(item.last_active_at);
    (acc[key] ||= []).push(item);
    return acc;
  }, {});
  const groupOrder = ['今天', '昨天', '近 7 天', '更早'].filter((key) => groups[key]?.length);

  // 保存重命名：空标题或与原标题相同视为取消；失败时展示错误。
  async function saveName(id: string) {
    setEditingId(null);
    const title = draft.trim();
    if (!title || title === conversations.find((item) => item.id === id)?.title) return;
    try {
      setActionError('');
      await onRename(id, title);
    } catch (caught) {
      setActionError(caught instanceof Error ? caught.message : String(caught));
    }
  }

  // 删除前二次确认；busy 由父组件控制，避免并发操作。
  async function remove(id: string) {
    if (!window.confirm('确定删除这个会话及其历史记录吗？')) return;
    try {
      setActionError('');
      await onDelete(id);
    } catch (caught) {
      setActionError(caught instanceof Error ? caught.message : String(caught));
    }
  }

  // 会话项支持选中、重命名与删除；重命名输入框用 Enter 提交、Esc 取消。
  return (
    <aside className={`sidebar ${open ? 'sidebar-open' : ''}`}>
      <div className="brand">
        <div className="brand-mark">S</div>
        <div>
          <strong>Sloth Smart Talk</strong>
          <span className="muted block">MCP Agent 工作台</span>
        </div>
        <button className="icon-btn sidebar-close" onClick={onToggle} aria-label="收起侧栏">
          ✕
        </button>
      </div>

      <button className="btn btn-primary new-chat" onClick={onNewChat} disabled={busy}>
        ＋ 新建会话
      </button>

      <nav className="side-nav">
        <button
          className={`side-nav-item ${view === 'chat' ? 'active' : ''}`}
          onClick={() => onView('chat')}
        >
          <span>💬</span> 对话
        </button>
        <button
          className={`side-nav-item ${view === 'mcp' ? 'active' : ''}`}
          onClick={() => onView('mcp')}
        >
          <span>🔌</span> MCP 管理
        </button>
        <button
          className={`side-nav-item ${view === 'auth' ? 'active' : ''}`}
          onClick={() => onView('auth')}
        >
          <span>🔐</span> 认证方式
        </button>
        <button
          className={`side-nav-item ${view === 'approvals' ? 'active' : ''}`}
          onClick={() => onView('approvals')}
        >
          <span>🛡️</span> 审批中心
          {pendingCount > 0 && <span className="badge">{pendingCount}</span>}
        </button>
      </nav>

      <div className="side-section-title">历史会话</div>
      <div className="conversation-list">
        {groupOrder.map((group) => (
          <div key={group} className="conversation-group">
            <div className="group-label">{group}</div>
            {groups[group].map((item) => (
              <div
                key={item.id}
                className={`conversation-item ${view === 'chat' && activeId === item.id ? 'active' : ''}`}
              >
                {editingId === item.id ? (
                  <input
                    className="conversation-input"
                    autoFocus
                    value={draft}
                    onChange={(event) => setDraft(event.target.value)}
                    onBlur={() => void saveName(item.id)}
                    onKeyDown={(event) => {
                      if (event.key === 'Enter') void saveName(item.id);
                      if (event.key === 'Escape') setEditingId(null);
                    }}
                  />
                ) : (
                  <>
                    <button
                      className="conversation-open"
                      disabled={busy}
                      onClick={() => onSelect(item.id)}
                      title={item.title}
                    >
                      {item.title || '新会话'}
                    </button>
                    <button
                      className="icon-btn"
                      title="重命名"
                      disabled={busy}
                      onClick={() => {
                        setEditingId(item.id);
                        setDraft(item.title);
                      }}
                    >
                      ✎
                    </button>
                    <button
                      className="icon-btn"
                      title="删除"
                      disabled={busy}
                      onClick={() => void remove(item.id)}
                    >
                      🗑
                    </button>
                  </>
                )}
              </div>
            ))}
          </div>
        ))}
        {conversations.length === 0 && <p className="muted side-empty">还没有会话，开始提问吧。</p>}
        {actionError && <div className="inline-error side-error">{actionError}</div>}
      </div>
      <div className="side-footer">数据来自已授权的 MCP 数据源</div>
    </aside>
  );
}
