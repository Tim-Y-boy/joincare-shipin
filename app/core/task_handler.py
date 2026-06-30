import logging
import os
import cv2
import datetime
from app.config import config
from app.services.camera_service import CameraService
from app.services.feishu_service import FeishuService
from app.services.aily_service import AilyService
from app.services.yolo_service import YoloService
from app.utils.image_utils import draw_lines
from app.utils.shutdown import is_shutdown, shutdown_wait
from app.utils.logger import get_logger, log_detection, log_upload, get_capture_id

# 模块 logger
logger = get_logger('app')

class TaskHandler:

    # 关键帧任务运行计数器（用于优雅关闭时等待任务结束）
    _running_tasks = 0

    # 每个摄像头最后一次记录的目标数（用于状态去重，避免连续无变化时刷日志）
    _last_logged_count = {}

    @staticmethod
    def _parse_hhmm(time_str):
        norm = str(time_str).strip()
        if not norm:
            return None, None
        parts = norm.split(":") if ":" in norm else [norm]
        try:
            h = int(parts[0])
        except Exception:
            return None, None
        m = 0
        if len(parts) > 1:
            try:
                m = int(parts[1])
            except Exception:
                m = 0
        if not (0 <= h <= 24) or not (0 <= m < 60):
            return None, None
        return h, m

    @staticmethod
    def _parse_duration_hours(val):
        if isinstance(val, (int, float)):
            num = float(val)
        else:
            s = str(val).strip()
            if not s:
                return None
            try:
                num = float(s)
            except Exception:
                return None
        return num if num > 0 else None

    @classmethod
    def is_work_time(cls, start_time, duration_hours):
        if start_time is None or duration_hours is None:
            # print(f"[{get_timestamp()}] 警告：缺少开始时间或工作时长，默认为非工作时间")
            return False

        now = datetime.datetime.now()
        current_time = now.time()

        try:
            start_h, start_m = cls._parse_hhmm(start_time)
            dur = cls._parse_duration_hours(duration_hours)

            if start_h is None or start_m is None or dur is None or dur <= 0:
                return False
            if dur == 24:
                return True
            if dur > 24:
                return False

            start_dt = datetime.datetime.combine(now.date(), datetime.time(hour=start_h, minute=start_m))
            end_dt = start_dt + datetime.timedelta(hours=dur)
            start_time_today = start_dt.time()
            end_time_today = end_dt.time()

            if start_time_today <= end_time_today:
                in_range = start_time_today <= current_time <= end_time_today
            else:
                in_range = current_time >= start_time_today or current_time <= end_time_today

            return in_range
        except Exception:
            return False

    @classmethod
    def _upload_media_to_bitable(cls, file_path, inspection_point_record_id, media_type='bitable_image'):
        """完整的上传流程：上传素材 -> 查找字段 -> 创建记录"""
        token = FeishuService.get_tenant_token(config.aily_app_id, config.aily_app_secret)
        if not token:
            return False

        # 1. 上传素材
        file_token = FeishuService.upload_media(file_path, media_type, config.base_token, token)
        if not file_token:
            return False

        # 2. 查找附件字段 (简化逻辑：先尝试获取，获取不到就用默认名)
        fields_meta = FeishuService.get_table_fields(config.base_token, config.record_table_id, token)
        actual_field_name = "照片"
        if fields_meta:
            for field in fields_meta:
                if field.get('type') == 17: # 附件
                    actual_field_name = field.get('field_name')
                    break
        
        # 3. 创建记录
        payload_fields = {
            actual_field_name: [{"file_token": file_token}]
        }
        if inspection_point_record_id:
            payload_fields["巡检点位"] = [inspection_point_record_id]

        record_id = FeishuService.create_record(config.base_token, config.record_table_id, payload_fields, token)
        return record_id is not None

    @classmethod
    def _upload_image_to_bitable(cls, file_path, inspection_point_record_id):
        """上传图片到多维表格"""
        return cls._upload_media_to_bitable(file_path, inspection_point_record_id, 'bitable_image')

    @classmethod
    def _upload_video_to_bitable(cls, file_path, inspection_point_record_id):
        """上传视频到多维表格"""
        return cls._upload_media_to_bitable(file_path, inspection_point_record_id, 'bitable_image')

    @classmethod
    def screenshot_task(cls, camera):
        """普通定时截图任务"""
        # 检查工作时间
        if not cls.is_work_time(camera.start_time, camera.end_time):
            return

        logger.info(f'执行摄像头 {camera.code} 截图任务')

        filenames = []
        capture_source = config.capture_source

        # 批量截图
        for i in range(camera.count):
            if capture_source == 'screenshot':
                file_name = CameraService.capture_fullscreen()
            else:
                file_name = CameraService.capture_from_stream(camera.link, config.save_path)

            if file_name:
                # 绘制检测点位
                draw_lines(file_name, camera.line, mode=camera.box_mode)
                filenames.append(file_name)

            if camera.count > 1:
                shutdown_wait(camera.frequency / camera.count)

        if not filenames:
            return

        # 处理截图
        token = FeishuService.get_tenant_token(config.aily_app_id, config.aily_app_secret)

        if config.use_aily:
            aily_tokens = []
            for fname in filenames:
                fid = AilyService.upload_file(token, fname)
                if fid:
                    aily_tokens.append(fid)
                    log_upload(camera.code, os.path.basename(fname), 'Aily', True, file_id=fid)
                    if os.path.exists(fname):
                        os.remove(fname)
                else:
                    log_upload(camera.code, os.path.basename(fname), 'Aily', False, reason='上传失败')

            if aily_tokens:
                logger.info(f'Aily 触发技能: {camera.code}')
                AilyService.run_skill(
                    config.aily_app_key,
                    config.aily_skill_id,
                    aily_tokens,
                    camera.code,
                    token,
                    base_token=config.base_token,
                    camera_table=config.camera_table_id,
                    rule_table=config.rule_table_id,
                    record_table=config.record_table_id,
                    app_id=config.aily_app_id,
                    app_secret=config.aily_app_secret
                )
        else:
            for fname in filenames:
                success = cls._upload_image_to_bitable(fname, camera.record_id)
                log_upload(camera.code, os.path.basename(fname), 'Bitable', success)
                if success and os.path.exists(fname):
                    os.remove(fname)

    @classmethod
    def _compute_image_quality(cls, file_path):
        """计算图像质量指标（亮度、对比度、清晰度），用于漏检诊断"""
        try:
            img = cv2.imread(file_path, cv2.IMREAD_GRAYSCALE)
            if img is None:
                return None
            brightness = round(float(cv2.mean(img)[0]), 1)
            _, stddev = cv2.meanStdDev(img)
            contrast = round(float(stddev[0][0]), 1)
            sharpness = round(float(cv2.Laplacian(img, cv2.CV_64F).var()), 1)
            return {'亮度': brightness, '对比度': contrast, '清晰度': sharpness}
        except Exception:
            return None

    @classmethod
    def _format_low_conf_candidates(cls, low_conf_items):
        """将低置信度候选格式化为日志摘要字符串"""
        if not low_conf_items:
            return None
        parts = []
        for item in low_conf_items:
            parts.append(
                f'conf={item["conf"]},{item["class_name"]},h={item["height_ratio"]:.2f}'
            )
        return f'{len(low_conf_items)}({"; ".join(parts)})'

    @classmethod
    def key_frame_task(cls, camera):
        """关键帧检测任务 (长期运行)"""
        logger.info(f'启动关键帧检测任务: {camera.code}')
        capture_source = config.capture_source
        cls._running_tasks += 1

        try:
            while not is_shutdown():
                try:
                    # 检查工作时间
                    if not cls.is_work_time(camera.start_time, camera.end_time):
                        shutdown_wait(60)  # 非工作时间休眠久一点
                        continue

                    # 生成追踪ID（串联抓帧→检测→上传全链路）
                    capture_id = get_capture_id()

                    # 抓帧
                    if is_shutdown():
                        break
                    if capture_source == 'screenshot':
                        file_name = CameraService.capture_fullscreen()
                    else:
                        file_name = CameraService.capture_from_stream(camera.link, config.save_path)

                    if not file_name:
                        shutdown_wait(3)
                        continue

                    # 先应用框选模式，再进行 YOLO 检测
                    if camera.line and camera.box_mode:
                        draw_lines(file_name, camera.line, mode=camera.box_mode)

                    # 计算图像质量指标（DEBUG 用，count=0 时输出）
                    image_quality = cls._compute_image_quality(file_name)

                    # 识别（低阈值推理，Python 侧双重过滤）
                    detail = YoloService.identify_detail(file_name, camera.classes, conf_threshold=0.1)
                    count = detail['total']
                    low_conf_items = detail.get('low_conf_items', [])

                    # 构建详情摘要（用于日志）
                    detail_summary = {}
                    for cls_name, cls_data in detail['details'].items():
                        detail_summary[cls_name] = cls_data['count']
                        # 记录每个目标的边界框比例信息，辅助排查遮挡问题
                        for item in cls_data['items']:
                            if item['height_ratio'] < 0.25:
                                logger.debug(
                                    f'[{camera.code}] [{capture_id}] '
                                    f'{cls_name}目标高度仅占图像 {item["height_ratio"]:.1%}（可能被遮挡）'
                                    f' bbox={item["bbox"]} conf={item["conf"]}'
                                )

                    # 状态去重
                    last_logged = cls._last_logged_count.get(camera.code, -1)
                    count_changed = (count != last_logged)
                    is_upload_decision = (count != camera.frames_count and count != 0)

                    if count == 0 and not count_changed:
                        # 连续无目标 → 完全静默，仅清理文件
                        if os.path.exists(file_name):
                            os.remove(file_name)
                    elif count == 0 and count_changed:
                        # 有人→无人 → INFO with 诊断信息
                        cls._last_logged_count[camera.code] = count
                        state_change = f'{camera.frames_count}→{count}'
                        low_conf_str = cls._format_low_conf_candidates(low_conf_items)
                        roi_mode = camera.box_mode if camera.box_mode else '未启用'
                        log_detection(camera.code, 0,
                                      state_change=state_change, decision='丢弃-无目标',
                                      capture_id=capture_id,
                                      low_conf_candidates=low_conf_str,
                                      image_quality=image_quality,
                                      roi_mode=roi_mode,
                                      detect_classes=camera.classes,
                                      log_level=logging.INFO)
                        if os.path.exists(file_name):
                            os.remove(file_name)
                    elif count > 0 and not count_changed:
                        # 无变化但 count > 0 → DEBUG（"状态未变"）
                        log_detection(camera.code, count, detail_summary,
                                      state_change='无变化', decision='丢弃-状态未变',
                                      capture_id=capture_id,
                                      log_level=logging.DEBUG)
                        if os.path.exists(file_name):
                            os.remove(file_name)
                    elif count > 0 and count_changed:
                        # 状态变化 → 始终记录
                        cls._last_logged_count[camera.code] = count
                        state_change = f'{camera.frames_count}→{count}' if count != camera.frames_count else None

                        if is_upload_decision:
                            # 有目标且需要上传
                            roi_mode = camera.box_mode if camera.box_mode else '未启用'
                            log_detection(camera.code, count, detail_summary,
                                          state_change=state_change, decision='上传',
                                          capture_id=capture_id,
                                          detect_classes=camera.classes,
                                          log_level=logging.INFO)
                            # 图片已经框选过了，不需要再次调用 draw_lines
                            token = FeishuService.get_tenant_token(config.aily_app_id, config.aily_app_secret)

                            if config.use_aily:
                                fid = AilyService.upload_file(token, file_name)
                                camera.frames_count = count
                                if fid:
                                    log_upload(camera.code, os.path.basename(file_name), 'Aily', True,
                                               file_id=fid, capture_id=capture_id)
                                    AilyService.run_skill(
                                        config.aily_app_key,
                                        config.aily_skill_id,
                                        [fid],
                                        camera.code,
                                        token,
                                        base_token=config.base_token,
                                        camera_table=config.camera_table_id,
                                        rule_table=config.rule_table_id,
                                        record_table=config.record_table_id,
                                        app_id=config.aily_app_id,
                                        app_secret=config.aily_app_secret
                                    )
                                    if os.path.exists(file_name):
                                        os.remove(file_name)
                                else:
                                    log_upload(camera.code, os.path.basename(file_name), 'Aily', False,
                                               reason='上传失败', capture_id=capture_id)
                            else:
                                camera.frames_count = count
                                success = cls._upload_image_to_bitable(file_name, camera.record_id)
                                log_upload(camera.code, os.path.basename(file_name), 'Bitable', success,
                                           capture_id=capture_id)
                                if success and os.path.exists(file_name):
                                    os.remove(file_name)
                        else:
                            # count > 0 但与上次上传的 count 相同 → 状态变化但无需上传
                            log_detection(camera.code, count, detail_summary,
                                          state_change=state_change, decision='丢弃-状态未变',
                                          capture_id=capture_id,
                                          log_level=logging.INFO)
                            if os.path.exists(file_name):
                                os.remove(file_name)

                    if count == 0:
                        camera.frames_count = 0

                    shutdown_wait(3)

                except Exception as e:
                    logger.error(f'关键帧任务异常: {camera.code} - {e}', exc_info=True)
                    shutdown_wait(3)
        finally:
            cls._running_tasks -= 1
            logger.info(f'关键帧检测任务已退出: {camera.code}')

    @classmethod
    def video_task(cls, camera):
        """定时视频录制任务"""
        # 检查工作时间
        if not cls.is_work_time(camera.start_time, camera.end_time):
            return

        logger.info(f'执行摄像头 {camera.code} 视频录制任务')

        # 录制视频，使用 frequency 字段作为时长
        duration = camera.frequency if camera.frequency and camera.frequency > 0 else 10
        file_name = CameraService.record_video(camera, duration)

        if not file_name:
            return

        # 处理视频
        token = FeishuService.get_tenant_token(config.aily_app_id, config.aily_app_secret)

        if config.use_aily:
            fid = AilyService.upload_file(token, file_name)
            if fid:
                log_upload(camera.code, os.path.basename(file_name), 'Aily', True, file_id=fid)
                logger.info(f'Aily 触发技能: {camera.code}')
                AilyService.run_skill(
                    config.aily_app_key,
                    config.aily_skill_id,
                    [fid],
                    camera.code,
                    token,
                    base_token=config.base_token,
                    camera_table=config.camera_table_id,
                    rule_table=config.rule_table_id,
                    record_table=config.record_table_id,
                    app_id=config.aily_app_id,
                    app_secret=config.aily_app_secret
                )
                if os.path.exists(file_name):
                    os.remove(file_name)
            else:
                log_upload(camera.code, os.path.basename(file_name), 'Aily', False, reason='上传失败')
        else:
            logger.info(f'上传视频到多维表格: {camera.code}')
            success = cls._upload_video_to_bitable(file_name, camera.record_id)
            log_upload(camera.code, os.path.basename(file_name), 'Bitable', success)
            if success and os.path.exists(file_name):
                os.remove(file_name)

    @classmethod
    def key_frame_video_task(cls, camera):
        """关键帧触发录制视频任务 (长期运行)"""
        logger.info(f'启动关键帧触发视频录制任务: {camera.code}')
        capture_source = config.capture_source
        cls._running_tasks += 1

        try:
            while not is_shutdown():
                try:
                    # 检查工作时间
                    if not cls.is_work_time(camera.start_time, camera.end_time):
                        shutdown_wait(60)
                        continue

                    # 生成追踪ID
                    capture_id = get_capture_id()

                    # 先抓一帧进行检测
                    if is_shutdown():
                        break
                    if capture_source == 'screenshot':
                        file_name = CameraService.capture_fullscreen()
                    else:
                        file_name = CameraService.capture_from_stream(camera.link, config.save_path)

                    if not file_name:
                        shutdown_wait(3)
                        continue

                    # 先应用框选模式，再进行 YOLO 检测
                    if camera.line and camera.box_mode:
                        draw_lines(file_name, camera.line, mode=camera.box_mode)

                    # 计算图像质量指标
                    image_quality = cls._compute_image_quality(file_name)

                    # 识别（低阈值推理，Python 侧双重过滤）
                    detail = YoloService.identify_detail(file_name, camera.classes, conf_threshold=0.1)
                    count = detail['total']
                    low_conf_items = detail.get('low_conf_items', [])

                    # 构建详情摘要
                    detail_summary = {}
                    for cls_name, cls_data in detail['details'].items():
                        detail_summary[cls_name] = cls_data['count']

                    # 删除检测用的图片
                    if os.path.exists(file_name):
                        os.remove(file_name)

                    # 状态去重
                    last_logged = cls._last_logged_count.get(camera.code, -1)
                    count_changed = (count != last_logged)
                    is_record_decision = (count != camera.frames_count and count != 0)

                    if count == 0 and not count_changed:
                        # 连续无目标 → 完全静默
                        pass
                    elif count == 0 and count_changed:
                        # 有人→无人 → INFO with 诊断信息
                        cls._last_logged_count[camera.code] = count
                        state_change = f'{camera.frames_count}→{count}'
                        low_conf_str = cls._format_low_conf_candidates(low_conf_items)
                        roi_mode = camera.box_mode if camera.box_mode else '未启用'
                        log_detection(camera.code, 0,
                                      state_change=state_change, decision='丢弃-无目标',
                                      capture_id=capture_id,
                                      low_conf_candidates=low_conf_str,
                                      image_quality=image_quality,
                                      roi_mode=roi_mode,
                                      detect_classes=camera.classes,
                                      log_level=logging.INFO)
                    elif count > 0 and not count_changed:
                        # 无变化但 count > 0 → DEBUG
                        log_detection(camera.code, count, detail_summary,
                                      state_change='无变化', decision='丢弃-状态未变',
                                      capture_id=capture_id,
                                      log_level=logging.DEBUG)
                    elif count > 0 and count_changed:
                        # 状态变化
                        cls._last_logged_count[camera.code] = count
                        state_change = f'{camera.frames_count}→{count}' if count != camera.frames_count else None

                        if is_record_decision:
                            # 有目标且需要录制视频
                            log_detection(camera.code, count, detail_summary,
                                          state_change=state_change, decision='录制视频',
                                          capture_id=capture_id,
                                          detect_classes=camera.classes,
                                          log_level=logging.INFO)
                            camera.frames_count = count

                            # 录制视频，使用 frequency 字段作为时长
                            duration = camera.frequency if camera.frequency and camera.frequency > 0 else 10
                            video_file = CameraService.record_video(camera, duration)

                            if video_file:
                                token = FeishuService.get_tenant_token(config.aily_app_id, config.aily_app_secret)

                                if config.use_aily:
                                    fid = AilyService.upload_file(token, video_file)
                                    if fid:
                                        log_upload(camera.code, os.path.basename(video_file), 'Aily', True,
                                                   file_id=fid, capture_id=capture_id)
                                        AilyService.run_skill(
                                            config.aily_app_key,
                                            config.aily_skill_id,
                                            [fid],
                                            camera.code,
                                            token,
                                            base_token=config.base_token,
                                            camera_table=config.camera_table_id,
                                            rule_table=config.rule_table_id,
                                            record_table=config.record_table_id,
                                            app_id=config.aily_app_id,
                                            app_secret=config.aily_app_secret
                                        )
                                        if os.path.exists(video_file):
                                            os.remove(video_file)
                                    else:
                                        log_upload(camera.code, os.path.basename(video_file), 'Aily', False,
                                                   reason='上传失败', capture_id=capture_id)
                                else:
                                    success = cls._upload_video_to_bitable(video_file, camera.record_id)
                                    log_upload(camera.code, os.path.basename(video_file), 'Bitable', success,
                                               capture_id=capture_id)
                                    if success and os.path.exists(video_file):
                                        os.remove(video_file)
                            else:
                                logger.warning(f'视频录制失败: {camera.code}')
                        else:
                            # 状态变化但无需录制
                            log_detection(camera.code, count, detail_summary,
                                          state_change=state_change, decision='丢弃-状态未变',
                                          capture_id=capture_id,
                                          log_level=logging.INFO)

                    if count == 0:
                        camera.frames_count = 0

                    shutdown_wait(3)

                except Exception as e:
                    logger.error(f'关键帧视频任务异常: {camera.code} - {e}', exc_info=True)
                    shutdown_wait(3)
        finally:
            cls._running_tasks -= 1
            logger.info(f'关键帧视频任务已退出: {camera.code}')
