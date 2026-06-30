from app.services.camera_service import CameraService


if __name__ == '__main__':
    CameraService.capture_from_stream("rtsp://admin:abcd2468@192.168.4.202:554/Streaming/Channels/101", "./")
