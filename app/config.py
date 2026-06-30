import configparser
import os
import sys
from app.utils.logger import get_logger

logger = get_logger('app')

class Config:
    _instance = None
    _config = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(Config, cls).__new__(cls)
            cls._instance._load_config()
        return cls._instance

    def _load_config(self):
        self._config = configparser.ConfigParser()
        
        # 1. 解析命令行参数获取配置文件路径
        import argparse
        # 使用 add_help=False 防止这里拦截 -h/--help，交给主程序处理（如果有）
        parser = argparse.ArgumentParser(add_help=False)
        parser.add_argument('-c', '--config', help='Path to config.ini')
        # parse_known_args 允许有其他未定义的参数
        args, _ = parser.parse_known_args()

        loaded_path = None

        # 优先级1：命令行指定路径
        if args.config:
            if os.path.exists(args.config):
                self._config.read(args.config, encoding='utf-8')
                loaded_path = args.config
            else:
                logger.warning(f'指定的配置文件不存在: {args.config}')

        # 优先级2：当前执行目录下的 config.ini
        if not loaded_path:
            cwd_config = os.path.join(os.getcwd(), 'config.ini')
            if os.path.exists(cwd_config):
                self._config.read(cwd_config, encoding='utf-8')
                loaded_path = cwd_config
        
        # 优先级3：项目根目录下的 config.ini
        if not loaded_path:
            project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
            root_config = os.path.join(project_root, 'config.ini')
            if os.path.exists(root_config):
                self._config.read(root_config, encoding='utf-8')
                loaded_path = root_config

        # 优先级4：可执行文件所在目录（针对打包后的场景）
        if not loaded_path:
            # sys.executable 在打包后是可执行文件路径，在脚本运行是 python 解释器路径
            # 我们取其目录
            exe_dir = os.path.dirname(sys.executable)
            exe_config = os.path.join(exe_dir, 'config.ini')
            if os.path.exists(exe_config):
                self._config.read(exe_config, encoding='utf-8')
                loaded_path = exe_config

        if loaded_path:
            logger.info(f'Loaded config from: {loaded_path}')
            self._load_dynamic_tables()
        else:
            logger.warning('No config.ini found! Please provide a config file.')
            # 添加默认配置
            if 'app' not in self._config:
                self._config['app'] = {}
            if 'path' not in self._config['app']:
                self._config['app']['path'] = './screenshot/'

    def _load_dynamic_tables(self):
        """动态加载 camera_table_id 和 record_table_id"""
        try:
            from app.services.feishu_service import FeishuService
            
            app_id = self.aily_app_id
            app_secret = self.aily_app_secret
            base_token = self.base_token

            if not (app_id and app_secret and base_token):
                logger.warning('缺少 app_id, app_secret 或 base_token，无法动态加载表ID')
                return

            tables = FeishuService.get_tables(app_id, app_secret, base_token)
            
            self._camera_table_id = None
            self._record_table_id = None
            self._rule_table_id = None
            
            for table in tables:
                if table['name'] == '巡检点位':
                    self._camera_table_id = table['table_id']
                elif table['name'] == '巡检记录':
                    self._record_table_id = table['table_id']
                elif table['name'] == '巡检规则':
                    self._rule_table_id = table['table_id']
            
            if not self._camera_table_id:
                logger.warning("未找到 '巡检点位' 数据表")
            if not self._record_table_id:
                logger.warning("未找到 '巡检记录' 数据表")
            if not self._rule_table_id:
                logger.warning("未找到 '巡检规则' 数据表")

        except Exception as e:
            logger.error(f'动态加载表ID失败: {e}')

    @property
    def aily_app_id(self):
        return self._config.get('aily', 'app_id')

    @property
    def aily_app_secret(self):
        return self._config.get('aily', 'app_secret')

    @property
    def base_token(self):
        return self._config.get('base', 'token')

    @property
    def camera_table_id(self):
        if hasattr(self, '_camera_table_id') and self._camera_table_id:
            return self._camera_table_id
        return self._config.get('base', 'camera_table_id', fallback=None)

    @property
    def record_table_id(self):
        if hasattr(self, '_record_table_id') and self._record_table_id:
            return self._record_table_id
        return self._config.get('base', 'record_table_id', fallback=None)

    @property
    def rule_table_id(self):
        if hasattr(self, '_rule_table_id') and self._rule_table_id:
            return self._rule_table_id
        return self._config.get('base', 'rule_table_id', fallback=None)

    @property
    def aily_app_key(self):
        return self._config.get('aily', 'app')

    @property
    def aily_skill_id(self):
        return self._config.get('aily', 'skill')

    @property
    def save_path(self):
        return self._config.get('app', 'path')

    @property
    def use_aily(self):
        return self._config.getboolean('aily', 'use_aily', fallback=True)

    @property
    def capture_source(self):
        value = self._config.get('app', 'capture_source', fallback='camera').strip().lower()
        return value if value in ('camera', 'screenshot') else 'camera'

# 全局配置实例
config = Config()
