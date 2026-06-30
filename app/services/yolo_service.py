import numpy as np
import cv2
import threading
import warnings
import os
from ultralytics import YOLO

# 忽略 torch.cuda.amp.autocast 的 FutureWarning
warnings.filterwarnings("ignore", category=FutureWarning, message=".*torch.cuda.amp.autocast.*")

# 全局模型实例
_MODEL = None
_MODEL_LOCK = threading.Lock()

def get_model():
    global _MODEL
    if _MODEL is None:
        with _MODEL_LOCK:
            if _MODEL is None:
                # 获取当前文件所在目录
                current_dir = os.path.dirname(os.path.abspath(__file__))
                # 构建模型文件的绝对路径（相对于项目根目录）
                project_root = os.path.dirname(os.path.dirname(current_dir))
                model_path = os.path.join(project_root, 'yolo26n.pt')
                _MODEL = YOLO(model_path)
    return _MODEL

class YoloService:

    # 类别索引到中文名的映射
    CLASS_NAMES = {0: '人', 2: '车', 7: '卡车'}

    @staticmethod
    def identify(images, classes):
        """返回匹配 classes 的目标数量（向后兼容，使用标准 0.25 阈值）"""
        detail = YoloService.identify_detail(images, classes, conf_threshold=0.25)
        return detail['total']

    @staticmethod
    def identify_detail(images, classes, conf_threshold=0.1):
        """
        返回详细的检测结果，包含每个目标的边界框和置信度。

        一次推理、两种用途：
        - conf >= 0.25 → 计入有效目标（items），参与决策
        - 0.1 <= conf < 0.25 → 低置信度候选（low_conf_items），仅记录日志

        Args:
            images:         图片路径或 numpy array
            classes:        要检测的类别索引列表，如 [0, 2]
            conf_threshold: 模型推理置信度阈值，默认 0.1

        Returns:
            dict: {
                'total': int,                     # 有效目标总数（conf >= 0.25）
                'details': {                      # 各类别有效目标详情
                    '人': {
                        'count': int,
                        'items': [
                            {'conf': 0.92, 'bbox': [x1,y1,x2,y2], 'height_ratio': 0.35},
                            ...
                        ]
                    },
                    ...
                },
                'low_conf_items': [               # 低置信度候选（0.1 <= conf < 0.25）
                    {'conf': 0.18, 'class_name': '人', 'bbox': [...], 'height_ratio': 0.22},
                    ...
                ]
            }
        """
        model = get_model()

        # 用低阈值推理，然后在 Python 侧双重过滤
        results = model(images, verbose=False, conf=conf_threshold)

        detail = {'total': 0, 'details': {}, 'low_conf_items': []}

        if not results:
            return detail

        r = results[0]
        if r.boxes is None:
            return detail

        detected_classes = r.boxes.cls.cpu().numpy()
        confidences = r.boxes.conf.cpu().numpy()
        boxes = r.boxes.xyxy.cpu().numpy()  # [x1, y1, x2, y2]

        # 图像高度（用于计算 height_ratio，判断遮挡程度）
        img_height = r.orig_shape[0] if hasattr(r, 'orig_shape') else 1

        EFFECTIVE_CONF = 0.25  # 有效目标阈值

        for i, cls_id_raw in enumerate(detected_classes):
            cls_id = int(cls_id_raw)

            # 过滤：只保留感兴趣的类别
            if classes is not None and len(classes) > 0:
                if cls_id not in classes:
                    continue

            cls_name = YoloService.CLASS_NAMES.get(cls_id, str(cls_id))
            conf = float(confidences[i])
            bbox = boxes[i].tolist()
            height_ratio = (bbox[3] - bbox[1]) / img_height if img_height > 0 else 0

            item_data = {
                'conf': round(conf, 4),
                'bbox': [round(v, 1) for v in bbox],
                'height_ratio': round(height_ratio, 4)
            }

            if conf >= EFFECTIVE_CONF:
                # 有效目标
                if cls_name not in detail['details']:
                    detail['details'][cls_name] = {'count': 0, 'items': []}

                detail['details'][cls_name]['count'] += 1
                detail['details'][cls_name]['items'].append(item_data)
                detail['total'] += 1
            else:
                # 低置信度候选（0.1 <= conf < 0.25）
                detail['low_conf_items'].append({
                    'conf': round(conf, 4),
                    'class_name': cls_name,
                    'bbox': [round(v, 1) for v in bbox],
                    'height_ratio': round(height_ratio, 4)
                })

        return detail


if __name__ == '__main__':
    count = YoloService.identify(r"C:\surveillance\shipin\screenshot\20260408-142322.jpg", [0])
    print(f"检测到的目标数量: {count}")