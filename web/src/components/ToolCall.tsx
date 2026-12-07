// 单次工具调用卡片：展示参数、结果、错误、快照入口与重试入口。
import { useEffect, useState } from 'react';
import EChart from '../EChart';
import { asText, findEChartOption, type Json } from '../api';

export interface ToolCallView {
  id: string;
  name: string;
  server?: string;
  status: 'running' | 'completed' | 'failed' | 'waiting' | 'unknown';
  arguments?: unknown;
  latencyMs?: number;
  error?: unknown;
  result?: unknown;
  snapshotId?: string;
  approvalId?: string;
  attempt?: number;
  retryable?: boolean;
}

// 状态到中文标签的映射，仅用于展示。
const STATUS_LABEL: Record<ToolCallView['status'], string> = {
  running: '执行中',
  completed: '成功',
  failed: '失败',
  waiting: '待审批',
  unknown: '未知',
};

// 从命名空间工具名解析数据源别名。
export function serverFromToolName(name: string): string {
  const index = name.indexOf('__');
  return index > 0 ? name.slice(0, index) : 'internal';
}

// 去掉命名空间前缀，摘要区只展示原始工具名。
export function shortToolName(name: string): string {
  const index = name.indexOf('__');
  return index > 0 ? name.slice(index + 2) : name;
}

interface Props {
  call: ToolCallView;
  onRetry?: () => void;
  onOpenSnapshot?: (id: string) => void;
  onOpenApprovals?: () => void;
}

// 大结果只预览前 6000 字符，避免撑爆聊天视图。
function preview(value: unknown): string {
  const text = asText(value);
  return text.length > 6000 ? `${text.slice(0, 6000)}\n…（已折叠，仅展示前 6000 字符）` : text;
}

export default function ToolCall({ call, onRetry, onOpenSnapshot, onOpenApprovals }: Props) {
  // 结果中若含 ECharts 配置，则额外渲染可视化区。
  const chart = findEChartOption(call.result);
  const errorText = asText(call.error);
  const status = call.status;
  // expanded 默认在 running/failed 时展开，便于查看过程或错误。
  const [expanded, setExpanded] = useState(status === 'running' || status === 'failed');

  // 状态变为 running/failed 时强制展开；用户手动折叠不会被其他状态覆盖。
  useEffect(() => {
    if (status === 'running' || status === 'failed') setExpanded(true);
  }, [status]);

  // 操作按钮按能力渲染：快照、审批、重试分别由父组件提供回调。
  return (
    <details
      className="tool-card"
      open={expanded}
      onToggle={(event) => setExpanded(event.currentTarget.open)}
    >
      <summary>
        <span className={`status-dot ${status}`} />
        <strong>{shortToolName(call.name)}</strong>
        <span className="muted">{call.server || serverFromToolName(call.name)}</span>
        <span className={`chip chip-${status}`}>{STATUS_LABEL[status]}</span>
        {call.latencyMs !== undefined && <span className="muted">{call.latencyMs} ms</span>}
        {call.attempt && call.attempt > 1 && <span className="muted">第 {call.attempt} 次尝试</span>}
      </summary>
      <div className="tool-body">
        <div className="tool-meta">
          <span>工具：{call.name}</span>
          <span>服务：{call.server || serverFromToolName(call.name)}</span>
          {call.latencyMs !== undefined && <span>耗时：{call.latencyMs} ms</span>}
          {call.snapshotId && <span>快照：{call.snapshotId}</span>}
        </div>
        <div className="tool-section">
          <h4>调用参数（已脱敏）</h4>
          <pre>{preview(call.arguments)}</pre>
        </div>
        {call.result !== undefined && (
          <div className="tool-section">
            <h4>返回结果</h4>
            <pre>{preview(call.result)}</pre>
          </div>
        )}
        {chart && (
          <div className="tool-section">
            <h4>可视化结果</h4>
            <EChart option={chart as Json} />
          </div>
        )}
        {errorText && (
          <div className="inline-error">
            <strong>错误信息</strong>
            <pre>{preview(call.error)}</pre>
            {call.retryable && <span className="muted">该错误被标记为可重试。</span>}
          </div>
        )}
        <div className="tool-actions">
          {call.snapshotId && onOpenSnapshot && (
            <button className="btn btn-small" onClick={() => onOpenSnapshot(call.snapshotId!)}>
              查看完整数据
            </button>
          )}
          {call.approvalId && onOpenApprovals && (
            <button className="btn btn-small btn-warn" onClick={onOpenApprovals}>
              前往审批
            </button>
          )}
          {onRetry && (
            <button className="btn btn-small" onClick={onRetry} disabled={status === 'running'}>
              重试调用
            </button>
          )}
        </div>
      </div>
    </details>
  );
}
