import logging
import subprocess
import sys
import pathlib

from config.logging_config import init_logging_and_scheduler
from config.smart_talk_config import API_PORT, WEB_PORT, SERVER_IP, STREAMLIT_IP

sys.path.append(str(pathlib.Path(__file__).parent))

# 初始化日志和定时任务
scheduler = init_logging_and_scheduler()

# 获取模块级 logger
logger = logging.getLogger(__name__)

def run_streamlit():
    """启动 Streamlit 应用"""
    app_path = pathlib.Path(__file__).parent / "app.py"

    cmd = [
        sys.executable, "-m", "streamlit", "run",
        str(app_path),
        f"--server.port={WEB_PORT}",
        f"--server.address={STREAMLIT_IP}",
        "--server.headless=true",
        "--browser.gatherUsageStats=false",
    ]

    print(f"🚀 启动 Streamlit 页面服务: http://{SERVER_IP}:{WEB_PORT}")
    logger.info(f"🚀 启动 Streamlit 页面服务: http://{SERVER_IP}:{WEB_PORT}")
    subprocess.run(cmd)


def run_api():
    """启动 FastAPI 服务"""
    import uvicorn
    print(f"🚀 启动 FastAPI 接口服务: http://{SERVER_IP}:{API_PORT}")
    logger.info(f"🚀 启动 FastAPI 接口服务: http://{SERVER_IP}:{API_PORT}")
    print(f"📖 接口文档地址: http://{SERVER_IP}:{API_PORT}/docs")
    logger.info(f"📖 接口文档地址: http://{SERVER_IP}:{API_PORT}/docs")
    uvicorn.run("api:app", host=STREAMLIT_IP, port=API_PORT, reload=False)


def run_all():
    """同时启动 Streamlit 和 FastAPI"""
    import threading

    # Streamlit 在子线程启动
    t_streamlit = threading.Thread(target=run_streamlit, daemon=True)
    t_streamlit.start()

    # FastAPI 在主线程启动（uvicorn 需要主线程事件循环）
    run_api()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="SagaMonitor AI 启动器")
    parser.add_argument(
        "--mode",
        choices=["streamlit", "api", "all"],
        default="all",
        help="启动模式: streamlit(仅页面) | api(仅接口) | all(全部启动，默认)"
    )
    args = parser.parse_args()

    if args.mode == "streamlit":
        run_streamlit()
    elif args.mode == "api":
        run_api()
    else:
        run_all()

