"""
GeminiQuotaHUD - 配置管理器
负责读写 config.json，初始化默认配置及生成唯一 local_token
"""

import json
import secrets
import sys
from pathlib import Path


def get_base_dir() -> Path:
    """获取程序运行基准目录（打包为单文件 exe 时返回可执行文件同级目录，而非 _MEIPASS 临时目录）"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


CONFIG_FILE = get_base_dir() / "config.json"

DEFAULT_CONFIG = {
    "local_server": {
        "host": "127.0.0.1",
        "port": 17890,
        "local_token": ""  # 首次运行时自动生成
    },
    "proxy": {
        "enabled": True,
        "type": "http",  # "http" 或 "socks5"
        "host": "127.0.0.1",
        "port": 7897,
        "clash_api_url": "",
        "clash_api_secret": ""
    },
    "hud": {
        "x": 120,
        "y": 120,
        "width": 360,
        "height": 420,
        "opacity": 0.92,
        "pinned": True,
        "collapsed": False,
        "click_through": False,
        "edge_hide": True,
        "show_hw_bar": False,
        "tray_metric_source": "web_current"
    },
    "notifications": {
        "low_watermark_percent": 20,
        "notify_low": True,
        "notify_refill": True,
        "enable_reset_alert": True,
        "enable_alert_sound": True
    },
    "hotkey": {
        "toggle_hud": "Alt+J"
    },
    "intervals": {
        "quota_poll_seconds": 60,
        "proxy_ping_seconds": 60
    },
    "startup": {
        "auto_start": False
    }
}


class ConfigManager:
    def __init__(self, path: Path = CONFIG_FILE):
        self.path = path
        self.config = {}
        self.load()

    def load(self):
        """加载配置，若不存在则创建"""
        if not self.path.exists():
            self.config = json.loads(json.dumps(DEFAULT_CONFIG))
            # 生成 32 字符安全随机 Token
            self.config["local_server"]["local_token"] = secrets.token_hex(16)
            self.save()
        else:
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    self.config = json.load(f)
                # 检查缺失字段并补齐
                modified = False
                for k, v in DEFAULT_CONFIG.items():
                    if k not in self.config:
                        self.config[k] = json.loads(json.dumps(v))
                        modified = True
                    elif isinstance(v, dict):
                        if not isinstance(self.config[k], dict):
                            self.config[k] = json.loads(json.dumps(v))
                            modified = True
                        else:
                            for sub_k, sub_v in v.items():
                                if sub_k not in self.config[k]:
                                    self.config[k][sub_k] = json.loads(json.dumps(sub_v))
                                    modified = True
                if "web_model_limits" in self.config:
                    self.config.pop("web_model_limits", None)
                    modified = True
                if not self.config["local_server"].get("local_token"):
                    self.config["local_server"]["local_token"] = secrets.token_hex(16)
                    modified = True
                if modified:
                    self.save()
            except Exception as e:
                print(f"[ConfigManager] 读取配置文件异常，使用默认配置: {e}")
                self.config = json.loads(json.dumps(DEFAULT_CONFIG))
                self.config["local_server"]["local_token"] = secrets.token_hex(16)
                self.save()

    def save(self):
        """保存配置到 config.json"""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(self.config, f, indent=2, ensure_ascii=False)
        except Exception as e:
            print(f"[ConfigManager] 保存配置失败: {e}")

    def get(self, key, default=None):
        return self.config.get(key, default)

    def set(self, key, value):
        self.config[key] = value
        self.save()

    @property
    def local_token(self) -> str:
        return self.config.get("local_server", {}).get("local_token", "")

    @property
    def local_port(self) -> int:
        return self.config.get("local_server", {}).get("port", 17890)

    @property
    def proxy_url(self) -> str:
        p = self.config.get("proxy", {})
        if not p.get("enabled", False):
            return ""
        p_type = p.get("type", "http").lower()
        return f"{p_type}://{p.get('host', '127.0.0.1')}:{p.get('port', 7897)}"


# 全局单例
config_mgr = ConfigManager()
