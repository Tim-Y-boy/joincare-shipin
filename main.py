import sys
import os

# 确保当前目录在 path 中
sys.path.append(os.getcwd())

from app.config import config
from app.services.feishu_service import FeishuService
from app.core.scheduler import SchedulerManager
from app.utils.logger import get_logger

logger = get_logger('app')


def main():
    logger.info('Initializing application...')

    # 1. 获取摄像头配置
    logger.info('Fetching camera configurations...')
    cameras = FeishuService.batch_get_cameras(
        config.aily_app_id,
        config.aily_app_secret,
        config.base_token,
        config.camera_table_id
    )

    if not cameras:
        logger.warning('No cameras found or failed to fetch configuration.')
        return

    # 2. 初始化调度器
    scheduler_manager = SchedulerManager()

    # 3. 添加任务
    scheduler_manager.add_camera_tasks(cameras)

    # 4. 启动
    scheduler_manager.start()


if __name__ == '__main__':
    main()
