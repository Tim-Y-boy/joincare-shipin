"""
全局优雅关闭机制

用法:
    from app.utils.shutdown import is_shutdown, request_shutdown, shutdown_wait

    # 替代 while True:
    while not is_shutdown():
        ...

    # 替代 time.sleep(n):
    shutdown_wait(n)  # 可被关闭信号提前唤醒
"""

import threading

_SHUTDOWN_EVENT = threading.Event()


def is_shutdown() -> bool:
    """检查是否已请求关闭"""
    return _SHUTDOWN_EVENT.is_set()


def request_shutdown():
    """请求关闭所有任务"""
    _SHUTDOWN_EVENT.set()


def shutdown_wait(seconds: float):
    """替代 time.sleep，可被关闭信号提前唤醒"""
    _SHUTDOWN_EVENT.wait(timeout=seconds)
