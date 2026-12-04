# 树懒项目-智能问数-语音数据多智能体沟通系统

![Python](https://img.shields.io/badge/Python-3.9+-blue.svg)
![React](https://img.shields.io/badge/React-18-blue.svg)
![FastAPI](https://img.shields.io/badge/FastAPI-0.100+-teal.svg)
![LangGraph](https://img.shields.io/badge/LangGraph-0.0.50+-orange.svg)
![License](https://img.shields.io/badge/License-MIT-green.svg)

> 🤖 基于多智能体（Multi-Agent）的 Saga 分布式事务智能监控与分析系统  
> 💬 自然语言驱动数据洞察，可视化呈现执行状态

## 🎯 项目简介

**Sloth Smart Talk** 是一个基于 LangGraph 多智能体工作流的智能数据问答系统，这里对 Saga 分布式事务的监控与分析。用户可以通过自然语言提问，系统自动完成 SQL 生成、数据查询、结果优化和可视化展示的全流程。

项目采用前后端分离结构：前端是 `web/` 下的 React 单页应用，后端是 `app/` 下的 Python 服务。后端通过 SSE 接口流式推送工作流事件，并在生产环境同时托管前端构建产物。

## ✨ 核心特性

- 🧠 **多智能体协作**：基于 LangGraph 构建的 SQL 生成、执行、优化、可视化四个智能体协同工作
- 🔄 **自动优化机制**：内置 SQL 优化器，自动检测并修正不合理的查询，支持最多 3 次重试
- 📊 **智能可视化**：根据数据类型自动选择最合适的图表，前端用 ECharts 渲染
- 🌐 **前后端分离**：React 前端 + FastAPI 后端，通过 SSE 实时推送节点结果
- 🔌 **模型兼容性强**：支持所有 OpenAI 兼容的 LLM（通义千问、Kimi、DeepSeek 等）
- 🐳 **容器化部署**：Docker 多阶段构建，一个镜像运行完整应用
- 📝 **上下文感知**：支持多轮对话，理解用户问题的上下文关联

## 🏗️ 核心架构

```text
浏览器 (React SPA)
    │  POST /api/query/stream  (SSE)
    ▼
FastAPI 后端  ──►  LangGraph 工作流  ──►  MySQL / LLM
    │
    └── 生产环境同时托管 web/dist 静态资源
```

### 工作流架构
```mermaid
graph TB
    A[用户输入] --> B[SQL生成Agent]
    B --> C[SQL执行Agent]
    C --> D[优化器Agent]
    D --> E{是否需要重试?}
    E -->|是, 计数<3| F[增加重试计数]
    F --> B
    E -->|否| G[ECharts可视化Agent]
    G --> H[返回结果]

    classDef input fill:#e1f5ff,stroke:#333,stroke-width:2px;
    classDef process fill:#fff4e1,stroke:#333,stroke-width:2px;
    classDef decision fill:#fce4ec,stroke:#333,stroke-width:2px;
    classDef output fill:#e8f5e9,stroke:#333,stroke-width:2px;

    class A input;
    class B,C,G process;
    class D,E decision;
    class H output;
```

### 技术栈

- **前端**：React 18、TypeScript、Vite、ECharts
- **后端**：FastAPI、Uvicorn、LangGraph、LangChain、APScheduler
- **数据库**：MySQL（PyMySQL / mysql-connector-python）
- **模型**：OpenAI 兼容接口（langchain-openai）

### API 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康检查 |
| POST | `/api/query` | 一次性返回全部结果 |
| POST | `/api/query/stream` | SSE 流式返回 `node` / `echarts` / `analyze` / `done` / `error` 事件 |

请求体：`{"question": "最近有哪些Saga执行失败了？", "history": []}`

接口仅供内部使用：已关闭 `/docs`、`/redoc` 和 `/openapi.json`，也没有开放跨域（CORS）。`/api/*` 只允许本机 IP 或页面自身的同源请求调用，外部直接请求会返回 403。需要放行其他调用方时，在配置文件中设置 `API_ALLOWED_IPS`。

## 🚀 快速开始

### 环境要求

- Python 3.9+（建议 3.10+）
- Node.js 18+
- MySQL 5.7+ 或 8.0+
- 可用的 LLM API（OpenAI 兼容）

### 使用前操作
先将 `app/config/smart_talk_config.py.example` 复制为 `app/config/smart_talk_config.py`，并修改文件里的参数。

### 安装依赖
```bash
# Python 后端
pip3 install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple

# Node 前端
cd web && npm install
```

### 运行

#### 开发模式（前端热更新，后端 7850 / 前端 5173）
```bash
# 终端 1：启动后端
python run.py

# 终端 2：启动前端
cd web && npm run dev
```
浏览器打开 `http://localhost:5173`，`/api` 请求会自动代理到后端。

#### 生产模式（单端口 7850，后端托管前端）
```bash
cd web && npm run build
cd .. && python run.py
```
浏览器打开 `http://localhost:7850`。

### 问题
本系统提示词不强调参考上下文，如果需要，自行修改提示词，让其参考上下文。  
比如 `app/prompt/mysql_system.md` 修改为：  
```TEXT
你是一个专业的 text2SQL 工具，任务是根据用户输入的自然语言问题，生成等价的、符合标准 MySQL 语法的 SQL 查询语句。
用多行命令行存储。识别用户最新的问题。如果最后问题与前文相关联，要同时考虑最新的几行。若上下文无关，则只考虑最新的问题。
```
比如 `app/prompt/optimizer.md` 增加 
```TEXT
你是一个SQL优化器智能体，负责判断由自然语言生成的SQL指令是否合理，并评估其执行结果是否有效。

请参考以下上下文：

- 用户问题：
```

### Docker
#### 构建镜像
```bash
docker build -t sloth-smart-talk .
```

#### 运行容器
```bash
docker run -d --name sloth-smart-talk-server -p 7850:7850 -v /app/sloth_smart_talk/logs:/app/logs -v /app/sloth_smart_talk/app/config/smart_talk_config.py:/app/app/config/smart_talk_config.py sloth-smart-talk
```

# 📊 项目结构
```
sloth-smart-talk/
├── web/                        # 前端（React + Vite）
│   ├── src/
│   │   ├── App.tsx             # 页面与交互
│   │   ├── api.ts              # SSE 客户端
│   │   ├── EChart.tsx          # ECharts 封装
│   │   ├── main.tsx            # 入口
│   │   └── styles.css          # 样式
│   ├── index.html
│   ├── package.json
│   ├── vite.config.ts
│   └── dist/                   # 构建产物（npm run build 生成）
├── app/                        # 后端
│   ├── api.py                  # FastAPI 接口 + 静态资源托管
│   ├── pipline.py              # LangGraph 工作流定义
│   ├── config/                 # 日志与业务配置
│   ├── modules/                # LLM 链、数据库、文本处理
│   └── prompt/                 # 提示词与示例
├── run.py                      # 服务启动脚本
├── requirements.txt            # Python 依赖
├── pyproject.toml              # 项目配置
├── dockerfile                  # 多阶段 Docker 构建
├── LICENSE                     # MIT 许可证
├── README.md                   # 项目说明文档
├── .gitignore                  # Git 忽略配置
├── .dockerignore               # Docker 忽略配置
└── logs/                       # 日志目录（运行时生成）
```

# ⚠️ 免责声明
本项目仅供学习和研究使用：
- 只是提供一种业务思路，请勿用于非法用途
- 作者不对任何直接或间接损失负责
- 使用者应自行评估风险
- 不建议在生产环境直接使用

# 📝 说明
本项目是个人开发的小工具，主要用于学习和实践。  
代码质量和稳定性不保证，欢迎参考使用。  

# 🙏 致谢

感谢以下开源项目的支持：

- [LangGraph](https://github.com/langchain-ai/langgraph) - 多智能体工作流编排
- [React](https://react.dev/) - 前端界面
- [FastAPI](https://fastapi.tiangolo.com/) - 高性能 API 框架
- [ECharts](https://echarts.apache.org/) - 强大的可视化工具
