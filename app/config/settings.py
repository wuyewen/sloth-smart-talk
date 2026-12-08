"""从 smart_talk_config.yaml 加载基础设施配置。

这里只保存基础设施默认值；MCP Server、用户、模型配置和会话都持久化在数据库中。
"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

# 项目根目录，用于把 SQLite 相对路径解析成绝对路径。
PROJECT_ROOT = Path(__file__).resolve().parents[2]
# 默认配置在 app/config/；Docker 可通过 SMART_TALK_CONFIG 指向挂载的配置。
DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent / "smart_talk_config.yaml"
CONFIG_PATH_ENV = "SMART_TALK_CONFIG"
CONFIG_ENV = "SMART_TALK_ENV"
PYPROJECT_PATH = PROJECT_ROOT / "pyproject.toml"


def _load_project_version() -> str:
    """从 pyproject.toml 的 [project].version 读取应用版本。"""
    source = PYPROJECT_PATH.read_text(encoding="utf-8") if PYPROJECT_PATH.is_file() else ""
    match = re.search(r"(?ms)^\[project\]\s*$.*?^version\s*=\s*[\"']([^\"']+)[\"']", source)
    if not match:
        raise RuntimeError(f"未能在 {PYPROJECT_PATH} 中找到 [project].version")
    return match.group(1)


PROJECT_VERSION = _load_project_version()

# 匹配 ${VAR} 与 ${VAR:-default} 两种写法，密码等敏感值不写入配置。
_ENV_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


def _expand_env(value: Any) -> Any:
    """递归展开字符串、列表和字典中的环境变量占位符。"""
    if isinstance(value, str):
        return _ENV_PATTERN.sub(
            lambda m: os.environ.get(m.group(1), m.group(2) or ""), value
        )
    if isinstance(value, list):
        return [_expand_env(item) for item in value]
    if isinstance(value, dict):
        return {key: _expand_env(item) for key, item in value.items()}
    return value


@dataclass
class ServerSettings:
    """服务监听配置；allowed_ips 限制允许访问的来源 IP。"""

    host: str = "0.0.0.0"
    port: int = 7850
    allowed_ips: list[str] = field(default_factory=lambda: ["127.0.0.1", "::1"])  # 默认仅本机可访问


@dataclass
class DatabaseSettings:
    """数据库方言与连接池参数；SQLite 相对路径以项目根目录为基准。"""

    driver: str = "sqlite"
    path: str = "data/smart_talk.db"
    host: str = "localhost"
    port: int = 3306
    database: str = "smart_talk"
    username: str = "smart_talk"
    password: str = ""
    pool_size: int = 20  # 连接池常驻连接数
    max_overflow: int = 10  # 允许额外创建的连接数

    @property
    def url(self) -> str:
        """按驱动生成 SQLAlchemy 连接串；相对 SQLite 路径以项目根目录为基准。"""
        if self.driver == "sqlite":
            path = Path(self.path)
            if not path.is_absolute():
                path = PROJECT_ROOT / path
            # 首次启动时数据库文件可能尚不存在，先确保父目录存在。
            path.parent.mkdir(parents=True, exist_ok=True)
            return f"sqlite:///{path}"
        if self.driver in {"mysql", "mariadb"}:
            # 密码来自配置中的环境变量占位符，避免明文入配置。
            return (
                f"mysql+pymysql://{self.username}:{self.password}"
                f"@{self.host}:{self.port}/{self.database}?charset=utf8mb4"
            )
        if self.driver in {"postgresql", "postgres"}:
            return (
                f"postgresql+psycopg2://{self.username}:{self.password}"
                f"@{self.host}:{self.port}/{self.database}"
            )
        raise ValueError(f"Unsupported database driver: {self.driver}")


@dataclass
class SecuritySettings:
    """加密密钥、匿名访问、私网放行与 STDIO 命令白名单等安全配置。"""

    encryption_key_env: str = "SMART_TALK_ENCRYPTION_KEY"  # 密钥从该环境变量读取
    encryption_key_id: str = "k1"  # 密文中携带的 Key ID，便于轮换
    encryption_key: str = ""  # 显式注入密钥时使用，通常留空
    users: list[dict[str, Any]] = field(default_factory=list)
    allow_anonymous: bool = True  # 生产环境应关闭并配置用户
    allow_private_networks: bool = False  # SSRF 校验默认拒绝私网目标
    allow_private_cidrs: list[str] = field(default_factory=list)  # 由挂载的 YAML 决定；默认不放行任何私网/回环
    allowed_stdio_commands: list[str] = field(
        default_factory=lambda: ["python", "python3", "node", "npx", "uvx"]
    )
    stdio_working_dir: str = ""

    def token_index(self) -> dict[str, dict[str, Any]]:
        """构造 SHA-256(Token) 到用户描述的映射，明文 Token 不留在索引里。"""
        index: dict[str, dict[str, Any]] = {}
        for user in self.users:
            # Token 同样支持环境变量注入；空值用户直接跳过。
            token = _expand_env(user.get("api_token", ""))
            if not token:
                continue
            index[hashlib.sha256(token.encode()).hexdigest()] = user
        return index


@dataclass
class LLMSettings:
    """默认模型参数；运行期可由数据库中的模型配置覆盖。"""

    provider: str = "openai"
    model_name: str = "gpt-4o-mini"
    api_base: str = ""
    api_key: str = ""
    temperature: float = 0.1
    max_tokens: int | None = None  # 未设置时由模型默认行为决定
    context_window: int = 128000  # TokenBudget 据此计算压缩水位与输出预留


@dataclass
class AgentSettings:
    """Agent 执行边界：迭代/工具次数、超时、Token 与并发上限。"""

    max_iterations: int = 8  # 单次运行最大推理轮数
    max_tool_calls: int = 16  # 单次运行最多调用工具的次数
    max_parallel_tools: int = 5  # 可并行的工具调用数上限
    tool_timeout_ms: int = 15000  # 单个工具调用超时（毫秒）
    max_run_duration_ms: int = 120000  # 单次运行总时长上限（毫秒）
    max_retries: int = 2  # 参数错误等场景的重试次数
    max_tokens_per_run: int = 100000  # 单次运行 Token 总预算
    max_input_context_tokens: int = 60000  # 输入上下文上限，超出前触发压缩
    max_user_concurrency: int = 3  # 单用户并发运行上限
    max_server_concurrency: int = 5  # 单服务端并发调用上限


@dataclass
class ContextSettings:
    """上下文压缩与结果快照参数：原始窗口、摘要上限、截断限制与数据保留期。"""

    raw_window_turns: int = 5  # 压缩后保留的最近对话轮数
    summary_max_tokens: int = 1500  # 摘要 Token 上限，超出后仅保留核心字段
    compression_threshold: float = 0.75  # 达到输入预算该比例即触发压缩
    tool_result_max_tokens: int = 4000  # 工具结果进入上下文的 Token 上限
    tool_result_max_bytes: int = 12288  # 工具结果进入上下文的字节上限
    sample_rows: int = 5  # 快照截断后随摘要返回的样本行数
    summary_timeout_ms: int = 5000  # 摘要生成超时，超时走降级
    snapshot_ttl_hours: int = 168  # 工具结果快照保留小时数
    conversation_ttl_days: int = 90  # 会话保留天数
    trace_ttl_days: int = 90  # 执行轨迹保留天数
    approval_ttl_days: int = 90  # 审批记录保留天数


@dataclass
class MCPSettings:
    """MCP 连接超时、熔断阈值与工具缓存参数。"""

    default_timeout_ms: int = 15000  # MCP 请求默认超时（毫秒）
    failure_threshold: int = 5  # 触发熔断的连续失败次数
    open_duration_seconds: int = 60  # 熔断打开后保持的时间（秒）
    half_open_probe: int = 1  # 半开状态允许的探测请求数
    max_cached_tools: int = 128  # 缓存的工具定义数量上限
    refresh_interval_seconds: int = 0  # 工具列表刷新间隔（秒），0 表示不按固定间隔刷新


@dataclass
class Settings:
    """聚合各配置段，并提供统一的 YAML 加载入口。"""

    environment: str = field(default_factory=lambda: os.environ.get(CONFIG_ENV, "development"))
    server: ServerSettings = field(default_factory=ServerSettings)
    database: DatabaseSettings = field(default_factory=DatabaseSettings)
    security: SecuritySettings = field(default_factory=SecuritySettings)
    llm: LLMSettings = field(default_factory=LLMSettings)
    agent: AgentSettings = field(default_factory=AgentSettings)
    context: ContextSettings = field(default_factory=ContextSettings)
    mcp: MCPSettings = field(default_factory=MCPSettings)

    def validate_startup(self) -> None:
        """校验启动安全边界，不执行数据库结构变更。"""
        if self.environment not in {"development", "production"}:
            raise RuntimeError("SMART_TALK_ENV must be development or production")
        if not 1 <= self.server.port <= 65535:
            raise RuntimeError("server.port must be between 1 and 65535")
        if self.database.driver not in {"sqlite", "mysql", "mariadb", "postgresql", "postgres"}:
            raise RuntimeError(f"Unsupported database driver: {self.database.driver}")
        if self.environment != "production":
            return
        if self.security.allow_anonymous:
            raise RuntimeError("production requires security.allow_anonymous=false")
        if any(not _expand_env(user.get("api_token", "")) for user in self.security.users):
            raise RuntimeError("production requires a user token for every configured user")
        if not self.security.token_index():
            raise RuntimeError("production requires at least one configured user token")
        if not any(user.get("role", "user") == "admin" for user in self.security.users):
            raise RuntimeError("production requires at least one admin user")
        from app.security.encryption import validate_encryption_keys

        validate_encryption_keys(self.security)

    @classmethod
    def load(cls, path: str | Path | None = None) -> "Settings":
        """读取 YAML 并展开环境变量；SMART_TALK_CONFIG 可覆盖默认路径。"""
        config_path = Path(path) if path else Path(os.environ.get(CONFIG_PATH_ENV, DEFAULT_CONFIG_PATH))
        raw: dict[str, Any] = {}
        if config_path.is_file():
            with config_path.open("r", encoding="utf-8") as handle:
                raw = yaml.safe_load(handle) or {}
        # 先展开占位符再构造各配置段，密码等敏感值只在运行时从环境变量注入。
        raw = _expand_env(raw) or {}
        return cls(
            environment=os.environ.get(CONFIG_ENV, raw.get("environment", "development")),
            server=ServerSettings(**raw.get("server", {})),
            database=DatabaseSettings(**raw.get("database", {})),
            security=SecuritySettings(**raw.get("security", {})),
            llm=LLMSettings(**raw.get("llm", {})),
            agent=AgentSettings(**raw.get("agent", {})),
            context=ContextSettings(**raw.get("context", {})),
            mcp=MCPSettings(**raw.get("mcp", {})),
        )


settings = Settings.load()
