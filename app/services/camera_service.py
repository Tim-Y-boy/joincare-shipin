import random
import time
import os
import sys
import cv2
import threading

# pyautogui 是可选依赖，仅在 capture_source = screenshot 时需要
try:
    import pyautogui
    PYAUTOGUI_AVAILABLE = True
except ImportError:
    PYAUTOGUI_AVAILABLE = False
    import logging
    logging.getLogger('app').warning('pyautogui not installed. Screen capture/recording will not work.')

# 添加项目根目录到 Python 路径
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..')))
from app.config import config
from app.utils.image_utils import process_frame_with_box
from app.utils.logger import get_logger, log_capture

logger = get_logger('app')

class CameraService:

    # 每个摄像头的上次连接状态（用于去重重复的连接失败 WARNING）
    _last_conn_ok = {}
    # 每个摄像头上次输出失败 DEBUG 的时间戳（用于冷却，避免每秒刷屏）
    _last_fail_log_time = {}

    @staticmethod
    def _should_log_fail(link, cooldown=30):
        """连接失败 DEBUG 日志冷却：同一 link 至少间隔 cooldown 秒才再输出"""
        now = time.time()
        last = CameraService._last_fail_log_time.get(link, 0)
        if now - last >= cooldown:
            CameraService._last_fail_log_time[link] = now
            return True
        return False

    @staticmethod
    def _open_video_with_timeout(link, timeout=3.0):
        """使用子线程打开视频流，实现硬超时控制"""
        result = [None]

        def open_stream():
            try:
                result[0] = cv2.VideoCapture(link, cv2.CAP_FFMPEG)
            except Exception as e:
                logger.error(f'Failed to open stream {link}: {e}')

        thread = threading.Thread(target=open_stream)
        thread.daemon = True

        t0 = time.time()
        thread.start()
        thread.join(timeout)
        t1 = time.time()

        if thread.is_alive():
            prev_ok = CameraService._last_conn_ok.get(link, True)
            if prev_ok:
                logger.warning(f'VideoCapture opening exceeded {timeout}s for {link}')
                CameraService._last_conn_ok[link] = False
            elif CameraService._should_log_fail(link):
                logger.debug(f'VideoCapture still timing out for {link}')
            return None

        elapsed = t1 - t0
        if elapsed > 2.0:
            logger.debug(f'VideoCapture opened slowly in {elapsed:.2f}s for {link}')
        return result[0]

    @staticmethod
    def capture_from_stream(link, path):
        """链接摄像头视频流，截取视频帧数"""
        # 针对 RTSP 流，强制使用 TCP 传输可以大大减少 PPS 丢包问题，同时加上 5 秒超时防阻塞
        os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "rtsp_transport;tcp|stimeout;5000000"

        # 强制使用 FFmpeg 后端，并加上 3 秒硬超时
        video = CameraService._open_video_with_timeout(link, timeout=3.0)

        if video is None or not video.isOpened():
            prev_ok = CameraService._last_conn_ok.get(link, True)
            if prev_ok:
                logger.warning(f'Failed to open video stream or timeout: {link}')
                CameraService._last_conn_ok[link] = False
            elif CameraService._should_log_fail(link):
                logger.debug(f'Still unable to open video stream for {link}')
            if video:
                video.release()
            return None

        # 连接成功，重置状态
        CameraService._last_conn_ok[link] = True

        # 缓冲区可以适当留一点，设为1极易导致丢关键帧
        video.set(cv2.CAP_PROP_BUFFERSIZE, 3)

        skipped_frames = 0
        max_skip_frames = 60  # 增加最大尝试次数，等待下一个关键帧 (约 2-3 秒)
        valid_frame = None

        for _ in range(max_skip_frames):
            ret, frame = video.read()
            if not ret:
                break

            skipped_frames += 1

            if frame is not None and frame.size > 0:
                gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

                # 计算图像的平均亮度和标准差（细节）
                mean, stddev = cv2.meanStdDev(gray)

                # mean > 10: 排除纯黑
                # stddev > 5: 排除纯灰（解码失败的底图）或纯色
                if mean[0][0] > 10 and stddev[0][0] > 5.0:
                    valid_frame = frame
                    break  # 终于拿到正常画面，跳出循环

        if valid_frame is None:
            prev_ok = CameraService._last_conn_ok.get(link, False)
            if prev_ok:
                logger.warning(f'Failed to read any valid frame from {link} after {skipped_frames} tries.')
                CameraService._last_conn_ok[link] = False
            elif CameraService._should_log_fail(link):
                logger.debug(f'Still no valid frame from {link}')
            video.release()
            return None

        # 确保目录存在
        os.makedirs(path, exist_ok=True)

        # 生成文件名
        random_num = random.randint(0, 1000000)
        r = str(time.time()) + str(random_num)

        filename = os.path.join(path, 'screenshot_{}.png'.format(r))
        is_written = cv2.imwrite(filename, valid_frame)
        logger.debug(f'Captured: {os.path.basename(filename)} (skipped {skipped_frames} frames)')

        video.release()
        return filename if is_written else None

    @staticmethod
    def capture_fullscreen(path=None, region=None):
        """截取屏幕"""
        if not PYAUTOGUI_AVAILABLE:
            logger.error('pyautogui not installed. Cannot capture screen.')
            return None

        if path is None:
            path = config.save_path

        # 确保保存目录存在
        os.makedirs(path, exist_ok=True)

        # 截取
        try:
            if region is None:
                screenshot = pyautogui.screenshot()
            else:
                screenshot = pyautogui.screenshot(region=region)
        except Exception as e:
            logger.error(f'Screenshot failed: {e}')
            return None

        # 生成文件名
        random_num = random.randint(0, 1000000)
        r = str(time.time()) + str(random_num)
        name = os.path.join(path, 'screenshot_{}.png'.format(r))

        # 保存截图
        screenshot.save(name)

        return name

    @staticmethod
    def record_screen(duration, path=None, region=None, fps=2, points_list=None, box_mode=None):
        """录制屏幕视频

        Args:
            duration (int): 录制时长(秒)
            path (str): 保存路径
            region (tuple): 录制区域 (left, top, width, height)，默认为全屏
            fps (int): 帧率
            points_list (list): 框选点位列表
            box_mode (str): 框选模式 ("内部" 或 "外部")

        Returns:
            str: 视频文件路径
        """
        if not PYAUTOGUI_AVAILABLE:
            logger.error('pyautogui not installed. Cannot record screen.')
            return None

        import numpy as np

        if path is None:
            path = config.save_path

        # 确保保存目录存在
        os.makedirs(path, exist_ok=True)

        # 获取屏幕尺寸
        screen_width, screen_height = pyautogui.size()

        # 确定录制区域
        if region:
            x, y, width, height = region
        else:
            x, y, width, height = 0, 0, screen_width, screen_height

        # 生成文件名
        random_num = random.randint(0, 1000000)
        r = str(time.time()) + str(random_num)
        filename = os.path.join(path, 'record_{}.mp4'.format(r))

        # 初始化视频写入器
        # 使用 mp4v 编码器
        fourcc = cv2.VideoWriter_fourcc(*'mp4v')
        out = cv2.VideoWriter(filename, fourcc, fps, (width, height))

        start_time = time.time()
        end_time = start_time + duration
        frame_interval = 1.0 / fps

        try:
            while time.time() < end_time:
                frame_start_time = time.time()

                # 截取屏幕
                if region:
                    img = pyautogui.screenshot(region=region)
                else:
                    img = pyautogui.screenshot()

                # 转换为numpy数组
                frame = np.array(img)

                # RGB转BGR (OpenCV使用BGR格式)
                frame = cv2.cvtColor(frame, cv2.COLOR_RGB2BGR)

                # 应用框选逻辑
                if points_list and box_mode:
                    frame = process_frame_with_box(frame, points_list, box_mode)

                # 写入视频帧
                out.write(frame)

                # 控制帧率
                elapsed = time.time() - frame_start_time
                if elapsed < frame_interval:
                    time.sleep(frame_interval - elapsed)

        except Exception as e:
            logger.error(f'Screen recording failed: {e}')
            out.release()
            if os.path.exists(filename):
                try:
                    os.remove(filename)
                except:
                    pass
            return None
        finally:
            out.release()

        logger.info(f'Screen recording saved: {filename}')
        return filename

    @staticmethod
    def record_from_stream(link, duration, path=None, fps=2, points_list=None, box_mode=None):
        """从摄像头流录制视频

        Args:
            link (str): 摄像头流链接
            duration (int): 录制时长(秒)
            path (str): 保存路径
            fps (int): 帧率
            points_list (list): 框选点位列表
            box_mode (str): 框选模式 ("内部" 或 "外部")

        Returns:
            str: 视频文件路径
        """
        import numpy as np

        # 针对 RTSP 流，强制使用 TCP 传输以减少丢包导致的解码失败，加上超时
        os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "rtsp_transport;tcp|stimeout;5000000"

        if path is None:
            try:
                path = config.save_path
            except:
                path = './screenshot/'

        # 确保保存目录存在
        os.makedirs(path, exist_ok=True)

        # 强制使用 FFmpeg 后端，避免 OpenCV 错误地使用 CV_IMAGES 后端解析，并加 3 秒硬超时
        video = CameraService._open_video_with_timeout(link, timeout=3.0)

        if video is None or not video.isOpened():
            prev_ok = CameraService._last_conn_ok.get(link, True)
            if prev_ok:
                logger.warning(f'Failed to open video stream or timeout: {link}')
                CameraService._last_conn_ok[link] = False
            else:
                logger.debug(f'Still unable to open video stream for {link}')
            if video:
                video.release()
            return None

        # 连接成功，重置状态
        CameraService._last_conn_ok[link] = True

        video.set(cv2.CAP_PROP_BUFFERSIZE, 3)

        # 跳过前几帧并等待一个有效帧，以确保解码器准备就绪并且能够正确获取 width/height
        valid_frame_found = False
        valid_frame = None
        for _ in range(30):
            ret, frame = video.read()
            if ret and frame is not None and frame.size > 0:
                gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                mean, stddev = cv2.meanStdDev(gray)
                # 排除纯黑或纯灰（解码失败图）
                if mean[0][0] > 10 and stddev[0][0] > 5.0:
                    valid_frame_found = True
                    valid_frame = frame
                    break

        if not valid_frame_found:
            prev_ok = CameraService._last_conn_ok.get(link, False)
            if prev_ok:
                logger.warning(f'Failed to get valid initial frame from stream: {link}')
                CameraService._last_conn_ok[link] = False
            elif CameraService._should_log_fail(link):
                logger.debug(f'Still no valid initial frame from {link}')
            video.release()
            return None

        # 获取视频流的尺寸 (根据第一帧有效帧)
        height, width = valid_frame.shape[:2]

        # 生成文件名
        random_num = random.randint(0, 1000000)
        r = str(time.time()) + str(random_num)
        filename = os.path.join(path, 'record_{}.mp4'.format(r))

        # 初始化视频写入器
        fourcc = cv2.VideoWriter_fourcc(*'mp4v')
        out = cv2.VideoWriter(filename, fourcc, fps, (width, height))

        # 应用框选逻辑到有效帧
        if points_list and box_mode:
            valid_frame = process_frame_with_box(valid_frame, points_list, box_mode)

        # 先写入获取到的第一个有效帧
        out.write(valid_frame)

        start_time = time.time()
        end_time = start_time + duration
        frame_interval = 1.0 / fps
        last_write_time = 0

        try:
            while time.time() < end_time:
                ret, frame = video.read()
                if ret and frame is not None and frame.size > 0:
                    current_time = time.time()
                    # 控制帧率：连续读取以清空缓冲区，但只按设定的间隔写入视频文件
                    if current_time - last_write_time >= frame_interval:
                        # 应用框选逻辑
                        if points_list and box_mode:
                            frame = process_frame_with_box(frame, points_list, box_mode)

                        out.write(frame)
                        last_write_time = current_time
                else:
                    logger.warning(f'Failed to read frame from stream or frame invalid: {link}')
                    break

        except Exception as e:
            logger.error(f'Stream recording failed: {e}')
            out.release()
            video.release()
            if os.path.exists(filename):
                try:
                    os.remove(filename)
                except:
                    pass
            return None
        finally:
            out.release()
            video.release()

        logger.info(f'Stream recording saved: {filename}')
        return filename

    @staticmethod
    def record_video(camera, duration, path=None, fps=2):
        """统一的视频录制接口，根据配置自动选择录制来源

        Args:
            camera (Camera): 摄像头对象
            duration (int): 录制时长(秒)
            path (str): 保存路径
            fps (int): 帧率

        Returns:
            str: 视频文件路径
        """
        capture_source = config.capture_source
        if capture_source == 'screenshot':
            return CameraService.record_screen(
                duration, path=path, fps=fps,
                points_list=camera.line, box_mode=camera.box_mode
            )
        else:
            return CameraService.record_from_stream(
                camera.link, duration, path=path, fps=fps,
                points_list=camera.line, box_mode=camera.box_mode
            )


if __name__ == '__main__':
    filename = CameraService.record_screen(10)
    print(f"录制完成: {filename}")