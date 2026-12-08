import logging
import pathlib
import sys

import uvicorn

ROOT = pathlib.Path(__file__).resolve().parent
if str(ROOT) in sys.path:
    sys.path.remove(str(ROOT))
sys.path.insert(0, str(ROOT))

from app.config.logging_config import init_logging_and_scheduler  # noqa: E402
from app.config.settings import settings  # noqa: E402
from app.observability.cleanup import cleanup_expired  # noqa: E402

settings.validate_startup()

# 初始化日志和定时任务
scheduler = init_logging_and_scheduler()
scheduler.add_job(cleanup_expired, "interval", hours=1, id="retention-cleanup", replace_existing=True)

logger = logging.getLogger(__name__)


if __name__ == "__main__":
    host = settings.server.host
    port = settings.server.port
    print(f"🚀 启动服务: http://localhost:{port} (监听 {host})")
    logger.info("启动服务: %s:%s", host, port)
    uvicorn.run("app.api:app", host=host, port=port, reload=False)
