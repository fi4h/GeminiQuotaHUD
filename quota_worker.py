"""
GeminiQuotaHUD - 配额与网络监控工作者 (Quota & Network Worker)
在后台定时执行：
1. Antigravity IDE 真实配额采集、历史快照入库、燃烧率与 ETA 计算
2. 独立代理测速 (Google generate_204)
3. Gemini 网页版官方用量限额读取 (当前用量 + 每周限额)
4. 本地缓存体积刷新
5. 智能系统通知分发 (<20% 单周期单次预警、100% 回满通知)
"""

import time
import ctypes
from ctypes import wintypes
import subprocess
import threading
import httpx
from datetime import datetime, timezone
from typing import Optional, Tuple
from PySide6.QtCore import QObject, Signal
from config_manager import config_mgr
from database import db
from verify_antigravity import find_antigravity_ls_info, fetch_antigravity_quota
from cache_helper import get_cache_summary

RESTRICTED_COUNTRY_CODES = {"HK", "CN", "MO", "RU", "BY", "CU", "IR", "KP", "SY"}
GEO_REFRESH_INTERVAL = 300.0  # 每隔 5 分钟后台低频更新一次出口归属地

COUNTRY_CN_MAP = {
    "US": "美国", "SG": "新加坡", "JP": "日本", "TW": "台湾", "KR": "韩国",
    "GB": "英国", "UK": "英国", "DE": "德国", "FR": "法国", "CA": "加拿大",
    "AU": "澳大利亚", "NL": "荷兰", "CH": "瑞士", "SE": "瑞典", "FI": "芬兰",
    "NO": "挪威", "DK": "丹麦", "IE": "爱尔兰", "IT": "意大利", "ES": "西班牙",
    "PT": "葡萄牙", "BE": "比利时", "AT": "奥地利", "PL": "波兰", "LU": "卢森堡",
    "MY": "马来西亚", "TH": "泰国", "VN": "越南", "PH": "菲律宾", "ID": "印尼",
    "IN": "印度", "TR": "土耳其", "AE": "阿联酋", "BR": "巴西", "AR": "阿根廷",
    "MX": "墨西哥", "ZA": "南非", "IL": "以色列", "NZ": "新西兰", "UA": "乌克兰",
    "HK": "香港", "CN": "中国", "MO": "澳门", "RU": "俄罗斯", "BY": "白俄罗斯",
    "CU": "古巴", "IR": "伊朗", "KP": "朝鲜", "SY": "叙利亚",
}


class _FILETIME(ctypes.Structure):
    _fields_ = [
        ("dwLowDateTime", wintypes.DWORD),
        ("dwHighDateTime", wintypes.DWORD),
    ]


