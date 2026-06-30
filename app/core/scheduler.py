from apscheduler.executors.pool import ThreadPoolExecutor
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.events import EVENT_JOB_MISSED, EVENT_JOB_MAX_INSTANCES, EVENT_JOB_ERROR
from app.core.task_handler import TaskHandler
from app.utils.time_utils import get_timestamp
from app.utils.shutdown import request_shutdown
from app.utils.logger import get_logger, log_schedule
from app.services.feishu_service import FeishuService
from app.config import config
import datetime
import time

logger = get_logger('app')


class SchedulerManager:
    def __init__(self, max_workers=50):
        executors = {
            'default': ThreadPoolExecutor(max_workers)
        }
        # 使用 BackgroundScheduler 替代 BlockingScheduler
        # BackgroundScheduler 不会劫持 Ctrl+C，由我们自己的主循环控制退出
        self.scheduler = BackgroundScheduler(executors=executors)
        self.scheduler.add_listener(
            self._job_listener,
            EVENT_JOB_MISSED | EVENT_JOB_MAX_INSTANCES | EVENT_JOB_ERROR
        )

    def _job_listener(self, event):
        """监听任务异常事件并发送通知"""
        if event.exception:
            log_schedule('任务崩溃', event.job_id, detail=str(event.exception))
            msg = f"监控任务异常: {event.job_id} 发生错误"
        elif event.code == EVENT_JOB_MISSED:
            log_schedule('任务错过', event.job_id)
            return
        elif event.code == EVENT_JOB_MAX_INSTANCES:
            log_schedule('任务堆积', event.job_id, detail='实例数超限')
            msg = f"监控告警: {event.job_id} 任务堆积超过上限，请检查网络或调整频率"
        else:
            return

        logger.info(f"Notification: {msg}")

    def add_camera_tasks(self, cameras):
        logger.info(f'Adding tasks for {len(cameras)} cameras...')

        total_cameras = len(cameras)

        for i, camera in enumerate(cameras):
            is_video = camera.record_type == "视频"

            if camera.key_frames == "开启":
                if is_video:
                    logger.info(f'Adding KeyFrame Video task for {camera.code}')
                    task_func = TaskHandler.key_frame_video_task
                    task_id = f"keyframe_video_{camera.code}"
                else:
                    logger.info(f'Adding KeyFrame task for {camera.code}')
                    task_func = TaskHandler.key_frame_task
                    task_id = f"keyframe_{camera.code}"

                self.scheduler.add_job(
                    task_func,
                    "date",
                    args=[camera],
                    id=task_id,
                    max_instances=10,
                    coalesce=True
                )
            else:
                if is_video:
                    logger.info(f'Adding Video task for {camera.code} (every {camera.frequency}s)')
                    task_func = TaskHandler.video_task
                    task_id = f"video_{camera.code}"
                else:
                    logger.info(f'Adding Interval task for {camera.code} (every {camera.frequency}s)')
                    task_func = TaskHandler.screenshot_task
                    task_id = f"screenshot_{camera.code}"

                interval = camera.frequency
                if total_cameras > 0 and interval > 0:
                    delay = (i / total_cameras) * interval
                    logger.debug(f'  Camera {camera.code} scheduled with delay: {delay:.1f}s')
                else:
                    delay = 0

                self.scheduler.add_job(
                    task_func,
                    "interval",
                    seconds=interval,
                    args=[camera],
                    id=task_id,
                    max_instances=10,
                    coalesce=True,
                    misfire_grace_time=300,
                    next_run_time=datetime.datetime.now() + datetime.timedelta(seconds=delay)
                )

    def _do_shutdown(self):
        """优雅关闭：先通知任务退出，再关闭调度器"""
        logger.info('正在优雅关闭...')

        # 1. 通知所有关键帧死循环任务退出
        request_shutdown()

        # 2. 等待关键帧任务退出（最多 5 秒）
        logger.info('等待关键帧任务退出...')
        for _ in range(50):
            if not hasattr(TaskHandler, '_running_tasks') or TaskHandler._running_tasks <= 0:
                break
            time.sleep(0.1)

        # 3. 关闭调度器（不再等待运行中的任务）
        self.scheduler.shutdown(wait=False)
        logger.info('程序已退出')

    def start(self):
        """启动调度器并用主循环保持运行，Ctrl+C 优雅退出"""
        self.scheduler.start()
        logger.info('Scheduler started. Press Ctrl+C to stop.')
        try:
            # 主循环：保持程序运行，由我们自己的代码处理 Ctrl+C
            while True:
                time.sleep(1)
        except (KeyboardInterrupt, SystemExit):
            pass
        finally:
            self._do_shutdown()
