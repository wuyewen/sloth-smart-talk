// 审批中心：轮询待处理审批，支持批准/拒绝并同步刷新运行态。
import { useCallback, useEffect, useState } from 'react';
import { api, asText, type Approval } from '../api';

interface Props {
  onChanged: () => void;
}

export default function Approvals({ onChanged }: Props) {
  // items/error 保存列表与错误；loading 控制首屏；busyId 标记正在处理的审批。
  const [items, setItems] = useState<Approval[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [busyId, setBusyId] = useState('');

  // 拉取审批列表；轮询与手动刷新共用，失败时只更新错误不中断列表。
  const load = useCallback(async () => {
    try {
      setError('');
      setItems(await api.listApprovals());
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setLoading(false);
    }
  }, []);

  // 首屏立即加载并每 8 秒轮询，卸载时清理定时器。
  useEffect(() => {
    void load();
    const timer = window.setInterval(() => void load(), 8000);
    return () => window.clearInterval(timer);
  }, [load]);

  // 审批决策：二次确认后提交，成功后刷新列表并通知上层更新待办数。
  async function decide(id: string, decision: 'approve' | 'reject') {
    if (!window.confirm(decision === 'approve' ? '确认批准这次工具调用？' : '确认拒绝这次工具调用？')) return;
    setBusyId(id);
    setError('');
    try {
      await api.decideApproval(id, decision);
      await load();
      onChanged();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setBusyId('');
    }
  }

  // 按状态拆分待处理与历史，避免历史项干扰待办区。
  const pending = items.filter((item) => item.status === 'PENDING');
  const history = items.filter((item) => item.status !== 'PENDING');

  function renderItem(item: Approval) {
    // 过期但未处理的审批仍展示，但禁用批准/拒绝按钮。
    const expired = new Date(item.expires_at).getTime() < Date.now();
    return (
      <article className="approval-card" key={item.approval_id}>
        <header>
          <div>
            <strong>{item.tool_name}</strong>
            <div className="muted block">审批 ID：{item.approval_id}</div>
          </div>
          <span className={`chip ${item.status === 'PENDING' ? 'chip-waiting' : 'chip-completed'}`}>
            {item.status}
          </span>
        </header>
        <div className="approval-meta">
          <span>运行：{item.run_id || '—'}</span>
          <span>过期：{new Date(item.expires_at).toLocaleString()}</span>
          {expired && item.status === 'PENDING' && <span className="muted">已过期</span>}
        </div>
        <h4>调用参数（已脱敏）</h4>
        <pre className="code-block">{asText(item.arguments)}</pre>
        {item.status === 'PENDING' && (
          <div className="tool-actions">
            <button
              className="btn btn-primary btn-small"
              disabled={busyId === item.approval_id || expired}
              onClick={() => void decide(item.approval_id, 'approve')}
            >
              批准
            </button>
            <button
              className="btn btn-danger btn-small"
              disabled={busyId === item.approval_id || expired}
              onClick={() => void decide(item.approval_id, 'reject')}
            >
              拒绝
            </button>
          </div>
        )}
      </article>
    );
  }

  return (
    <div className="page">
      <header className="page-header">
        <div>
          <h1>审批中心</h1>
          <p className="muted">写入或高风险工具调用需要人工确认后才能继续。</p>
        </div>
        <button className="btn" onClick={() => void load()} disabled={loading}>
          刷新
        </button>
      </header>
      {error && <div className="inline-error">{error}</div>}
      {loading && <div className="loading">加载中…</div>}
      {!loading && pending.length === 0 && <p className="empty-note">当前没有待处理审批。</p>}
      <div className="approval-grid">{pending.map(renderItem)}</div>
      {history.length > 0 && (
        <>
          <h2 className="subheading">历史审批</h2>
          <div className="approval-grid">{history.map(renderItem)}</div>
        </>
      )}
    </div>
  );
}
