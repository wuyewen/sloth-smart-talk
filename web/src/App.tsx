import { useEffect, useRef, useState } from 'react';
import EChart from './EChart';
import { queryStream, type StreamEvent } from './api';

interface ChatMessage {
  role: 'user' | 'assistant';
  content: string;
  streaming?: boolean;
}

interface WorkflowNode {
  role: string;
  content: string;
}

const openingRemarks =
  '你好！我是你的 Saga 监控助手，可以帮你查询和分析 Saga 编排的执行情况。直接输入，或点击下方示例问题开始提问。';
const examples = ['最近有哪些Saga执行失败了？', '过去一周Saga执行趋势如何？'];

export default function App() {
  const [messages, setMessages] = useState<ChatMessage[]>([
    { role: 'assistant', content: openingRemarks },
  ]);
  const [nodes, setNodes] = useState<WorkflowNode[]>([]);
  const [chart, setChart] = useState<Record<string, unknown> | null>(null);
  const [input, setInput] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  const inputRef = useRef<HTMLTextAreaElement>(null);
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, nodes, chart, error]);

  async function send(text: string) {
    const question = text.trim();
    if (!question || loading) return;

    const history = messages
      .filter((message) => message.role === 'user')
      .map((message) => message.content);

    setMessages((prev) => [...prev, { role: 'user', content: question }]);
    setNodes([]);
    setChart(null);
    setError('');
    setInput('');
    setLoading(true);

    let answer = '';
    let streamError = '';

    try {
      await queryStream(question, history, (event: StreamEvent) => {
        if (event.type === 'node') {
          setNodes((prev) => [...prev, { role: event.role, content: event.content }]);
        } else if (event.type === 'echarts') {
          setChart(event.content);
        } else if (event.type === 'analyze') {
          answer += event.content;
          setMessages((prev) => {
            const next = [...prev];
            const last = next[next.length - 1];
            if (last?.role === 'assistant' && last.streaming) {
              next[next.length - 1] = { ...last, content: answer };
            } else {
              next.push({ role: 'assistant', content: answer, streaming: true });
            }
            return next;
          });
        } else if (event.type === 'error') {
          streamError = event.message;
          setError(event.message);
        }
      });

      setMessages((prev) => {
        const next = [...prev];
        const last = next[next.length - 1];
        if (last?.streaming) {
          next[next.length - 1] = { ...last, streaming: false };
        } else if (!answer && !streamError) {
          next.push({
            role: 'assistant',
            content: '工作流已完成，本次没有返回文字分析结论。',
          });
        }
        return next;
      });
    } catch (caught) {
      const message = caught instanceof Error ? caught.message : String(caught);
      setError(message);
    } finally {
      setLoading(false);
    }
  }

  function useExample(question: string) {
    setInput(question);
    inputRef.current?.focus();
  }

  return (
    <div className="app">
      <header className="hero">
        <span className="tag">🌐 SagaMonitor AI</span>
        <h1>🛰️ Saga分布式事务智能监控与分析系统</h1>
        <p>自然语言驱动数据洞察，可视化呈现执行状态</p>
      </header>

      <div className="examples">
        <span className="section-title">💡 试试这些问题</span>
        <div className="example-row">
          {examples.map((question) => (
            <button key={question} className="example" onClick={() => useExample(question)}>
              ✨ {question} <span>填入</span>
            </button>
          ))}
        </div>
      </div>

      <main className="chat">
        {messages.map((message, index) => (
          <div key={index} className={`message ${message.role}`}>
            <div className="avatar">{message.role === 'user' ? '🧑' : '🤖'}</div>
            <div className="bubble">
              {message.content}
              {message.streaming && <span className="cursor">▍</span>}
            </div>
          </div>
        ))}

        {nodes.length > 0 && (
          <details className="panel">
            <summary>🧠 中间结果（{nodes.length} 个节点）</summary>
            {nodes.map((node, index) => (
              <div className="node" key={index}>
                <div className="node-role">{node.role}</div>
                <pre>{node.content}</pre>
              </div>
            ))}
          </details>
        )}

        {chart && (
          <section className="panel">
            <h3>📊 可视化结果</h3>
            <EChart option={chart} />
          </section>
        )}

        {error && <div className="error">⚠️ {error}</div>}
        <div ref={bottomRef} />
      </main>

      <footer className="composer">
        <textarea
          ref={inputRef}
          rows={2}
          value={input}
          disabled={loading}
          placeholder="问我关于 Saga 执行的问题…"
          onChange={(event) => setInput(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && !event.shiftKey) {
              event.preventDefault();
              void send(input);
            }
          }}
        />
        <button
          className="send"
          disabled={loading || !input.trim()}
          onClick={() => void send(input)}
        >
          {loading ? '处理中…' : '发送'}
        </button>
      </footer>
    </div>
  );
}
