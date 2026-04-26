import logging
import os
import shutil
from datetime import datetime, timedelta
from pathlib import Path
from logging.handlers import RotatingFileHandler

from apscheduler.schedulers.background import BackgroundScheduler



# 日志目录
LOG_DIR = "logs"
# 单文件大小
LOG_FILE_SIZE = 200 * 1024 * 1024      # 200MB
# 同一天内最多保留的轮转文件数
LOG_BACKUP_MAX_COUNT = 10


# ========== 路径配置 ==========
current_dir = Path(__file__).resolve().parent          # config 目录
BASE_DIR = current_dir.parent                           # 项目根目录
LOG_DIR = BASE_DIR / LOG_DIR                             # logs 目录
LOG_DIR.mkdir(exist_ok=True)

LOG_MAX_BYTES = LOG_FILE_SIZE      # 200MB
LOG_BACKUP_COUNT = LOG_BACKUP_MAX_COUNT                   # 同一天内最多保留的轮转文件数

# ========== 自定义 RotatingFileHandler ==========
class DateRotatingFileHandler(RotatingFileHandler):
    """
    自定义 RotatingFileHandler，轮转时按日期和序号命名文件。
    格式：all-YYYY-MM-DD-n.log
    """
    def __init__(self, filename, mode='a', maxBytes=0, backupCount=0, encoding=None, delay=False):
        super().__init__(filename, mode, maxBytes, backupCount, encoding, delay)

    def doRollover(self):
        if self.stream:
            self.stream.close()
            self.stream = None

        today = datetime.now().strftime("%Y-%m-%d")

        # 计算当前日期的下一个序号
        existing = list(LOG_DIR.glob(f"all-{today}-*.log"))
        max_num = 0
        for f in existing:
            try:
                num = int(f.stem.split('-')[-1])
                if num > max_num:
                    max_num = num
            except (ValueError, IndexError):
                continue
        next_num = max_num + 1

        # 新文件名
        new_name = LOG_DIR / f"all-{today}-{next_num}.log"

        # 重命名当前文件
        if os.path.exists(self.baseFilename):
            os.rename(self.baseFilename, str(new_name))

        # 删除超出 backupCount 的旧文件（同一日期内）
        if self.backupCount > 0:
            files = sorted(LOG_DIR.glob(f"all-{today}-*.log"),
                           key=lambda x: int(x.stem.split('-')[-1]))
            while len(files) > self.backupCount:
                oldest = files.pop(0)
                oldest.unlink()

        # 重新打开新文件
        if not self.delay:
            self.stream = self._open()

# ========== 归档函数（每天凌晨执行）==========
def archive_yesterday_logs():
    yesterday = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
    month_dir = LOG_DIR / yesterday[:7]   # 格式：YYYY-MM
    month_dir.mkdir(exist_ok=True)

    for file in LOG_DIR.glob(f"all-{yesterday}-*.log"):
        dest = month_dir / file.name
        shutil.move(str(file), str(dest))

# ========== 日志配置初始化 ==========
def setup_logging():
    handler = DateRotatingFileHandler(
        filename=LOG_DIR / "all.log",   # 临时文件
        maxBytes=LOG_MAX_BYTES,
        backupCount=LOG_BACKUP_COUNT,
        encoding='utf-8'
    )

    formatter = logging.Formatter('%(asctime)s %(levelname)s %(message)s')
    handler.setFormatter(formatter)
    handler.setLevel(logging.INFO)

    # 获取 uvicorn 和根日志记录器
    uvicorn_logger = logging.getLogger("uvicorn")
    uvicorn_access = logging.getLogger("uvicorn.access")
    root_logger = logging.getLogger()

    # 清空已有 handler，避免重复
    root_logger.handlers.clear()
    uvicorn_logger.handlers.clear()
    uvicorn_access.handlers.clear()

    # 添加自定义 handler
    root_logger.addHandler(handler)
    uvicorn_logger.addHandler(handler)
    uvicorn_access.addHandler(handler)

    root_logger.setLevel(logging.INFO)
    uvicorn_logger.setLevel(logging.INFO)
    uvicorn_access.setLevel(logging.INFO)

# 在应用启动时调用
def init_logging_and_scheduler():
    setup_logging()

    # 启动定时任务（每天凌晨 0:05 执行归档）
    scheduler = BackgroundScheduler()
    scheduler.add_job(archive_yesterday_logs, 'cron', hour=0, minute=5)
    scheduler.start()

    # 返回 scheduler 以便在应用关闭时停止（可选）
    return scheduler