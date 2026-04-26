# 树懒项目-智能问数-语音数据多智能体沟通系统

![Python](https://img.shields.io/badge/Python-3.9+-blue.svg)
![License](https://img.shields.io/badge/License-MIT-green.svg)
![Streamlit](https://img.shields.io/badge/Streamlit-1.28+-red.svg)
![FastAPI](https://img.shields.io/badge/FastAPI-0.68+-teal.svg)
![LangGraph](https://img.shields.io/badge/LangGraph-0.0.50+-orange.svg)

> 🤖 基于多智能体（Multi-Agent）的 Saga 分布式事务智能监控与分析系统  
> 💬 自然语言驱动数据洞察，可视化呈现执行状态

## 🎯 项目简介

**Sloth Smart Talk** 是一个基于 LangGraph 多智能体工作流的智能数据问答系统，这里对 Saga 分布式事务的监控与分析。用户可以通过自然语言提问，系统自动完成 SQL 生成、数据查询、结果优化和可视化展示的全流程。

## ✨ 核心特性

- 🧠 **多智能体协作**：基于 LangGraph 构建的 SQL 生成、执行、优化、可视化四个智能体协同工作
- 🔄 **自动优化机制**：内置 SQL 优化器，自动检测并修正不合理的查询，支持最多 3 次重试
- 📊 **智能可视化**：根据数据类型自动选择最合适的图表（折线图、柱状图、饼图）
- 🌐 **双接口支持**：同时提供 Streamlit Web 界面和 FastAPI REST API
- 🔌 **模型兼容性强**：支持所有 OpenAI 兼容的 LLM（通义千问、Kimi、DeepSeek 等）
- 🐳 **容器化部署**：提供 Docker 镜像，一键部署
- 📝 **上下文感知**：支持多轮对话，理解用户问题的上下文关联

## 🏗️ 核心架构  
### 工作流架构：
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

### 后端框架
- **LangGraph** - 多智能体工作流编排
- **LangChain** - LLM 应用开发框架
- **FastAPI** - 高性能 REST API
- **APScheduler** - 定时任务调度

### 前端框架
- **Streamlit** - 快速构建数据应用
- **Streamlit-ECharts** - ECharts 可视化集成

### 数据库
- **MySQL** - 关系型数据存储
- **PyMySQL** / **mysql-connector-python** - MySQL 驱动

### AI 模型
- **OpenAI 兼容模型** - 支持 qwen、kimi、deepseek 等
- **langchain-openai** - OpenAI API 客户端

### 其他
- **Uvicorn** - ASGI 服务器
- **RotatingFileHandler** - 日志轮转管理

## 🚀 快速开始

### 环境要求

- Python 3.9+
- MySQL 5.7+ 或 8.0+
- 可用的 LLM API（OpenAI 兼容）

### 使用前操作
先将config/smart_talk_config.py.example   改名smart_talk_config.py，并修改文件里的参数。  

### 问题
本系统提示词不强调参考上下文，如果需要，自行修改提示词，让其参考上下文。  
比如mysql_system.md 修改为：  
```TEXT
你是一个专业的 text2SQL 工具，任务是根据用户输入的自然语言问题，生成等价的、符合标准 MySQL 语法的 SQL 查询语句。
用多行命令行存储。识别用户最新的问题。如果最后问题与前文相关联，要同时考虑最新的几行。若上下文无关，则只考虑最新的问题。
```
比如 optimizer.md 增加 
```TEXT
你是一个SQL优化器智能体，负责判断由自然语言生成的SQL指令是否合理，并评估其执行结果是否有效。

请参考以下上下文：

- 用户问题：
```


### 安装依赖
```bash
pip3 install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
```

### 运行
#### 同时启动页面(7851) + 接口(7850)
```bash
python run.py
```

#### 仅启动页面
```bash
python run.py --mode streamlit
```

#### 仅启动接口
```bash
python run.py --mode api
```

### docker
#### 构建镜像
```bash
docker build -t sloth-smart-talk .
```

#### 运行容器
```bash
docker run -d --name sloth-smart-talk-server -p 7851:7851 -p 7850:7850 -v /app/sloth_smart_talk/logs:/app/logs -v /app/sloth_smart_talk/config/smart_talk_config.py:/app/config/smart_talk_config.py sloth-smart-talk
```

# 📊 项目结构
sloth-smart-talk/  
├── app.py # Streamlit Web 界面  
├── api.py # FastAPI REST 接口  
├── pipline.py # LangGraph 工作流定义  
├── run.py # 启动脚本  
├── requirements.txt # Python 依赖  
├── pyproject.toml # 项目配置  
├── dockerfile # Docker 构建文件  
├── LICENSE # MIT 许可证  
├── README.md # 项目说明文档  
├── .gitignore # Git 忽略配置  
├── .dockerignore # Docker 忽略配置  
│ ├── config/  
│ ├── init.py  
│ ├── logging_config.py # 日志配置  
│ └── smart_talk_config.py.example # 配置文件模板  
│ ├── modules/  
│ ├── init.py  
│ ├── langchainhelper.py # LLM 链和 Prompt 管理  
│ ├── mysqlhelper.py # MySQL 数据库操作  
│ └── texthelper.py # 文本处理工具  
│ ├── prompt/  
│ ├── init.py  
│ ├── mysql_system.md # SQL 生成系统提示词  
│ ├── mysql_examples.json # SQL 生成示例  
│ ├── echarts_system.md # 可视化系统提示词  
│ ├── echarts_examples.json # 可视化示例  
│ ├── echarts_saga_trend.json # Saga 趋势图配置  
│ ├── saga_trend_result.json # Saga 趋势图数据  
│ └── optimizer.md # SQL 优化器提示词  
│ └── logs/ # 日志目录（运行时生成）  
└── *.log  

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
- [Streamlit](https://streamlit.io/) - 快速构建数据应用
- [FastAPI](https://fastapi.tiangolo.com/) - 高性能 API 框架
- [ECharts](https://echarts.apache.org/) - 强大的可视化工具


