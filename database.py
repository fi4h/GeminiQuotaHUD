"""
GeminiQuotaHUD - 数据存储与分析引擎 (SQLite)
负责配额快照持久化、Gemini 网页版官方用量限额快照保存及燃烧率预测
"""

import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from config_manager import get_base_dir

DB_FILE = get_base_dir() / "history.db"


class Database:
    def __init__(self, db_path: Path = DB_FILE):
        self.db_path = Path(db_path)
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self):
        """初始化表结构与索引"""
        with closing(self._get_conn()) as conn:
            cursor = conn.cursor()
            # 1. Antigravity IDE 本地配额快照表
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS quota_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp REAL NOT NULL,
                group_name TEXT NOT NULL,
                bucket_id TEXT NOT NULL,
                remaining_fraction REAL NOT NULL,
                reset_time TEXT
            );
            """)
            cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_quota_time_bucket 
            ON quota_snapshots(timestamp, bucket_id);
            """)

            # 2. Gemini 网页版 PRO 官方用量快照表 (当前用量 + 每周限额)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS web_quota_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp REAL NOT NULL,
                current_usage_percent REAL NOT NULL,
                current_reset_time TEXT NOT NULL,
                weekly_limit_percent REAL NOT NULL,
                weekly_reset_time TEXT NOT NULL,
                raw_text TEXT
            );
            """)
            cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_web_quota_ts 
            ON web_quota_snapshots(timestamp);
            """)

            # 3. 网页事件记录表 (兼容保留)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS web_events (
                event_id TEXT PRIMARY KEY,
                timestamp REAL NOT NULL,
                model_name TEXT NOT NULL,
                event_type TEXT NOT NULL,
                note TEXT
            );
            """)
            conn.commit()

    def clear_mock_data(self):
        """清空测试阶段注入的所有模拟数据"""
        with self._get_conn() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM web_events;")
            # 清理包含 test 的模拟快照
            cursor.execute("DELETE FROM quota_snapshots WHERE group_name = 'Gemini Models' AND remaining_fraction IN (0.90, 0.80);")
            conn.commit()
            print("[Database] 已清空所有测试模拟数据。")

    # -------------------------------------------------------------
    # Antigravity 本地配额快照与燃烧率估算
    # -------------------------------------------------------------
    def record_quota_snapshot(self, group_name: str, bucket_id: str, 
                              remaining_fraction: float, reset_time: str, 
                              timestamp: Optional[float] = None,
                              throttle_seconds: float = 0.0):
        """记录一条 Antigravity 配额快照 (支持数值不变时的节流去重)"""
        ts = timestamp if timestamp is not None else time.time()
        with closing(self._get_conn()) as conn:
            if throttle_seconds > 0:
                cursor = conn.cursor()
                cursor.execute("""
                SELECT timestamp, remaining_fraction, reset_time FROM quota_snapshots
                WHERE bucket_id = ?
                ORDER BY timestamp DESC LIMIT 1
                """, (bucket_id,))
                prev = cursor.fetchone()
                if prev is not None:
                    same_val = abs(float(prev["remaining_fraction"]) - float(remaining_fraction)) < 1e-4
                    same_cycle = (prev["reset_time"] or "") == (reset_time or "")
                    within_window = (ts - float(prev["timestamp"])) < throttle_seconds
                    if same_val and same_cycle and within_window:
                        return

            conn.execute("""
            INSERT INTO quota_snapshots (timestamp, group_name, bucket_id, remaining_fraction, reset_time)
            VALUES (?, ?, ?, ?, ?)
            """, (ts, group_name, bucket_id, remaining_fraction, reset_time))
            conn.commit()

    def calculate_burn_rate(self, bucket_id: str, window_seconds: float = 3600.0) -> Tuple[float, Optional[float]]:
        """计算燃烧速度与预计耗尽时长 (ETA)"""
        now = time.time()
        start_ts = now - window_seconds
        with self._get_conn() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            SELECT timestamp, remaining_fraction FROM quota_snapshots
            WHERE bucket_id = ? AND timestamp >= ?
            ORDER BY timestamp ASC
            """, (bucket_id, start_ts))
            rows = cursor.fetchall()

        if len(rows) < 2:
            return 0.0, None

        first_ts, first_frac = rows[0]["timestamp"], rows[0]["remaining_fraction"]
        last_ts, last_frac = rows[-1]["timestamp"], rows[-1]["remaining_fraction"]
        
        delta_time_hours = (last_ts - first_ts) / 3600.0
        delta_fraction = first_frac - last_frac

        if delta_time_hours < (2 / 60.0) or delta_fraction <= 0:
            return 0.0, None

        burn_rate = (delta_fraction * 100.0) / delta_time_hours
        current_remaining_percent = last_frac * 100.0
        eta_hours = current_remaining_percent / burn_rate if burn_rate > 0 else None

        return round(burn_rate, 2), (round(eta_hours, 2) if eta_hours else None)

    # -------------------------------------------------------------
    # Gemini 网页版官方用量限额 (当前用量 + 每周限额)
    # -------------------------------------------------------------
    def record_web_quota_snapshot(self, current_usage_percent: float, current_reset_time: str,
                                  weekly_limit_percent: float, weekly_reset_time: str,
                                  raw_text: str = "", timestamp: Optional[float] = None):
        """保存从 Gemini 网页版 /usage 提取到的官方真实配额数据"""
        ts = timestamp if timestamp is not None else time.time()
        with closing(self._get_conn()) as conn:
            conn.execute("""
            INSERT INTO web_quota_snapshots (timestamp, current_usage_percent, current_reset_time, 
                                             weekly_limit_percent, weekly_reset_time, raw_text)
            VALUES (?, ?, ?, ?, ?, ?)
            """, (ts, current_usage_percent, current_reset_time, weekly_limit_percent, weekly_reset_time, raw_text))
            conn.commit()

    def get_latest_web_quota_snapshot(self) -> Optional[Dict]:
        """获取最新一条 Gemini 网页端用量快照 (重启后仍能保留)"""
        with self._get_conn() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            SELECT * FROM web_quota_snapshots
            ORDER BY timestamp DESC LIMIT 1
            """)
            row = cursor.fetchone()
            return dict(row) if row else None

    # -------------------------------------------------------------
    # 24 小时历史曲线查询接口
    # -------------------------------------------------------------
    def get_24h_history(self, hours: float = 24.0) -> Dict[str, List[Dict]]:
        """
        查询过去 N 小时（默认 24 小时）各指标组历史序列：
        - ide_5h: Antigravity IDE 5h 配额池剩余百分比序列
        - ide_weekly: Antigravity IDE Weekly 配额池剩余百分比序列
        - web_pro: Gemini 网页版 PRO 当前用量 & 每周限额已用百分比序列
        """
        cutoff = time.time() - hours * 3600.0
        ide_5h_map: Dict[str, Dict] = {}
        ide_weekly_map: Dict[str, Dict] = {}

        palette = ["#38bdf8", "#a78bfa", "#22c55e", "#f59e0b", "#fb7185"]

        with closing(self._get_conn()) as conn:
            cursor = conn.cursor()
            cursor.execute("""
            SELECT timestamp, group_name, bucket_id, remaining_fraction
            FROM quota_snapshots
            WHERE timestamp >= ?
            ORDER BY timestamp ASC
            """, (cutoff,))
            for row in cursor.fetchall():
                b_id = str(row["bucket_id"] or "")
                g_name = str(row["group_name"] or "")
                ts = float(row["timestamp"])
                pct = round(max(0.0, min(100.0, float(row["remaining_fraction"]) * 100.0)), 1)

                low_id = b_id.lower()
                is_weekly = "weekly" in low_id or "week" in low_id
                target_map = ide_weekly_map if is_weekly else ide_5h_map

                if b_id not in target_map:
                    if low_id.startswith("gemini"):
                        label = f"Gemini ({'Weekly' if is_weekly else '5h'})"
                    elif low_id.startswith("3p"):
                        label = f"Claude / GPT ({'Weekly' if is_weekly else '5h'})"
                    else:
                        label = f"{g_name} ({b_id})" if g_name else b_id
                    idx = len(target_map)
                    target_map[b_id] = {
                        "id": b_id,
                        "name": label,
                        "color": palette[idx % len(palette)],
                        "points": []
                    }

                pts = target_map[b_id]["points"]
                if pts and abs(ts - pts[-1]["ts"]) < 1.0:
                    pts[-1]["value"] = pct
                else:
                    pts.append({"ts": ts, "value": pct})

            cursor.execute("""
            SELECT timestamp, current_usage_percent, weekly_limit_percent
            FROM web_quota_snapshots
            WHERE timestamp >= ?
            ORDER BY timestamp ASC
            """, (cutoff,))
            web_curr_pts: List[Dict] = []
            web_week_pts: List[Dict] = []
            for row in cursor.fetchall():
                ts = float(row["timestamp"])
                curr_v = round(max(0.0, min(100.0, float(row["current_usage_percent"]))), 1)
                week_v = round(max(0.0, min(100.0, float(row["weekly_limit_percent"]))), 1)
                if web_curr_pts and abs(ts - web_curr_pts[-1]["ts"]) < 1.0:
                    web_curr_pts[-1]["value"] = curr_v
                    web_week_pts[-1]["value"] = week_v
                else:
                    web_curr_pts.append({"ts": ts, "value": curr_v})
                    web_week_pts.append({"ts": ts, "value": week_v})

        web_series = []
        if web_curr_pts:
            web_series.append({
                "id": "web_current",
                "name": "当前已用 (%)",
                "color": "#38bdf8",
                "points": web_curr_pts
            })
        if web_week_pts:
            web_series.append({
                "id": "web_weekly",
                "name": "每周限额 (%)",
                "color": "#f59e0b",
                "points": web_week_pts
            })

        return {
            "ide_5h": list(ide_5h_map.values()),
            "ide_weekly": list(ide_weekly_map.values()),
            "web_pro": web_series
        }


# 全局单例
db = Database()
