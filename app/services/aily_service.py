import os
import requests
import json
from requests_toolbelt import MultipartEncoder
from app.utils.logger import get_logger

logger = get_logger('app')

class AilyService:
    @staticmethod
    def upload_file(token, filename):
        url = "https://open.feishu.cn/open-apis/aily/v1/files"
        payload = {}
        headers = {
            'Authorization': f'Bearer {token}'
        }

        if not os.path.exists(filename):
            logger.error(f'File not found: {filename}')
            return None

        try:
            with open(filename, 'rb') as file_obj:
                files = [
                    ('file', (os.path.basename(filename), file_obj, 'image/jpeg'))
                ]
                response = requests.request("POST", url, headers=headers, data=payload, files=files, timeout=30)

            if response.status_code == 200:
                result = response.json()
                if result.get('code') == 0:
                    file_id = result['data']['files'][0]['id']
                    logger.debug(f'Aily Upload Success: {file_id}')
                    return file_id
                else:
                    logger.error(f'Aily Upload Error: {result}')
            else:
                logger.error(f'Aily Upload HTTP Error: {response.status_code} {response.text}')
        except Exception as e:
            logger.error(f'Aily Upload Exception: {e}')
            
        return None

    @staticmethod
    def run_skill(app, skill, file_tokens, check_point, token, 
                 base_token=None, camera_table=None, rule_table=None, record_table=None, 
                 app_id=None, app_secret=None):
        # 兼容单个 token 或 list
        if not isinstance(file_tokens, list):
            file_tokens = [file_tokens]
            
        url = f"https://open.feishu.cn/open-apis/aily/v1/apps/{app}/skills/{skill}/start"

        input_data = {
            "check_point": check_point,
        }
        
        # 添加额外参数
        if base_token:
            input_data["base_token"] = base_token
        if camera_table:
            input_data["camera_table"] = camera_table
        if rule_table:
            input_data["rule_table"] = rule_table
        if record_table:
            input_data["record_table"] = record_table
        if app_id:
            input_data["app_id"] = app_id
        if app_secret:
            input_data["app_secret"] = app_secret

        payload = json.dumps({
            "global_variable": {
                "files": file_tokens
            },
            "input": json.dumps(input_data),
        })
        headers = {
            'Content-Type': 'application/json',
            'Authorization': f'Bearer {token}',
        }

        try:
            # Fire-and-Forget: 设置2秒超时，不校验返回结果，直接结束
            requests.request("POST", url, headers=headers, data=payload, timeout=2)
        except Exception:
            # 忽略超时和其他异常
            pass
        return True
