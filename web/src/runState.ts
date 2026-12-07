// 将运行事件流折叠为可渲染的实时运行状态；每条事件只更新一次不可变快照。
import { asText, type RunEvent } from './api';
import type { ToolCallView } from './components/ToolCall';

// 实时审批项：记录需要人工确认的工具调用及其脱敏参数。
export interface LiveApproval {
  approvalId: string;
  toolName: string;
  arguments: unknown;
}

// 实时运行视图：聚合状态文案、步骤、工具调用、答案与审批。
export interface LiveRun {
  runId: string;
  conversationId: string;
  statusText: string;
  steps: string[];
  toolCalls: ToolCallView[];
  answer: string;
  error: string;
  approvals: LiveApproval[];
  terminal: boolean;
}

// 新运行的初始状态：尚未终止，所有列表为空。
export function createRun(runId: string, conversationId: string): LiveRun {
  return {
    runId,
    conversationId,
    statusText: '正在启动运行…',
    steps: [],
    toolCalls: [],
    answer: '',
    error: '',
    approvals: [],
    terminal: false,
  };
}

// 将事件字段统一转成文本，避免对象直接展示为 [object Object]。
function text(value: unknown): string {
  if (typeof value === 'string') return value;
  if (value === null || value === undefined) return '';
  return asText(value);
}

// 从“别名__工具名”中提取数据源别名，未命名空间化时归为 internal。
function toolServer(name: string): string {
  const index = name.indexOf('__');
  return index > 0 ? name.slice(0, index) : 'internal';
}

// 事件状态机：按事件类型增量更新运行快照，终态事件置 terminal。
export function applyRunEvent(run: LiveRun, event: RunEvent): LiveRun {
  // 先复制顶层与可变列表，避免就地修改 React 状态引用。
  const next: LiveRun = { ...run, steps: [...run.steps], toolCalls: [...run.toolCalls], approvals: [...run.approvals] };
  const name = text(event.tool_name);
  const callId = text(event.tool_call_id);

  switch (event.type) {
    // 运行启动：只更新状态文案。
    case 'run_started':
      next.statusText = '运行已启动';
      break;
    // 通用状态：后端状态缺失时回落为“执行中”。
    case 'status':
      next.statusText = text(event.status) || '执行中';
      break;
    // 计划摘要：把工具名列表折叠成一条步骤说明。
    case 'plan_summary': {
      const names = Array.isArray(event.tool_names) ? event.tool_names.map(text) : [];
      if (names.length) next.steps.push(`计划调用工具：${names.join('、')}`);
      break;
    }
    // 工具开始：追加 running 调用，并从工具名推导数据源。
    case 'tool_call_started':
      next.toolCalls.push({
        id: callId,
        name,
        server: toolServer(name),
        status: 'running',
        arguments: event.arguments,
      });
      next.statusText = `正在调用 ${name}`;
      break;
    // 工具完成：按调用 ID 原位补耗时与快照，缺失时兜底新增。
    case 'tool_call_completed': {
      const index = next.toolCalls.findIndex((call) => call.id === callId);
      const patch = {
        status: 'completed' as const,
        latencyMs: typeof event.latency_ms === 'number' ? event.latency_ms : undefined,
        snapshotId: text(event.snapshot_id) || undefined,
      };
      if (index >= 0) next.toolCalls[index] = { ...next.toolCalls[index], ...patch };
      else next.toolCalls.push({ id: callId, name, server: toolServer(name), ...patch });
      break;
    }
    // 工具失败：记录错误与可重试标记，同样支持乱序事件兜底。
    case 'tool_call_failed': {
      const index = next.toolCalls.findIndex((call) => call.id === callId);
      const error = event.error as { retryable?: boolean } | undefined;
      const patch = {
        status: 'failed' as const,
        latencyMs: typeof event.latency_ms === 'number' ? event.latency_ms : undefined,
        error: event.error,
        retryable: Boolean(error?.retryable),
      };
      if (index >= 0) next.toolCalls[index] = { ...next.toolCalls[index], ...patch };
      else next.toolCalls.push({ id: callId, name, server: toolServer(name), ...patch });
      break;
    }
    // 需要审批：写入审批项并把对应工具置为 waiting。
    case 'approval_required': {
      const approvalId = text(event.approval_id);
      next.approvals.push({ approvalId, toolName: name, arguments: event.arguments });
      const index = next.toolCalls.findIndex((call) => call.id === callId);
      if (index >= 0) next.toolCalls[index] = { ...next.toolCalls[index], status: 'waiting', approvalId };
      else {
        next.toolCalls.push({
          id: callId || approvalId,
          name,
          server: toolServer(name),
          status: 'waiting',
          arguments: event.arguments,
          approvalId,
        });
      }
      next.statusText = '等待人工审批';
      break;
    }
    // 上下文压缩：把摘要或原因记录为步骤，说明历史已被归档。
    case 'context_compressed':
      next.steps.push(`上下文已压缩：${text(event.summary || event.reason || '历史信息已归档')}`);
      break;
    // 答案增量：逐段拼接，保持流式输出效果。
    case 'answer_delta':
      next.answer += text(event.delta);
      break;
    // 运行成功：用最终答案覆盖增量结果并进入终态。
    case 'run_completed':
      next.answer = text(event.answer) || next.answer;
      next.statusText = '运行完成';
      next.terminal = true;
      break;
    // 运行失败：记录错误文案并进入终态。
    case 'run_failed':
      next.error = text(event.error || event.message) || '运行失败';
      next.statusText = '运行失败';
      next.terminal = true;
      break;
    // 运行取消：记录取消原因并进入终态，不写答案。
    case 'run_cancelled':
      next.statusText = '运行已取消';
      next.error = text(event.reason);
      next.terminal = true;
      break;
    // 未知事件忽略，保持前向兼容。
    default:
      break;
  }
  return next;
}
