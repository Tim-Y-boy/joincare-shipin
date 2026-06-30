"""
日志系统模块

两种日志分工:
  - logs/app.log       — 全部日志（启动、调度、任务、上传、异常）
  - logs/detection.log — 仅检测相关（YOLO 结果、上传决策、过滤原因）

便捷函数:
  - get_capture_id()               — 生成短追踪ID
  - log_detection(camera_code, ...) — 记录 YOLO 检测结果
  - log_upload(camera_code, ...)    — 记录上传结果
  - log_capture(camera_code, ...)   — 记录 RTSP 抓帧结果
  - log_schedule(event, ...)        — 记录调度事件
"""

import configparser
import logging
import os
import uuid
from logging.handlers import TimedRotatingFileHandler


# 日志格式
LOG_FORMAT = logging.Formatter(
    '[%(asctime)s] [%(levelname)s] [%(name)s] %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)

# 已初始化的 logger 缓存
_LOG_CACHE = {}

# 默认日志等级（可被 config.ini 覆盖）
_DEFAULT_CONSOLE_LEVEL = logging.INFO
_DEFAULT_FILE_LEVEL = logging.DEBUG


def _get_log_dir():
    """获取日志目录路径（基于当前文件位置推断项目根目录）"""
    logger_dir = os.path.dirname(os.path.abspath(__file__))  # app/utils/
    app_dir = os.path.dirname(logger_dir)                      # app/
    project_root = os.path.dirname(app_dir)                    # 项目根目录
    return os.path.join(project_root, 'logs')


def _read_log_config():
    """从 config.ini 读取日志等级配置，不存在或读取失败时使用默认值"""
    console_level = _DEFAULT_CONSOLE_LEVEL
    file_level = _DEFAULT_FILE_LEVEL

    log_dir = _get_log_dir()
    project_root = os.path.dirname(log_dir)
    config_path = os.path.join(project_root, 'config.ini')

    if os.path.exists(config_path):
        try:
            cp = configparser.ConfigParser()
            cp.read(config_path, encoding='utf-8')
            if cp.has_section('log'):
                if cp.has_option('log', 'console_level'):
                    val = cp.get('log', 'console_level').strip().upper()
                    console_level = getattr(logging, val, _DEFAULT_CONSOLE_LEVEL)
                if cp.has_option('log', 'file_level'):
                    val = cp.get('log', 'file_level').strip().upper()
                    file_level = getattr(logging, val, _DEFAULT_FILE_LEVEL)
        except Exception:
            pass  # 配置读取失败，使用默认值

    return console_level, file_level


class TimedSizeRotatingFileHandler(TimedRotatingFileHandler):
    """同时支持按时间和按大小轮转的日志处理器

    每日午夜轮转 + 单文件超过 max_bytes 时也轮转
    """

    def __init__(self, filename, when='midnight', interval=1, backupCount=30,
                 encoding=None, max_bytes=50 * 1024 * 1024):
        super().__init__(filename, when, interval, backupCount, encoding=encoding)
        self.max_bytes = max_bytes

    def shouldRollover(self, record):
        if super().shouldRollover(record):
            return True
        if self.stream is None:
            self.stream = self._open()
        if os.path.exists(self.baseFilename) and os.path.getsize(self.baseFilename) >= self.max_bytes:
            return True
        return False


def setup_logger(name, log_dir=None):
    """
    创建或获取带文件+控制台双输出的 logger

    Args:
        name: logger 名称（同时也是文件名，如 'app' -> logs/app.log）
        log_dir: 日志目录，默认为项目根目录下的 logs/

    Returns:
        logging.Logger 实例
    """
    if name in _LOG_CACHE:
        return _LOG_CACHE[name]

    if log_dir is None:
        log_dir = _get_log_dir()

    os.makedirs(log_dir, exist_ok=True)

    # 读取 config.ini 中的日志等级配置
    console_level, file_level = _read_log_config()

    logger = logging.getLogger(name)
    logger.setLevel(logging.DEBUG)
    logger.propagate = False  # 不向上传播，避免重复输出

    # 1) 控制台 handler（可配置级别，默认 INFO）
    console_handler = logging.StreamHandler()
    console_handler.setLevel(console_level)
    console_handler.setFormatter(LOG_FORMAT)
    logger.addHandler(console_handler)

    # 2) 文件 handler（可配置级别，默认 DEBUG，按天+按大小轮转，保留 30 天）
    file_path = os.path.join(log_dir, f'{name}.log')
    file_handler = TimedSizeRotatingFileHandler(
        file_path,
        when='midnight',
        interval=1,
        backupCount=30,
        encoding='utf-8',
        max_bytes=50 * 1024 * 1024  # 50MB
    )
    file_handler.setLevel(file_level)
    file_handler.setFormatter(LOG_FORMAT)
    logger.addHandler(file_handler)

    _LOG_CACHE[name] = logger
    return logger


def get_logger(name):
    """
    获取已创建的 logger，如果不存在则自动创建

    Args:
        name: logger 名称

    Returns:
        logging.Logger 实例
    """
    if name in _LOG_CACHE:
        return _LOG_CACHE[name]
    return setup_logger(name)


def get_capture_id():
    """生成短追踪ID，用于串联一次抓帧→检测→上传的完整链路"""
    return uuid.uuid4().hex[:8]


# ---------------------------------------------------------------------------
# 便捷结构化日志函数
# ---------------------------------------------------------------------------

def _get_app_logger():
    return get_logger('app')


def _get_detection_logger():
    return get_logger('detection')


def log_detection(camera_code, total_count, details=None, state_change=None,
                  decision=None, reason=None, capture_id=None,
                  low_conf_candidates=None, image_quality=None,
                  roi_mode=None, detect_classes=None, log_level=None):
    """
    记录 YOLO 检测结果

    同时写入 app.log 和 detection.log。

    Args:
        camera_code:       摄像头编号
        total_count:       检测到的总目标数
        details:           各类别详情 dict，如 {'人': 1, '车': 0}
        state_change:      状态变化描述，如 '0→1'
        decision:          决策结果，如 '上传' / '丢弃'
        reason:            决策原因，如 '目标不完整'
        capture_id:        追踪ID（可选）
        low_conf_candidates: 低置信度候选摘要字符串（可选）
        image_quality:     图像质量指标 dict（可选）
        roi_mode:          ROI模式（可选）
        detect_classes:    检测类别列表（可选）
        log_level:         日志级别覆盖（可选，默认自动判断）
    """
    # 构建结构化消息
    parts = [f'[{camera_code}]']

    if capture_id:
        parts.append(f'[{capture_id}]')

    parts.append(f'[检测] 目标数={total_count}')

    if details:
        detail_parts = []
        for cls_name, cnt in details.items():
            if isinstance(cnt, dict):
                extra = ', '.join(f'{k}={v}' for k, v in cnt.items())
                detail_parts.append(f'{cls_name}:{extra}')
            else:
                detail_parts.append(f'{cls_name}:{cnt}')
        parts.append(' | '.join(detail_parts))

    if state_change:
        parts.append(f'状态变化: {state_change}')
    if decision:
        parts.append(f'决策: {decision}')
    if reason:
        parts.append(f'原因={reason}')

    # 漏检诊断字段（count=0 时写入）
    if low_conf_candidates:
        parts.append(f'低置信度候选={low_conf_candidates}')
    if image_quality:
        iq_str = ', '.join(f'{k}={v}' for k, v in image_quality.items())
        parts.append(f'图像({iq_str})')
    if roi_mode:
        parts.append(f'ROI={roi_mode}')
    if detect_classes is not None:
        from app.services.yolo_service import YoloService
        cls_names = [YoloService.CLASS_NAMES.get(c, str(c)) for c in detect_classes]
        parts.append(f'类别={cls_names}')

    msg = ' '.join(parts)

    # 确定日志级别
    if log_level is not None:
        level = log_level
    elif decision == '丢弃-无目标' or (decision and '丢弃-状态未变' in decision):
        level = logging.DEBUG
    elif '上传' in (decision or '') or '录制' in (decision or ''):
        level = logging.INFO
    else:
        level = logging.INFO

    # 写入 detection 日志
    det_logger = _get_detection_logger()
    det_logger.log(level, msg)

    # 同时写入 app 日志
    _get_app_logger().log(level, msg)


def log_upload(camera_code, file_name, mode, success, file_id=None, reason=None, capture_id=None):
    """
    记录上传结果

    Args:
        camera_code: 摄像头编号
        file_name:   上传的文件名
        mode:        上传模式 ('Aily' / 'Bitable')
        success:     是否成功
        file_id:     飞书返回的 file_id
        reason:      失败原因
        capture_id:  追踪ID（可选）
    """
    status = '成功' if success else '失败'
    parts = [f'[{camera_code}]']

    if capture_id:
        parts.append(f'[{capture_id}]')

    parts.append(f'[上传] 文件={file_name} | 模式={mode} | 结果={status}')

    if file_id:
        parts.append(f'| file_id={file_id}')
    if reason:
        parts.append(f'| 原因={reason}')

    msg = ' '.join(parts)
    level = logging.INFO if success else logging.ERROR
    _get_app_logger().log(level, msg)


def log_capture(camera_code, success, file_name=None, reason=None, skipped=None,
                elapsed=None, capture_id=None):
    """
    记录 RTSP 抓帧结果

    Args:
        camera_code: 摄像头编号
        success:     是否成功
        file_name:   保存的文件名
        reason:      失败原因
        skipped:     跳过的帧数
        elapsed:     耗时（秒）
        capture_id:  追踪ID（可选）
    """
    status = '成功' if success else '失败'
    parts = [f'[{camera_code}]']

    if capture_id:
        parts.append(f'[{capture_id}]')

    parts.append(f'[抓帧] 结果={status}')

    if file_name:
        parts.append(f'| 文件={os.path.basename(file_name)}')
    if skipped is not None:
        parts.append(f'| 跳过帧={skipped}')
    if elapsed is not None:
        parts.append(f'| 耗时={elapsed:.1f}s')
    if reason:
        parts.append(f'| 原因={reason}')

    msg = ' '.join(parts)
    # 抓帧成功用 DEBUG，失败用 WARNING
    level = logging.DEBUG if success else logging.WARNING
    _get_app_logger().log(level, msg)


def log_schedule(event, job_id, detail=None):
    """
    记录调度事件

    Args:
        event:   事件类型描述，如 '任务崩溃' / '任务堆积' / '任务错过'
        job_id:  任务 ID
        detail:  额外详情
    """
    parts = [f'Job={job_id}']
    if detail:
        parts.append(detail)

    msg = ' | '.join(parts)
    level = logging.ERROR if event in ('任务崩溃', '任务堆积') else logging.WARNING
    _get_app_logger().log(level, f'[调度] {event}: {msg}')
