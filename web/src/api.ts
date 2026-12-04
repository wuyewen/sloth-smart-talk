export interface NodeEvent {
  type: 'node';
  role: string;
  content: string;
}

export interface EchartsEvent {
  type: 'echarts';
  role: 'echarts';
  content: Record<string, unknown>;
}

export interface AnalyzeEvent {
  type: 'analyze';
  role: 'analyze';
  content: string;
}

export interface DoneEvent {
  type: 'done';
}

export interface ErrorEvent {
  type: 'error';
  message: string;
}

export type StreamEvent =
  | NodeEvent
  | EchartsEvent
  | AnalyzeEvent
  | DoneEvent
  | ErrorEvent;

/** 调用后端 SSE 接口，逐条把事件交给 onEvent。 */
export async function queryStream(
  question: string,
  history: string[],
  onEvent: (event: StreamEvent) => void,
): Promise<void> {
  const response = await fetch('/api/query/stream', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ question, history }),
  });

  if (!response.ok) {
    throw new Error(`请求失败（${response.status}）`);
  }
  if (!response.body) {
    throw new Error('当前浏览器不支持流式响应');
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;

    buffer += decoder.decode(value, { stream: true });
    const chunks = buffer.split('\n\n');
    buffer = chunks.pop() ?? '';

    for (const chunk of chunks) {
      const dataLine = chunk.split('\n').find((line) => line.startsWith('data:'));
      if (!dataLine) continue;
      const raw = dataLine.slice(5).trim();
      if (!raw) continue;
      try {
        onEvent(JSON.parse(raw) as StreamEvent);
      } catch {
        // 忽略无法解析的片段，避免一条坏数据中断整个流
      }
    }
  }
}
