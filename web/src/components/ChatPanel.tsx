// 对话面板：把历史消息与实时运行状态合并渲染，并提供发送/取消入口。
import { useEffect, useMemo, useRef, useState } from 'react';
import { asText, type ChatMessage, type Json } from '../api';
import type { LiveRun } from '../runState';
import ToolCall, { serverFromToolName, type ToolCallView } from './ToolCall';

// 消息视图项：文本消息与工具调用卡片共用列表，便于按时间混排。
type ChatItem =
  | { kind: 'text'; id: string; role: 'user' | 'assistant'; content: string }
  | { kind: 'tool'; id: string; call: ToolCallView };

// 欢迎页示例问题，点击后仅填充输入框，不自动发送。
const EXAMPLES = ['查询本月销售总额', '统计各渠道订单数量', '最近 7 天新增用户趋势'];

// 只接受普通对象作为结构化内容，数组或标量一律视为空对象。
function readRecord(value: unknown): Json {
  return value && typeof value === 'object' && !Array.isArray(value) ? (value as Json) : {};
}

// 历史消息折叠：TOOL_CALL 创建卡片，TOOL_RESULT 按 tool_call_id 合并结果。
function buildItems(messages: ChatMessage[]): ChatItem[] {
  const items: ChatItem[] = [];
  const toolItems = new Map<string, ChatItem & { kind: 'tool' }>();

  for (const message of messages) {
    // 工具调用消息：先建立 running 卡片，后续结果按同一 ID 回填。
    if (message.message_type === 'TOOL_CALL') {
      const content = readRecord(message.content);
      const id = message.tool_call_id || message.id;
      const item: ChatItem & { kind: 'tool' } = {
        kind: 'tool',
        id,
        call: {
          id,
          name: message.tool_name || '未知工具',
          server: typeof message.metadata?.server_alias === 'string'
            ? message.metadata.server_alias
            : serverFromToolName(message.tool_name || ''),
          status: 'running',
          arguments: content.arguments ?? content,
        },
      };
      toolItems.set(id, item);
      items.push(item);
      continue;
    }
    // 工具结果消息：根据状态与错误字段决定成功/失败，并补耗时与快照。
    if (message.message_type === 'TOOL_RESULT') {
      const id = message.tool_call_id || message.id;
      const content = readRecord(message.content);
      const summary = readRecord(content.summary);
      const metadata = message.metadata || {};
      const existing = toolItems.get(id);
      const patch = {
        status: (message.status === 'ERROR' || content.error ? 'failed' : 'completed') as ToolCallView['status'],
        result: content,
        error: content.error ? content.error : undefined,
        latencyMs: typeof metadata.latency_ms === 'number' ? metadata.latency_ms : undefined,
        snapshotId: message.snapshot_id || (typeof summary.snapshot_id === 'string' ? summary.snapshot_id : undefined),
      };
      if (existing) {
        existing.call = { ...existing.call, ...patch };
      } else {
        const item: ChatItem & { kind: 'tool' } = {
          kind: 'tool',
          id,
          call: {
            id,
            name: message.tool_name || '未知工具',
            server: typeof metadata.server_alias === 'string'
              ? metadata.server_alias
              : serverFromToolName(message.tool_name || ''),
            ...patch,
          },
        };
        toolItems.set(id, item);
        items.push(item);
      }
      continue;
    }
    // 普通消息只保留 USER/ASSISTANT，其余系统消息不展示。
    const role = String(message.role || '').toUpperCase();
    if (role !== 'USER' && role !== 'ASSISTANT') continue;
    items.push({
      kind: 'text',
      id: message.id,
      role: role === 'USER' ? 'user' : 'assistant',
      content: asText(message.content),
    });
  }
  return items;
}

// 文本按空行分段渲染，保留自然语言换行习惯。
function TextContent({ text }: { text: string }) {
  return (
    <div className="text-content">
      {text.split(/\n{2,}/).map((paragraph, index) => (
        <p key={index}>{paragraph}</p>
      ))}
    </div>
  );
}

interface Props {
  messages: ChatMessage[];
  run: LiveRun | null;
  loading: boolean;
  error: string;
  onSend: (text: string) => void;
  onCancel: () => void;
  onRetry: () => void;
  onOpenSnapshot: (id: string) => void;
  onOpenApprovals: () => void;
}

