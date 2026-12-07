// 数据快照弹窗：分页读取工具结果快照，并支持 CSV 导出。
import { useEffect, useState } from 'react';
import { api, asText, type SnapshotMeta, type SnapshotRows } from '../api';

interface Props {
  snapshotId: string;
  onClose: () => void;
}

const PAGE_SIZE = 20;

export default function SnapshotView({ snapshotId, onClose }: Props) {
  // meta/rows 保存快照元信息与当前页；offset/error/loading 控制分页与提示。
  const [meta, setMeta] = useState<SnapshotMeta | null>(null);
  const [rows, setRows] = useState<SnapshotRows | null>(null);
  const [offset, setOffset] = useState(0);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);

  // 切换快照时重新拉取元信息与首页；cancelled 防止旧请求回写新弹窗。
  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError('');
    Promise.all([api.getSnapshot(snapshotId), api.getSnapshotRows(snapshotId, 0, PAGE_SIZE)])
      .then(([nextMeta, nextRows]) => {
        if (cancelled) return;
        setMeta(nextMeta);
        setRows(nextRows);
      })
      .catch((caught: unknown) => {
        if (!cancelled) setError(caught instanceof Error ? caught.message : String(caught));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [snapshotId]);

  // 翻页加载：offset 被夹到非负，成功后同步当前页码。
  async function loadPage(nextOffset: number) {
    setLoading(true);
    setError('');
    try {
      const next = await api.getSnapshotRows(snapshotId, Math.max(0, nextOffset), PAGE_SIZE);
      setRows(next);
      setOffset(next.offset);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setLoading(false);
    }
  }

  // 列名由当前页数据推断；总数优先用分页结果，其次用元信息。
  const columns = rows?.rows.length
    ? Array.from(new Set(rows.rows.flatMap((row) => Object.keys(row))))
    : [];
  const total = rows?.total ?? meta?.row_count ?? 0;

  // 点击遮罩关闭，点击弹窗内容通过 stopPropagation 阻止冒泡。
  return (
    <div className="modal-backdrop" role="presentation" onClick={onClose}>
      <section className="modal snapshot-modal" role="dialog" aria-modal="true" onClick={(event) => event.stopPropagation()}>
        <header className="modal-header">
          <div>
            <h2>数据快照</h2>
            <p className="muted">{snapshotId}</p>
          </div>
          <button className="btn btn-ghost" onClick={onClose} aria-label="关闭">
            ✕
          </button>
        </header>
        {error && <div className="inline-error">{error}</div>}
        {loading && <div className="loading">加载中…</div>}
        {meta && (
          <div className="snapshot-meta">
            <span>来源：{meta.server_alias || 'internal'} / {meta.tool_name || '未知工具'}</span>
            <span>记录数：{total}</span>
            <span>过期时间：{new Date(meta.expires_at).toLocaleString()}</span>
            <a className="btn btn-small" href={api.snapshotExportUrl(snapshotId)} download>
              导出 CSV
            </a>
          </div>
        )}
        {rows && columns.length > 0 && (
          <>
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    {columns.map((column) => (
                      <th key={column}>{column}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {rows.rows.map((row, index) => (
                    <tr key={`${rows.offset + index}`}>
                      {columns.map((column) => (
                        <td key={column}>{asText(row[column])}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <footer className="pagination">
              <button
                className="btn btn-small"
                disabled={offset <= 0 || loading}
                onClick={() => void loadPage(offset - PAGE_SIZE)}
              >
                上一页
              </button>
              <span className="muted">
                {Math.min(offset + 1, total)} - {Math.min(offset + PAGE_SIZE, total)} / {total}
              </span>
              <button
                className="btn btn-small"
                disabled={offset + PAGE_SIZE >= total || loading}
                onClick={() => void loadPage(offset + PAGE_SIZE)}
              >
                下一页
              </button>
            </footer>
          </>
        )}
        {!loading && rows && columns.length === 0 && <p className="muted">当前快照没有可展示的数据行。</p>}
      </section>
    </div>
  );
}
