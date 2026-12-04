import logging
import pathlib
import sys

import uvicorn

ROOT = pathlib.Path(__file__).resolve().parent
if str(ROOT) in sys.path:
    sys.path.remove(str(ROOT))
sys.path.insert(0, str(ROOT))

from app.config.logging_config import init_logging_and_scheduler  # noqa: E402
from app.config.smart_talk_config import SERVER_IP, STREAMLIT_IP, WEB_PORT  # noqa: E402

# 初始化日志和定时任务
scheduler = init_logging_and_scheduler()

logger = logging.getLogger(__name__)


if __name__ == "__main__":
    print(f"🚀 启动服务: http://{SERVER_IP}:{WEB_PORT}")
    logger.info(f"🚀 启动服务: http://{SERVER_IP}:{WEB_PORT}")
    uvicorn.run("app.api:app", host=STREAMLIT_IP, port=WEB_PORT, reload=False)
