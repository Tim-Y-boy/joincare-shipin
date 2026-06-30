import unittest
from unittest.mock import MagicMock, patch
import sys
import os

sys.path.append(os.getcwd())

from app.models.camera import Camera
from app.core.scheduler import SchedulerManager
from app.services.feishu_service import FeishuService
from app.services.camera_service import CameraService
from app.services.yolo_service import YoloService
from app.core.task_handler import TaskHandler

class TestRefactor(unittest.TestCase):
    def setUp(self):
        self.camera = Camera(
            code="CAM001",
            link="rtsp://test",
            frequency=10,
            count=1,
            key_frames="关闭", # 测试普通任务
            classes=[0],
            line=[]
        )
        self.camera.start_time = "00:00"
        self.camera.end_time = 24
        
        self.key_frame_camera = Camera(
            code="CAM002",
            link="rtsp://test2",
            frequency=10,
            count=1,
            key_frames="开启", # 测试关键帧任务
            classes=[0],
            line=[]
        )
        self.key_frame_camera.start_time = "00:00"
        self.key_frame_camera.end_time = 24

    @patch('app.services.feishu_service.FeishuService.batch_get_cameras')
    @patch('app.core.scheduler.BlockingScheduler')
    def test_scheduler_add_jobs(self, mock_scheduler_cls, mock_get_cameras):
        # Mock 返回摄像头
        mock_get_cameras.return_value = [self.camera, self.key_frame_camera]
        
        mock_scheduler_instance = mock_scheduler_cls.return_value
        
        manager = SchedulerManager()
        manager.add_camera_tasks(mock_get_cameras.return_value)
        
        # 验证是否添加了两个任务
        self.assertEqual(mock_scheduler_instance.add_job.call_count, 2)
        
        # 验证第一个任务 (Interval)
        # add_job(func, trigger, ...)
        call_args1 = mock_scheduler_instance.add_job.call_args_list[0]
        self.assertEqual(call_args1[0][0], TaskHandler.screenshot_task)
        self.assertEqual(call_args1[0][1], 'interval')
        
        # 验证第二个任务 (Date/Loop)
        call_args2 = mock_scheduler_instance.add_job.call_args_list[1]
        self.assertEqual(call_args2[0][0], TaskHandler.key_frame_task)
        self.assertEqual(call_args2[0][1], 'date')

    @patch('app.services.camera_service.CameraService.capture_fullscreen')
    @patch('app.services.feishu_service.FeishuService.get_tenant_token')
    @patch('app.services.feishu_service.FeishuService.upload_media')
    @patch('app.services.feishu_service.FeishuService.create_record')
    def test_screenshot_task(self, mock_create, mock_upload, mock_token, mock_capture):
        # Mock Config using PropertyMock
        with patch('app.config.Config.capture_source', new_callable=unittest.mock.PropertyMock) as mock_source, \
             patch('app.config.Config.use_aily', new_callable=unittest.mock.PropertyMock) as mock_use_aily, \
             patch('app.config.Config.save_path', new_callable=unittest.mock.PropertyMock) as mock_path:
            
            mock_source.return_value = 'screenshot'
            mock_use_aily.return_value = False
            mock_path.return_value = './test'
            
            mock_capture.return_value = "test.jpg"
            mock_token.return_value = "fake_token"
            mock_upload.return_value = "file_token"
            mock_create.return_value = "record_id"
            
            # 模拟文件存在
            with patch('os.path.exists', return_value=True), \
                 patch('os.remove') as mock_remove:
                
                TaskHandler.screenshot_task(self.camera)
                
                # 验证流程
                mock_capture.assert_called()
                mock_token.assert_called()
                mock_upload.assert_called()
                mock_create.assert_called()
                mock_remove.assert_called_with("test.jpg")

if __name__ == '__main__':
    unittest.main()