class QuotaWorker(QObject):
    # 数据更新信号: (antigravity_data, web_quota, proxy_info, cache_info, lowest_fraction)
    data_updated = Signal(dict, dict, dict, dict, float)
    # 独立硬件与本地模型状态信号
    hw_updated = Signal(dict)
    # 独立代理测速与节点信号
    proxy_updated = Signal(dict)
    # 系统通知信号: (title, message)
    notify_requested = Signal(str, str)
    # 提醒弹窗与音效信号: (title, message, is_warning, play_sound)
    alert_requested = Signal(str, str, bool, bool)

    def __init__(self):
        super().__init__()
        self._is_running = True
        self._last_alerted_cycles = {}
        self._was_low_flags = {}
        self._prev_fractions = {}
        self._seen_below_85 = {}
        self._refill_alerted_cycles = {}
        self._imminent_alerted_cycles = {}
        self._run_lock = threading.Lock()
        self._proxy_lock = threading.Lock()
        self._hw_stop_event = threading.Event()
        self._hw_cond = threading.Condition()
        self._hw_thread: Optional[threading.Thread] = None
        self._hw_enabled_state = bool(config_mgr.get("hud", {}).get("show_hw_bar", False))
        self._hw_disabled_emitted = False

        # 真实出口 IP 归属地缓存与防限流节流状态
        self._last_geo_info: dict = {}
        self._last_geo_fetch_ts: float = 0.0
        self._last_geo_proxy_url: str = ""
        self._prev_cpu_times: Optional[Tuple[int, int, int]] = None

    def start_hw_monitor(self):
        """按配置按需启动 4 秒周期的显卡 & 本地模型后台探针线程"""
        self.sync_hw_monitor()

    def stop_hw_monitor(self):
        """停止后台硬件探针线程"""
        self._hw_stop_event.set()
        with self._hw_cond:
            self._hw_cond.notify_all()

    def sync_hw_monitor(self):
        """同步 show_hw_bar 开关状态：关闭时彻底跳过硬件与本地模型探测"""
        enabled = bool(config_mgr.get("hud", {}).get("show_hw_bar", False))
        if enabled:
            with self._hw_cond:
                self._hw_enabled_state = True
                self._hw_disabled_emitted = False
                self._hw_cond.notify_all()
            if not (self._hw_thread and self._hw_thread.is_alive()):
                self._hw_stop_event.clear()
                self._hw_thread = threading.Thread(target=self._hw_monitor_loop, daemon=True)
                self._hw_thread.start()
        else:
            self._prev_cpu_times = None
            with self._hw_cond:
                need_emit = self._hw_enabled_state or not self._hw_disabled_emitted
                self._hw_enabled_state = False
                if need_emit:
                    self._hw_disabled_emitted = True
                self._hw_cond.notify_all()
            if need_emit:
                self.hw_updated.emit({"enabled": False})

    def _hw_monitor_loop(self):
        while not self._hw_stop_event.is_set():
            if not bool(config_mgr.get("hud", {}).get("show_hw_bar", False)):
                self._prev_cpu_times = None
                need_emit = False
                with self._hw_cond:
                    if not self._hw_disabled_emitted and not self._hw_stop_event.is_set():
                        self._hw_enabled_state = False
                        self._hw_disabled_emitted = True
                        need_emit = True
                if need_emit:
                    self.hw_updated.emit({"enabled": False})
                with self._hw_cond:
                    while (not self._hw_stop_event.is_set() and
                           not bool(config_mgr.get("hud", {}).get("show_hw_bar", False))):
                        self._hw_cond.wait()
                continue

            try:
                hw_info = self._collect_hw_info()
                if not self._hw_stop_event.is_set():
                    self.hw_updated.emit(hw_info)
            except Exception:
                pass
            self._hw_stop_event.wait(4.0)

    def run_once_async(self):
        """在后台线程中非阻塞执行一次全量采集"""
        def _task():
            with self._run_lock:
                self.run_once()
        threading.Thread(target=_task, daemon=True).start()

    def retest_proxy_async(self):
        """在后台线程中立即重测代理延迟、出口 IP 归属地与当前 Clash 节点"""
        def _task():
            proxy_info = self._ping_proxy(force_geo=True)
            self.proxy_updated.emit(proxy_info)
        threading.Thread(target=_task, daemon=True).start()

    def run_once(self):
        """执行一次全量数据采集与计算"""
        self.sync_hw_monitor()

        # 1. 采集 Antigravity 本地配额
        ls_info = find_antigravity_ls_info()
        antigravity_data = {
            "is_running": False,
            "groups": [],
            "message": "IDE 未运行"
        }
        lowest_fraction = 1.0

        if ls_info:
            try:
                raw_quota = fetch_antigravity_quota(ls_info["http_port"], ls_info["csrf_token"])
                groups = raw_quota.get("response", {}).get("groups", [])
                antigravity_data["is_running"] = True
                antigravity_data["message"] = f"正常运行 (PID: {ls_info['pid']})"
                
                now_utc = datetime.now(timezone.utc)
                parsed_groups = []

                for g in groups:
                    g_name = g.get("displayName", "模型组")
                    g_desc = g.get("description", "")
                    parsed_buckets = []
                    
                    for b in g.get("buckets", []):
                        b_id = b.get("bucketId", "")
                        b_name = b.get("displayName", b_id)
                        fraction = float(b.get("remainingFraction", 1.0))
                        reset_time = b.get("resetTime", "")
                        window = b.get("window", "")

                        if fraction < lowest_fraction:
                            lowest_fraction = fraction

                        db.record_quota_snapshot(g_name, b_id, fraction, reset_time, throttle_seconds=300.0)
                        burn_rate, eta_hours = db.calculate_burn_rate(b_id, window_seconds=3600)

                        countdown_str = "即将刷新"
                        secs_to_reset = None
                        if reset_time:
                            try:
                                r_dt = datetime.fromisoformat(reset_time.replace("Z", "+00:00"))
                                diff = r_dt - now_utc
                                secs = int(diff.total_seconds())
                                secs_to_reset = secs
                                if secs > 0:
                                    days = secs // 86400
                                    hrs = (secs % 86400) // 3600
                                    mins = (secs % 3600) // 60
                                    if days > 0:
                                        countdown_str = f"{days}天 {hrs}小时"
                                    else:
                                        countdown_str = f"{hrs}小时 {mins}分钟"
                            except Exception:
                                countdown_str = reset_time

                        self._check_smart_notifications(
                            g_name, b_name, b_id, fraction, reset_time, eta_hours,
                            window=window, secs_to_reset=secs_to_reset
                        )

                        parsed_buckets.append({
                            "bucket_id": b_id,
                            "display_name": b_name,
                            "window": window,
                            "remaining_fraction": fraction,
                            "percent": fraction * 100.0,
                            "reset_time": reset_time,
                            "countdown": countdown_str,
                            "burn_rate": burn_rate,
                            "eta_hours": eta_hours
                        })

                    parsed_groups.append({
                        "display_name": g_name,
                        "description": g_desc,
                        "buckets": parsed_buckets
                    })

                antigravity_data["groups"] = parsed_groups
            except Exception as e:
                antigravity_data["message"] = f"查询失败: {e}"
        else:
            lowest_fraction = -1.0

        # 2. 测速代理 (出口 IP 归属地按 5 分钟防限流节流)
        proxy_info = self._ping_proxy(force_geo=False)

        # 3. 读取最新的 Gemini 网页版 PRO 官方用量快照 (SQLite 持久化数据)
        web_quota = db.get_latest_web_quota_snapshot() or {}

        # 4. 获取缓存体积
        cache_info = get_cache_summary()

        # 发送汇总信号给界面
        self.data_updated.emit(antigravity_data, web_quota, proxy_info, cache_info, lowest_fraction)

    def _check_smart_notifications(self, group_name: str, bucket_name: str,
                                   bucket_id: str, fraction: float, reset_time: str, eta_hours,
                                   window: str = "", secs_to_reset: Optional[int] = None):
        notif_cfg = config_mgr.get("notifications", {})
        low_threshold = notif_cfg.get("low_watermark_percent", 20) / 100.0
        enable_reset_alert = bool(notif_cfg.get("enable_reset_alert", True))
        enable_alert_sound = bool(notif_cfg.get("enable_alert_sound", True))

        prev_frac = self._prev_fractions.get(bucket_id)
        if fraction < 0.85:
            self._seen_below_85[bucket_id] = True
            if self._refill_alerted_cycles.get(bucket_id) == "full_5h":
                self._refill_alerted_cycles.pop(bucket_id, None)

        is_5h = ("5h" in bucket_id.lower()) or ("5h" in str(window).lower())

        # 1. 5h 配额池回血提醒：从 < 85% 跳升恢复至 >= 98%（单周期去重）
        recovered_from_dip = self._seen_below_85.get(bucket_id, False) or (prev_frac is not None and prev_frac < 0.85)
        if is_5h and fraction >= 0.98 and recovered_from_dip:
            cycle_key = reset_time or "full_5h"
            if enable_reset_alert and self._refill_alerted_cycles.get(bucket_id) != cycle_key:
                title = "🎉 Antigravity 5h 额度已回满"
                msg = f"【{group_name}】{bucket_name} 已恢复至 {fraction * 100:.0f}%，可继续满血使用！"
                self.alert_requested.emit(title, msg, False, enable_alert_sound)
                self._refill_alerted_cycles[bucket_id] = cycle_key
                self._was_low_flags[bucket_id] = False
            self._seen_below_85[bucket_id] = False

        # 2. 即将重置提醒：已产生消耗 (< 90%) 且距离重置首次进入 <= 2 分钟（单周期去重）
        if (enable_reset_alert and fraction < 0.90 and reset_time and
                secs_to_reset is not None and 0 <= secs_to_reset <= 120):
            if self._imminent_alerted_cycles.get(bucket_id) != reset_time:
                self._imminent_alerted_cycles[bucket_id] = reset_time
                time_hint = f"{secs_to_reset} 秒" if secs_to_reset < 60 else "约 2 分钟"
                title = "⏰ 配额即将重置提醒"
                msg = f"【{group_name}】{bucket_name}（当前剩余 {fraction * 100:.0f}%）将在 {time_hint}内重置。"
                self.alert_requested.emit(title, msg, False, enable_alert_sound)

        # 3. 传统低水位预警 & 非 5h 池回满提醒
        if fraction <= low_threshold:
            self._was_low_flags[bucket_id] = True
            if notif_cfg.get("notify_low", True):
                last_alert_reset = self._last_alerted_cycles.get(bucket_id)
                if last_alert_reset != reset_time:
                    eta_text = f"，预计剩余 {eta_hours} 小时耗尽" if eta_hours else ""
                    title = "⚠️ Antigravity 配额低水位预警"
                    msg = f"【{group_name}】{bucket_name} 仅剩 {fraction*100:.1f}%{eta_text}。"
                    self.notify_requested.emit(title, msg)
                    self._last_alerted_cycles[bucket_id] = reset_time
        elif fraction >= 0.999:
            if self._was_low_flags.get(bucket_id, False):
                if notif_cfg.get("notify_refill", True):
                    title = "🎉 Antigravity 配额已回满"
                    msg = f"【{group_name}】{bucket_name} 配额已完全刷新回满 100%！"
                    self.notify_requested.emit(title, msg)
                self._was_low_flags[bucket_id] = False

        self._prev_fractions[bucket_id] = fraction

    def _ping_proxy(self, force_geo: bool = False) -> dict:
        with self._proxy_lock:
            p_cfg = config_mgr.get("proxy", {})
            if not p_cfg.get("enabled", True):
                self._last_geo_info = {}
                self._last_geo_fetch_ts = 0.0
                self._last_geo_proxy_url = ""
                return {"status": "disabled", "color": "gray", "text": "代理已禁用", "latency": None, "node": "", "geo": {}}

            proxy_url = config_mgr.proxy_url
            if not proxy_url:
                self._last_geo_info = {}
                self._last_geo_fetch_ts = 0.0
                self._last_geo_proxy_url = ""
                return {"status": "disabled", "color": "gray", "text": "无代理", "latency": None, "node": "", "geo": {}}

            node_name = self._probe_clash_node()

            status = "error"
            color = "red"
            text = "超时/断开"
            latency = None
            local_proxy_down = False

            try:
                t0 = time.perf_counter()
                with httpx.Client(proxy=proxy_url, trust_env=False, timeout=4.0) as client:
                    resp = client.get("http://www.google.com/generate_204")
                    latency = int((time.perf_counter() - t0) * 1000)
                    if resp.status_code == 204:
                        status = "ok"
                        color = "green" if latency < 300 else ("yellow" if latency < 800 else "red")
                        text = f"{latency}ms"
                    else:
                        status = "warn"
                        color = "yellow"
                        text = f"{resp.status_code} ({latency}ms)"
            except Exception:
                host = str(p_cfg.get("host", "127.0.0.1") or "127.0.0.1")
                port = int(p_cfg.get("port", 7897) or 7897)
                local_proxy_down = not self._is_tcp_reachable(host, port)

            # 出口 IP 定位：仅在首次、手动重测、代理地址变更、或距上次 >= 5 分钟时请求
            now_mono = time.monotonic()
            proxy_changed = (proxy_url != self._last_geo_proxy_url)
            need_geo = (
                force_geo
                or proxy_changed
                or self._last_geo_fetch_ts <= 0.0
                or (now_mono - self._last_geo_fetch_ts) >= GEO_REFRESH_INTERVAL
            )

            if local_proxy_down:
                self._last_geo_info = {}
                geo = {}
            elif need_geo:
                self._last_geo_fetch_ts = now_mono
                self._last_geo_proxy_url = proxy_url
                geo = self._fetch_exit_geo(proxy_url)
                self._last_geo_info = geo
            else:
                geo = dict(self._last_geo_info)

            return {
                "status": status,
                "color": color,
                "text": text,
                "latency": latency,
                "node": node_name,
                "geo": geo,
            }

    @staticmethod
    def _is_tcp_reachable(host: str, port: int, timeout: float = 0.3) -> bool:
        import socket
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return True
        except OSError:
            return False

    @staticmethod
    def _build_geo_result(
        ip: str,
        country_code: str,
        country_name: str,
        region: str,
        city: str,
        isp: str,
        source: str,
    ) -> dict:
        code = str(country_code or "").strip().upper()
        return {
            "ip": str(ip or "").strip(),
            "country_code": code,
            "country_cn": COUNTRY_CN_MAP.get(code, ""),
            "country_name": str(country_name or "").strip(),
            "region": str(region or "").strip(),
            "city": str(city or "").strip(),
            "isp": str(isp or "").strip(),
            "restricted": code in RESTRICTED_COUNTRY_CODES,
            "source": source,
        }

    @classmethod
    def _fetch_exit_geo(cls, proxy_url: str) -> dict:
        """通过本地代理请求真实出口 IP 归属地 (主用 ipinfo.io，回退 api.ip.sb，超时 3 秒)"""
        headers = {
            "Accept": "application/json",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) GeminiQuotaHUD/1.0",
        }
        try:
            with httpx.Client(proxy=proxy_url, trust_env=False, timeout=3.0, headers=headers) as client:
                try:
                    resp = client.get("https://ipinfo.io/json")
                    if resp.status_code == 200:
                        data = resp.json()
                        if isinstance(data, dict) and (data.get("country") or data.get("ip")):
                            return cls._build_geo_result(
                                ip=data.get("ip", ""),
                                country_code=data.get("country", ""),
                                country_name=data.get("country", ""),
                                region=data.get("region", ""),
                                city=data.get("city", ""),
                                isp=data.get("org", ""),
                                source="ipinfo.io",
                            )
                except Exception:
                    pass

                try:
                    resp = client.get("https://api.ip.sb/geoip")
                    if resp.status_code == 200:
                        data = resp.json()
                        if isinstance(data, dict) and (data.get("country_code") or data.get("ip")):
                            isp = (
                                data.get("isp")
                                or data.get("organization")
                                or data.get("asn_organization")
                                or ""
                            )
                            asn = data.get("asn")
                            if asn and isp and f"AS{asn}" not in str(isp):
                                isp = f"AS{asn} {isp}"
                            return cls._build_geo_result(
                                ip=data.get("ip", ""),
                                country_code=data.get("country_code", ""),
                                country_name=data.get("country", ""),
                                region=data.get("region", ""),
                                city=data.get("city", ""),
                                isp=isp,
                                source="api.ip.sb",
                            )
                except Exception:
                    pass
        except Exception:
            pass
        return {}

    def _probe_clash_node(self) -> str:
        """优雅探测 Clash / Mihomo 外部控制接口，解析当前最终落地代理节点名"""
        p_cfg = config_mgr.get("proxy", {})
        custom_url = str(p_cfg.get("clash_api_url", "") or "").strip().rstrip("/")
        secret = str(p_cfg.get("clash_api_secret", "") or "").strip()

        candidates = [custom_url] if custom_url else ["http://127.0.0.1:9097", "http://127.0.0.1:9090"]
        headers = {"Authorization": f"Bearer {secret}"} if secret else {}

        try:
            with httpx.Client(trust_env=False, timeout=1.0) as client:
                for base_url in candidates:
                    if not base_url:
                        continue
                    try:
                        resp = client.get(f"{base_url}/proxies", headers=headers)
                        if resp.status_code == 200:
                            proxies = resp.json().get("proxies", {})
                            if isinstance(proxies, dict):
                                node = self._resolve_clash_node(proxies)
                                if node:
                                    return node
                    except Exception:
                        continue
        except Exception:
            pass
        return ""

    @staticmethod
    def _resolve_clash_node(proxies: dict) -> str:
        """优先从主策略组递归追踪最终落地节点名"""
        root_group = None
        preferred_exact = ["Proxy", "PROXY", "节点选择", "🚀 节点选择"]
        for name in preferred_exact:
            info = proxies.get(name)
            if isinstance(info, dict) and info.get("now") and info.get("now") not in ("DIRECT", "REJECT"):
                root_group = name
                break

        if not root_group:
            for name, info in proxies.items():
                if name == "GLOBAL" or not isinstance(info, dict):
                    continue
                if info.get("type") == "Selector" and info.get("now") and info.get("now") not in ("DIRECT", "REJECT"):
                    low = name.lower()
                    if "proxy" in low or "节点选择" in name:
                        root_group = name
                        break

        if not root_group:
            for name, info in proxies.items():
                if name == "GLOBAL" or not isinstance(info, dict):
                    continue
                if info.get("type") == "Selector" and info.get("now") and info.get("now") not in ("DIRECT", "REJECT"):
                    root_group = name
                    break

        if not root_group:
            g_info = proxies.get("GLOBAL")
            if isinstance(g_info, dict) and g_info.get("now") and g_info.get("now") not in ("DIRECT", "REJECT"):
                root_group = "GLOBAL"

        if not root_group:
            return ""

        curr = root_group
        visited = set()
        while curr and curr not in visited and len(visited) < 16:
            visited.add(curr)
            info = proxies.get(curr)
            if not isinstance(info, dict):
                break
            nxt = info.get("now")
            if nxt:
                curr = nxt
            else:
                break
        return str(curr or "")

    # -------------------------------------------------------------
    # CPU (Windows GetSystemTimes)、显卡 (NVIDIA) & 本地大模型服务后台探针
    # -------------------------------------------------------------
    def _collect_hw_info(self) -> dict:
        if not bool(config_mgr.get("hud", {}).get("show_hw_bar", False)):
            return {"enabled": False}
        cpu_text, cpu_tooltip = self._query_cpu_usage()
        gpu_text, gpu_tooltip = self._query_nvidia_gpu()
        llm_text, llm_tooltip = self._probe_local_llm()
        return {
            "enabled": True,
            "cpu_text": cpu_text,
            "cpu_tooltip": cpu_tooltip,
            "gpu_text": gpu_text,
            "gpu_tooltip": gpu_tooltip,
            "llm_text": llm_text,
            "llm_tooltip": llm_tooltip,
        }

    @staticmethod
    def _read_system_times() -> Optional[Tuple[int, int, int]]:
        """通过 Windows 原生 kernel32.GetSystemTimes 读取 (idle, kernel, user) 时钟滴答"""
        try:
            idle, kernel, user = _FILETIME(), _FILETIME(), _FILETIME()
            ok = ctypes.windll.kernel32.GetSystemTimes(
                ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)
            )
            if not ok:
                return None
            return (
                (idle.dwHighDateTime << 32) | idle.dwLowDateTime,
                (kernel.dwHighDateTime << 32) | kernel.dwLowDateTime,
                (user.dwHighDateTime << 32) | user.dwLowDateTime,
            )
        except Exception:
            return None

    def _query_cpu_usage(self) -> Tuple[Optional[str], str]:
        """无外部依赖、无管理员权限计算全局 CPU 占用百分比"""
        curr = self._read_system_times()
        if curr is None:
            return None, ""
        if self._prev_cpu_times is None:
            self._prev_cpu_times = curr
            time.sleep(0.12)
            curr = self._read_system_times()
            if curr is None:
                return None, ""

        prev = self._prev_cpu_times
        self._prev_cpu_times = curr

        idle_delta = curr[0] - prev[0]
        total_delta = (curr[1] - prev[1]) + (curr[2] - prev[2])
        if total_delta <= 0:
            return None, ""

        busy_delta = max(0, total_delta - idle_delta)
        cpu_pct = max(0.0, min(100.0, (busy_delta * 100.0) / total_delta))
        return (
            f"CPU {int(round(cpu_pct))}%",
            f"CPU 全局占用率: {cpu_pct:.1f}%\n(Windows 原生 GetSystemTimes 轻量采样)",
        )

    @staticmethod
    def _query_nvidia_gpu() -> Tuple[Optional[str], str]:
        """无黑框调用 nvidia-smi 读取温度、显存、功耗"""
        try:
            creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            res = subprocess.run(
                [
                    "nvidia-smi",
                    "--query-gpu=temperature.gpu,memory.used,memory.total,power.draw",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=2,
                creationflags=creation_flags,
            )
            if res.returncode != 0 or not res.stdout:
                return None, ""
            first_line = next((ln.strip() for ln in res.stdout.splitlines() if ln.strip()), "")
            if not first_line:
                return None, ""
            parts = [p.strip() for p in first_line.split(",")]
            if len(parts) < 3:
                return None, ""

            temp_val = float(parts[0])
            mem_used_gb = float(parts[1]) / 1024.0
            mem_total_gb = float(parts[2]) / 1024.0

            power_part = parts[3] if len(parts) > 3 else ""
            power_suffix = ""
            power_tip = "N/A"
            try:
                power_val = float(power_part)
                power_suffix = f" · {int(round(power_val))}W"
                power_tip = f"{power_val:.1f} W"
            except (ValueError, TypeError):
                pass

            text = f"GPU {int(round(temp_val))}°C · {mem_used_gb:.1f}/{mem_total_gb:.1f}G{power_suffix}"
            tooltip = (
                f"NVIDIA GPU\n"
                f"温度: {int(round(temp_val))}°C\n"
                f"显存: {mem_used_gb:.2f} / {mem_total_gb:.2f} GB\n"
                f"功耗: {power_tip}"
            )
            return text, tooltip
        except Exception:
            return None, ""

    @staticmethod
    def _probe_local_llm() -> Tuple[str, str]:
        """轻探针检测 Ollama / KoboldCpp / LM Studio"""
        try:
            with httpx.Client(trust_env=False, timeout=0.8) as client:
                # 1. Ollama (/api/ps -> /api/tags)
                try:
                    ps_resp = client.get("http://127.0.0.1:11434/api/ps")
                    if ps_resp.status_code == 200:
                        models = ps_resp.json().get("models", [])
                        if models:
                            raw_name = str(models[0].get("name") or models[0].get("model") or "model")
                            short_name = raw_name.split(":")[0]
                            if len(short_name) > 12:
                                short_name = short_name[:11] + "…"
                            all_names = ", ".join(str(m.get("name") or m.get("model") or "") for m in models)
                            return f"🟢 Ollama: {short_name}", f"Ollama 运行中\n已加载模型: {all_names}"
                        try:
                            tags_resp = client.get("http://127.0.0.1:11434/api/tags")
                            if tags_resp.status_code == 200:
                                tag_models = tags_resp.json().get("models", [])
                                return "🟢 Ollama 待命", f"Ollama 在线待命 (本地模型数: {len(tag_models)})"
                        except Exception:
                            return "🟢 Ollama 待命", "Ollama 在线待命"
                except Exception:
                    pass

                # 2. KoboldCpp (5001)
                try:
                    k_resp = client.get("http://127.0.0.1:5001/api/v1/model")
                    if k_resp.status_code < 500:
                        model_res = ""
                        try:
                            model_res = str(k_resp.json().get("result", "") or "")
                        except Exception:
                            pass
                        tip = f"KoboldCpp 在线 ({model_res})" if model_res else "KoboldCpp 在线 (127.0.0.1:5001)"
                        return "🟢 KoboldCpp", tip
                except Exception:
                    pass

                # 3. LM Studio (1234)
                try:
                    lm_resp = client.get("http://127.0.0.1:1234/v1/models")
                    if lm_resp.status_code < 500:
                        loaded = []
                        try:
                            loaded = [str(m.get("id", "")) for m in lm_resp.json().get("data", []) if m.get("id")]
                        except Exception:
                            pass
                        if loaded:
                            short_m = loaded[0].split("/")[-1]
                            if len(short_m) > 12:
                                short_m = short_m[:11] + "…"
                            return f"🟢 LM Studio: {short_m}", f"LM Studio 运行中\n模型: {', '.join(loaded)}"
                        return "🟢 LM Studio", "LM Studio 在线 (127.0.0.1:1234)"
                except Exception:
                    pass
        except Exception:
            pass

        return "⚪ 本地模型离线", "未检测到 Ollama / KoboldCpp / LM Studio 运行"