export default function ChatPanel({
  messages,
  run,
  loading,
  error,
  onSend,
  onCancel,
  onRetry,
  onOpenSnapshot,
  onOpenApprovals,
}: Props) {
  // input 为输入框草稿；两个 ref 分别用于自动滚动和自动聚焦。
  const [input, setInput] = useState('');
  const bottomRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  // 历史消息变化时才重算视图项。
  const items = useMemo(() => buildItems(messages), [messages]);

  // 新消息或运行状态变化后滚动到底部。
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
  }, [items, run]);

  // 首次挂载聚焦输入框。
  useEffect(() => {
    inputRef.current?.focus();
  }, []);

  // 发送前去掉首尾空白；加载中或空输入直接忽略。
  function submit() {
    const text = input.trim();
    if (!text || loading) return;
    setInput('');
    onSend(text);
  }

  // 运行卡片按状态机分支渲染：进行中显示取消按钮，终态按 error 区分成功/失败；
  // 审批、步骤、工具调用、答案与错误分别按是否为空条件展示；输入框 Enter 提交、Shift+Enter 换行。
  return (
    <div className="chat-panel">
      <div className="chat-scroll">
        {items.length === 0 && !run && (
          <div className="welcome">
            <div className="welcome-icon">✦</div>
            <h2>今天想查询什么数据？</h2>
            <p className="muted">用自然语言提问，Agent 会自动规划并调用已授权的 MCP 工具。</p>
            <div className="example-row">
              {EXAMPLES.map((example) => (
                <button key={example} className="example" onClick={() => setInput(example)}>
                  {example}
                </button>
              ))}
            </div>
          </div>
        )}

        {items.map((item) =>
          item.kind === 'text' ? (
            <div key={item.id} className={`message ${item.role}`}>
              <div className="avatar">{item.role === 'user' ? '你' : 'AI'}</div>
              <div className="bubble">
                <TextContent text={item.content} />
              </div>
            </div>
          ) : (
            <div className="message assistant" key={item.id}>
              <div className="avatar tool-avatar">⚙</div>
              <div className="bubble tool-bubble">
                <ToolCall
                  call={item.call}
                  onRetry={item.call.status === 'failed' ? onRetry : undefined}
                  onOpenSnapshot={onOpenSnapshot}
                  onOpenApprovals={onOpenApprovals}
                />
              </div>
            </div>
          ),
        )}

        {run && (
          <div className="run-card">
            <div className={`run-status ${run.terminal ? (run.error ? 'failed' : 'done') : 'active'}`}>
              <span className="pulse" />
              <div>
                <strong>{run.statusText}</strong>
                <span className="muted block">运行 ID：{run.runId}</span>
              </div>
              {loading && (
                <button className="btn btn-small btn-danger" onClick={onCancel}>
                  取消运行
                </button>
              )}
            </div>

            {run.steps.length > 0 && (
              <div className="run-steps">
                {run.steps.map((step, index) => (
                  <span className="chip" key={index}>{step}</span>
                ))}
              </div>
            )}

            {run.approvals.length > 0 && (
              <div className="approval-banner">
                <span>有 {run.approvals.length} 个工具调用需要审批：</span>
                {run.approvals.map((approval) => (
                  <code key={approval.approvalId}>{approval.toolName}</code>
                ))}
                <button className="btn btn-small btn-warn" onClick={onOpenApprovals}>
                  去审批
                </button>
              </div>
            )}

            {run.toolCalls.map((call) => (
              <ToolCall
                key={call.id}
                call={call}
                onRetry={call.status === 'failed' ? onRetry : undefined}
                onOpenSnapshot={onOpenSnapshot}
                onOpenApprovals={onOpenApprovals}
              />
            ))}

            {run.answer && (
              <div className="message assistant">
                <div className="avatar">AI</div>
                <div className="bubble">
                  <TextContent text={run.answer} />
                  {!run.terminal && <span className="cursor">▍</span>}
                </div>
              </div>
            )}
            {run.error && <div className="inline-error">{run.error}</div>}
          </div>
        )}

        {error && !run && <div className="inline-error">{error}</div>}
        <div ref={bottomRef} />
      </div>

      <footer className="composer">
        <div className="composer-box">
          <textarea
            ref={inputRef}
            rows={2}
            value={input}
            disabled={loading}
            placeholder="输入你的问题，例如：查询本月销售总额"
            onChange={(event) => setInput(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && !event.shiftKey) {
                event.preventDefault();
                submit();
              }
            }}
          />
          {loading ? (
            <button className="btn btn-danger" onClick={onCancel}>
              取消
            </button>
          ) : (
            <button className="btn btn-primary" disabled={!input.trim()} onClick={submit}>
              发送
            </button>
          )}
        </div>
        <p className="composer-hint">Enter 发送 · Shift + Enter 换行 · 回答基于 MCP 工具返回的真实数据</p>
      </footer>
    </div>
  );
}
