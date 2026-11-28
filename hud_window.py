"""
GeminiQuotaHUD - 桌面半透明悬浮窗 (PySide6 HUD Window)
支持：
1. 深色半透明无边框玻璃拟态风格 (可拖拽移动、记忆位置)
2. 正常视图与极简迷你条 (Mini Bar) 完美折叠展开切换
3. Antigravity IDE 多模型池额度进度条、倒计时、燃烧率与约XX.X小时耗尽预估 (彻底杜绝重叠叠字与裁剪)
4. Gemini 网页版 PRO 官方真实配额展示 (当前用量 + 每周限额进度条，重置时间，上次同步时间，「同步」直达按钮)
5. 独立代理 Google generate_204 延迟状态指示灯
6. Antigravity 本地缓存体积直达查看
"""

import html
import time
import webbrowser
from PySide6.QtCore import Qt, QPoint, QRect, QEvent, Signal, QTimer, QPropertyAnimation, QEasingCurve
from PySide6.QtGui import QCursor, QGuiApplication, QFont, QFontMetrics
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QProgressBar, QFrame, QSizePolicy
)
from config_manager import config_mgr
from cache_helper import open_cache_folder
from win32_helper import set_window_click_through


class ClickableProxyLabel(QLabel):
    """可点击的代理延迟与节点标签"""
    clicked = Signal()

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)


class HUDWindow(QWidget):
    MIN_OPACITY = 0.30
    MAX_OPACITY = 1.00

    toggle_mini_signal = Signal(bool)
    closed_signal = Signal()
    proxy_retest_requested = Signal()
    open_chart_requested = Signal()
    settings_requested = Signal()
    activated_or_raised = Signal()
    opacity_changed = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.drag_position = QPoint()
        self.is_collapsed = False
        self._is_collapsed = False
        self._click_through_active = False
        self._last_proxy_info = {"color": "gray", "text": "测速中", "node": "", "geo": {}}
        self._last_hw_layout_sig = None

        # 透明度与滚轮防抖保存定时器
        self._opacity = 0.92
        self._opacity_save_timer = QTimer(self)
        self._opacity_save_timer.setSingleShot(True)
        self._opacity_save_timer.setInterval(250)
        self._opacity_save_timer.timeout.connect(self._save_position)

        # 贴边自动隐藏状态与动画
        self._edge_hide_enabled = True
        self._dock_edge = None  # None | "top" | "right"
        self._is_edge_hidden = False
        self._expanded_pos = None

        self._edge_hide_timer = QTimer(self)
        self._edge_hide_timer.setSingleShot(True)
        self._edge_hide_timer.setInterval(600)
        self._edge_hide_timer.timeout.connect(self._slide_to_edge)

        self._edge_peek_timer = QTimer(self)
        self._edge_peek_timer.setInterval(120)
        self._edge_peek_timer.timeout.connect(self._check_edge_peek_hover)

        self._edge_anim = QPropertyAnimation(self, b"pos", self)
        self._edge_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        self._init_window_flags()
        self._init_ui()
        self._restore_position()
        self._apply_styles()

    def _init_window_flags(self):
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint |
            Qt.WindowType.WindowStaysOnTopHint |
            Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    def _init_ui(self):
        self.root_layout = QVBoxLayout(self)
        self.root_layout.setContentsMargins(0, 0, 0, 0)
        self.root_layout.setSpacing(0)

        # 主外壳容器 (承载半透明圆角背景)
        self.card_frame = QFrame(self)
        self.card_frame.setObjectName("CardFrame")
        self.card_layout = QVBoxLayout(self.card_frame)
        self.card_layout.setContentsMargins(14, 12, 14, 12)
        self.card_layout.setSpacing(8)

        # ---------------- 1. 顶部标题拖拽栏 ----------------
        self.header_layout = QHBoxLayout()
        self.header_layout.setContentsMargins(0, 0, 0, 0)
        self.header_layout.setSpacing(6)

        self.lbl_title = QLabel("GeminiQuotaHUD")
        self.lbl_title.setObjectName("AppTitle")

        self.lbl_proxy_dot = ClickableProxyLabel("● 测速中")
        self.lbl_proxy_dot.setObjectName("ProxyDot")
        self.lbl_proxy_dot.setToolTip("点击立即重测延迟与出口 IP")
        self.lbl_proxy_dot.clicked.connect(self._on_proxy_clicked)

        # 迷你摘要标 (折叠时展示核心百分比)
        self.lbl_mini_summary = QLabel("")
        self.lbl_mini_summary.setObjectName("MiniSummaryLabel")
        self.lbl_mini_summary.setVisible(False)

        # 设置按钮 (打开设置面板，折叠迷你条时隐藏)
        self.btn_settings = QPushButton("⚙")
        self.btn_settings.setObjectName("IconBtn")
        self.btn_settings.setToolTip("打开设置面板")
        self.btn_settings.setFixedSize(22, 22)
        self.btn_settings.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_settings.clicked.connect(lambda _checked=False: self.settings_requested.emit())

        # 折叠 / 展开切换按钮 (明确作为迷你条切换器)
        self.btn_collapse = QPushButton("—")
        self.btn_collapse.setObjectName("IconBtn")
        self.btn_collapse.setToolTip("折叠为迷你条")
        self.btn_collapse.setFixedSize(22, 22)
        self.btn_collapse.clicked.connect(lambda _checked=False: self.toggle_collapse())

        # 隐藏按钮 (隐藏到托盘)
        self.btn_close = QPushButton("✕")
        self.btn_close.setObjectName("IconBtn")
        self.btn_close.setToolTip("隐藏到系统托盘 (按 Alt+J 可重新唤出)")
        self.btn_close.setFixedSize(22, 22)
        self.btn_close.clicked.connect(self._on_close_clicked)

        btn_group = QHBoxLayout()
        btn_group.setContentsMargins(0, 0, 0, 0)
        btn_group.setSpacing(2)
        btn_group.addWidget(self.btn_settings)
        btn_group.addWidget(self.btn_collapse)
        btn_group.addWidget(self.btn_close)

        self.header_layout.addWidget(self.lbl_title)
        self.header_layout.addWidget(self.lbl_proxy_dot)
        self.header_layout.addWidget(self.lbl_mini_summary)
        self.header_layout.addStretch()
        self.header_layout.addLayout(btn_group)
        self.card_layout.addLayout(self.header_layout)

        # ---------------- 2. 详细内容区域 (折叠时隐藏) ----------------
        self.content_widget = QWidget(self)
        self.content_layout = QVBoxLayout(self.content_widget)
        self.content_layout.setContentsMargins(0, 0, 0, 0)
        self.content_layout.setSpacing(8)

        # 区域 A: Antigravity IDE 本地配额
        self.ide_section = QFrame()
        self.ide_section.setObjectName("SectionFrame")
        self.ide_section.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        self.ide_layout = QVBoxLayout(self.ide_section)
        self.ide_layout.setContentsMargins(10, 8, 10, 8)
        self.ide_layout.setSpacing(6)

        self.lbl_ide_header = QLabel("⚡ Antigravity IDE 本地配额")
        self.lbl_ide_header.setObjectName("SectionHeader")
        self.lbl_ide_header.setMinimumHeight(18)
        self.ide_layout.addWidget(self.lbl_ide_header)

        self.ide_buckets_container = QVBoxLayout()
        self.ide_buckets_container.setSpacing(6)
        self.ide_layout.addLayout(self.ide_buckets_container)

        self.content_layout.addWidget(self.ide_section)

        # 区域 B: Gemini 网页版配额 (PRO 官方真实指标)
        self.web_section = QFrame()
        self.web_section.setObjectName("SectionFrame")
        self.web_section.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        self.web_layout = QVBoxLayout(self.web_section)
        self.web_layout.setContentsMargins(10, 8, 10, 8)
        self.web_layout.setSpacing(6)

        # 网页版标题栏与同步直达按钮
        web_title_row = QHBoxLayout()
        web_title_row.setContentsMargins(0, 0, 0, 0)
        self.lbl_web_header = QLabel("🌐 Gemini 网页版配额 (PRO)")
        self.lbl_web_header.setObjectName("SectionHeader")
        self.lbl_web_header.setMinimumHeight(18)

        self.lbl_web_sync_time = QLabel("上次同步: 未同步")
        self.lbl_web_sync_time.setObjectName("SyncTimeLabel")

        self.btn_web_sync = QPushButton("🔄 同步")
        self.btn_web_sync.setObjectName("TextBtn")
        self.btn_web_sync.setToolTip("用默认浏览器打开官方用量页触发自动同步")
        self.btn_web_sync.clicked.connect(lambda: webbrowser.open("https://gemini.google.com/usage"))

        web_title_row.addWidget(self.lbl_web_header)
        web_title_row.addStretch()
        web_title_row.addWidget(self.lbl_web_sync_time)
        web_title_row.addWidget(self.btn_web_sync)
        self.web_layout.addLayout(web_title_row)

        self.web_bars_container = QVBoxLayout()
        self.web_bars_container.setSpacing(6)
        self.web_layout.addLayout(self.web_bars_container)

        self.content_layout.addWidget(self.web_section)

        # 区域 C-0: 显卡 & 本地模型状态卡片 (上下两行布局，位于缓存栏上方)
        self.hw_section = QFrame()
        self.hw_section.setObjectName("SectionFrame")
        self.hw_section.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        self.hw_layout = QVBoxLayout(self.hw_section)
        self.hw_layout.setContentsMargins(12, 8, 12, 8)
        self.hw_layout.setSpacing(6)

        # 第一行: 左侧 CPU 占用率 + 右侧本地模型状态
        self.hw_row1_layout = QHBoxLayout()
        self.hw_row1_layout.setContentsMargins(0, 0, 0, 0)
        self.hw_row1_layout.setSpacing(8)

        self.lbl_cpu_info = QLabel(self._format_hw_metric_html("CPU", "--%"))
        self.lbl_cpu_info.setTextFormat(Qt.TextFormat.RichText)
        self.lbl_cpu_info.setStyleSheet("font-size: 12px;")
        self.lbl_cpu_info.setMinimumHeight(18)

        self.lbl_llm_info = QLabel("⚪ 本地模型检测中")
        self.lbl_llm_info.setTextFormat(Qt.TextFormat.RichText)
        self.lbl_llm_info.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.lbl_llm_info.setStyleSheet("color: #8b949e; font-size: 12px;")
        self.lbl_llm_info.setMinimumHeight(18)

        self.hw_row1_layout.addWidget(self.lbl_cpu_info)
        self.hw_row1_layout.addStretch(1)
        self.hw_row1_layout.addWidget(self.lbl_llm_info)
        self.hw_layout.addLayout(self.hw_row1_layout)

        # 第二行: GPU 温度 / 显存 / 功耗 横向均匀分布 (无 N 卡时整行隐藏)
        self.hw_gpu_row = QWidget(self.hw_section)
        self.hw_row2_layout = QHBoxLayout(self.hw_gpu_row)
        self.hw_row2_layout.setContentsMargins(0, 0, 0, 0)
        self.hw_row2_layout.setSpacing(8)

        self.lbl_gpu_temp = QLabel("")
        self.lbl_gpu_temp.setTextFormat(Qt.TextFormat.RichText)
        self.lbl_gpu_temp.setStyleSheet("font-size: 12px;")
        self.lbl_gpu_temp.setMinimumHeight(18)

        self.lbl_gpu_vram = QLabel("")
        self.lbl_gpu_vram.setTextFormat(Qt.TextFormat.RichText)
        self.lbl_gpu_vram.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_gpu_vram.setStyleSheet("font-size: 12px;")
        self.lbl_gpu_vram.setMinimumHeight(18)

        self.lbl_gpu_power = QLabel("")
        self.lbl_gpu_power.setTextFormat(Qt.TextFormat.RichText)
        self.lbl_gpu_power.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.lbl_gpu_power.setStyleSheet("font-size: 12px;")
        self.lbl_gpu_power.setMinimumHeight(18)

        self.hw_row2_layout.addWidget(self.lbl_gpu_temp)
        self.hw_row2_layout.addStretch(1)
        self.hw_row2_layout.addWidget(self.lbl_gpu_vram)
        self.hw_row2_layout.addStretch(1)
        self.hw_row2_layout.addWidget(self.lbl_gpu_power)
        self.hw_gpu_row.setVisible(False)
        self.hw_layout.addWidget(self.hw_gpu_row)

        self.hw_section.setVisible(bool(config_mgr.get("hud", {}).get("show_hw_bar", False)))
        self.content_layout.addWidget(self.hw_section)

        # 区域 C: 底部工具栏
        self.footer_layout = QHBoxLayout()
        self.footer_layout.setContentsMargins(2, 2, 2, 0)
        self.footer_layout.setSpacing(6)
        self.lbl_cache_size = QLabel("💾 缓存: 计算中...")
        self.lbl_cache_size.setObjectName("MutedLabel")

        self.btn_open_chart = QPushButton("📈 趋势")
        self.btn_open_chart.setObjectName("TextBtn")
        self.btn_open_chart.setToolTip("查看 24 小时配额消耗趋势曲线")
        self.btn_open_chart.clicked.connect(self.open_chart_requested.emit)

        self.btn_open_cache = QPushButton("打开缓存")
        self.btn_open_cache.setObjectName("TextBtn")
        self.btn_open_cache.clicked.connect(lambda: open_cache_folder())

        self.footer_layout.addWidget(self.lbl_cache_size)
        self.footer_layout.addStretch()
        self.footer_layout.addWidget(self.btn_open_chart)
        self.footer_layout.addWidget(self.btn_open_cache)
        self.content_layout.addLayout(self.footer_layout)

        self.card_layout.addWidget(self.content_widget)
        self.root_layout.addWidget(self.card_frame)

    def _apply_styles(self):
        self.setStyleSheet("""
            #CardFrame {
                background-color: rgba(15, 23, 42, 0.94);
                border: 1px solid rgba(255, 255, 255, 0.14);
                border-radius: 12px;
            }
            #AppTitle {
                color: #f8fafc;
                font-size: 13px;
                font-weight: bold;
                font-family: "Segoe UI", system-ui, sans-serif;
            }
            #ProxyDot {
                font-size: 11px;
                color: #94a3b8;
                font-weight: 500;
            }
            #MiniSummaryLabel {
                color: #38bdf8;
                font-size: 11px;
                font-weight: bold;
                background-color: rgba(56, 189, 248, 0.15);
                padding: 1px 6px;
                border-radius: 4px;
            }
            #IconBtn {
                background: transparent;
                border: none;
                color: #94a3b8;
                font-size: 12px;
                font-weight: bold;
                border-radius: 4px;
            }
            #IconBtn:hover {
                background-color: rgba(255, 255, 255, 0.12);
                color: #ffffff;
            }
            #SectionFrame {
                background-color: rgba(30, 41, 59, 0.72);
                border: 1px solid rgba(255, 255, 255, 0.08);
                border-radius: 8px;
            }
            #SectionHeader {
                color: #cbd5e1;
                font-size: 12px;
                font-weight: bold;
                padding-bottom: 2px;
            }
            #SyncTimeLabel {
                color: #94a3b8;
                font-size: 11px;
                margin-right: 4px;
            }
            #MutedLabel {
                color: #94a3b8;
                font-size: 11px;
            }
            #TextBtn {
                background-color: rgba(255, 255, 255, 0.08);
                color: #cbd5e1;
                border: 1px solid rgba(255, 255, 255, 0.12);
                border-radius: 4px;
                padding: 3px 8px;
                font-size: 11px;
            }
            #TextBtn:hover {
                background-color: rgba(255, 255, 255, 0.18);
                color: #ffffff;
            }
            QProgressBar {
                background-color: rgba(0, 0, 0, 0.4);
                border: none;
                border-radius: 4px;
                height: 7px;
                text-align: right;
            }
            QProgressBar::chunk {
                border-radius: 4px;
            }
            QLabel {
                font-family: "Segoe UI", system-ui, sans-serif;
            }
        """)

    def _restore_position(self):
        hud_cfg = config_mgr.get("hud", {})
        x = hud_cfg.get("x", 120)
        y = hud_cfg.get("y", 120)
        w = hud_cfg.get("width", 360)
        opacity_val = round(max(self.MIN_OPACITY, min(self.MAX_OPACITY, float(hud_cfg.get("opacity", 0.92)))), 2)
        self._edge_hide_enabled = bool(hud_cfg.get("edge_hide", True))
        self.set_opacity(opacity_val, persist=False, emit_changed=False)

        self.move(x, y)
        # 只固定宽度，高度由内容自然撑开
        self.setFixedWidth(w)
        if hud_cfg.get("collapsed", False):
            self.toggle_collapse(force_collapse=True)
        self._check_edge_dock(snap=False)

    def _save_position(self):
        hud_cfg = config_mgr.get("hud", {})
        if self._is_edge_hidden and self._expanded_pos is not None:
            hud_cfg["x"] = self._expanded_pos.x()
            hud_cfg["y"] = self._expanded_pos.y()
        else:
            hud_cfg["x"] = self.x()
            hud_cfg["y"] = self.y()
        hud_cfg["collapsed"] = self.is_collapsed
        hud_cfg["opacity"] = self._opacity
        hud_cfg["edge_hide"] = self._edge_hide_enabled
        config_mgr.set("hud", hud_cfg)

    # -------------------------------------------------------------
    # 数据刷新接口 (彻底解决重叠渲染与文字边缘裁剪)
    # -------------------------------------------------------------
    def _on_proxy_clicked(self):
        self.lbl_proxy_dot.setText("<span style='color:#eab308'>●</span> 测速中...")
        self.proxy_retest_requested.emit()

    def update_proxy_info(self, proxy_info: dict):
        self._last_proxy_info = dict(proxy_info or {})
        self._render_proxy_indicator()

    def _render_proxy_indicator(self):
        proxy_info = self._last_proxy_info or {}
        color_map = {
            "green": "#22c55e",
            "yellow": "#eab308",
            "red": "#ef4444",
            "gray": "#94a3b8"
        }
        dot_color = color_map.get(proxy_info.get("color", "gray"), "#94a3b8")
        dot_text = str(proxy_info.get("text", "") or "")
        node_name = str(proxy_info.get("node", "") or "").strip()
        geo = proxy_info.get("geo") if isinstance(proxy_info.get("geo"), dict) else {}

        country_code = str(geo.get("country_code", "") or "").strip().upper()
        country_cn = str(geo.get("country_cn", "") or "").strip()
        restricted = bool(geo.get("restricted", False))

        base_html = f"<span style='color:{dot_color}'>●</span> {html.escape(dot_text)}"
        fm = QFontMetrics(self.lbl_proxy_dot.font())

        if self._is_collapsed:
            # 迷你条模式下保持极致紧凑，不挤爆宽度
            max_w = 115
            self.lbl_proxy_dot.setMaximumWidth(max_w)
            if country_code:
                if restricted:
                    tag = f"{country_code}(受限)"
                    if fm.horizontalAdvance(f"● {dot_text} · {tag}") > max_w - 4:
                        tag = f"{country_code}!"
                    self.lbl_proxy_dot.setText(
                        f"{base_html} <span style='color:#64748b'>·</span> "
                        f"<span style='color:#f87171; font-weight:bold'>{html.escape(tag)}</span>"
                    )
                elif fm.horizontalAdvance(f"● {dot_text} · {country_code}") <= max_w - 4:
                    self.lbl_proxy_dot.setText(
                        f"{base_html} <span style='color:#64748b'>·</span> "
                        f"<span style='color:#cbd5e1'>{html.escape(country_code)}</span>"
                    )
                else:
                    self.lbl_proxy_dot.setText(base_html)
            else:
                self.lbl_proxy_dot.setText(base_html)
        else:
            max_w = 136
            self.lbl_proxy_dot.setMaximumWidth(max_w)
            if country_code:
                if restricted:
                    region_text = f"{country_code}(受限)"
                    self.lbl_proxy_dot.setText(
                        f"{base_html} <span style='color:#64748b'>·</span> "
                        f"<span style='color:#f87171; font-weight:bold'>{html.escape(region_text)}</span>"
                    )
                else:
                    full_region = f"{country_code} {country_cn}" if country_cn else country_code
                    if fm.horizontalAdvance(f"● {dot_text} · {full_region}") <= max_w - 4:
                        region_text = full_region
                    else:
                        region_text = country_code
                    self.lbl_proxy_dot.setText(
                        f"{base_html} <span style='color:#64748b'>·</span> "
                        f"<span style='color:#cbd5e1'>{html.escape(region_text)}</span>"
                    )
            elif node_name:
                node_short = fm.elidedText(node_name, Qt.TextElideMode.ElideMiddle, 78)
                self.lbl_proxy_dot.setText(
                    f"{base_html} <span style='color:#64748b'>|</span> "
                    f"<span style='color:#cbd5e1'>{html.escape(node_short)}</span>"
                )
            else:
                self.lbl_proxy_dot.setText(base_html)

        self.lbl_proxy_dot.setToolTip(self._build_proxy_tooltip(proxy_info, geo, node_name))

    @staticmethod
    def _build_proxy_tooltip(proxy_info: dict, geo: dict, node_name: str) -> str:
        lines = []
        if geo:
            if geo.get("restricted"):
                lines.append("⚠️ 风险预警: 当前出口位于 Gemini 受限地区，建议切换节点！")
            lines.append(f"真实出口 IP: {geo.get('ip') or '未知'}")

            c_code = str(geo.get("country_code", "") or "")
            c_cn = str(geo.get("country_cn", "") or "")
            c_en = str(geo.get("country_name", "") or "")
            city = str(geo.get("city", "") or "")
            region = str(geo.get("region", "") or "")

            country_label = " ".join(p for p in (c_code, c_cn or c_en) if p)
            city_label = city or region
            loc_parts = []
            if country_label:
                loc_parts.append(country_label)
            if city_label:
                loc_parts.append(city_label)
            lines.append(f"国家 / 城市: {' · '.join(loc_parts) if loc_parts else '未知'}")
            lines.append(f"运营商 (ISP/Org): {geo.get('isp') or '未知'}")
        elif proxy_info.get("status") == "disabled":
            lines.append("独立代理未启用")
        else:
            lines.append("出口 IP 定位: 暂未获取到归属地")

        if node_name:
            lines.append(f"Clash 节点: {node_name}")

        if proxy_info.get("latency") is not None:
            lines.append(f"Google 延迟: {proxy_info['latency']} ms")

        lines.append("点击立即重测延迟与出口 IP")
        return "\n".join(lines)

    @staticmethod
    def _format_hw_metric_html(label: str, value: str) -> str:
        """硬件指标颜色分层 HTML: 标签柔和浅灰 #8b949e，数值高对比亮白 #e6edf3 (12px)"""
        return (
            f"<span style='color:#8b949e; font-size:12px;'>{html.escape(label)}</span>"
            f"&nbsp;&nbsp;"
            f"<span style='color:#e6edf3; font-size:12px; font-weight:600;'>{html.escape(value)}</span>"
        )

    @staticmethod
    def _parse_cpu_value(cpu_text: str) -> str:
        raw = str(cpu_text or "").strip()
        if not raw:
            return ""
        if raw.upper().startswith("CPU"):
            return raw[3:].strip()
        return raw

    @staticmethod
    def _parse_gpu_metrics(gpu_text: str):
        raw = str(gpu_text or "").strip()
        if not raw:
            return None
        parts = [p.strip() for p in raw.split("·") if p.strip()]
        if not parts:
            return None
        temp_part = parts[0]
        if temp_part.upper().startswith("GPU"):
            temp_part = temp_part[3:].strip()
        vram_part = parts[1] if len(parts) >= 2 else ""
        power_part = parts[2] if len(parts) >= 3 else ""
        return (temp_part, vram_part, power_part)

    def _hw_font_metrics(self, label: QLabel) -> QFontMetrics:
        f = QFont(label.font())
        f.setPixelSize(12)
        return QFontMetrics(f)

    def _format_llm_html(self, llm_text: str, avail_width: int) -> str:
        raw = str(llm_text or "⚪ 本地模型离线").strip()
        llm_fm = self._hw_font_metrics(self.lbl_llm_info)
        display = llm_fm.elidedText(raw, Qt.TextElideMode.ElideRight, max(72, avail_width))
        if display.startswith("🟢"):
            rest = display[1:].strip()
            return (
                "<span style='font-size:12px;'>🟢</span> "
                f"<span style='color:#e6edf3; font-size:12px; font-weight:500;'>{html.escape(rest)}</span>"
            )
        if display.startswith("⚪"):
            rest = display[1:].strip()
            return (
                "<span style='font-size:12px;'>⚪</span> "
                f"<span style='color:#8b949e; font-size:12px;'>{html.escape(rest)}</span>"
            )
        return f"<span style='color:#8b949e; font-size:12px;'>{html.escape(display)}</span>"

    def update_hw_info(self, hw_info: dict):
        show_hw = bool(config_mgr.get("hud", {}).get("show_hw_bar", False)) and hw_info.get("enabled", True)
        if not show_hw:
            self.hw_section.setVisible(False)
            self.hw_gpu_row.setVisible(False)
            sig = (False, False)
            if not self._is_collapsed and sig != self._last_hw_layout_sig:
                self._last_hw_layout_sig = sig
                self._relayout_after_content_change()
            else:
                self._last_hw_layout_sig = sig
            return

        self.hw_section.setVisible(True)

        # 第一行：左侧 CPU + 右侧本地模型状态
        cpu_val = self._parse_cpu_value(hw_info.get("cpu_text"))
        cpu_tip = str(hw_info.get("cpu_tooltip", "") or "")
        if cpu_val:
            self.lbl_cpu_info.setText(self._format_hw_metric_html("CPU", cpu_val))
            self.lbl_cpu_info.setToolTip(cpu_tip)
            self.lbl_cpu_info.setVisible(True)
            cpu_plain_w = self._hw_font_metrics(self.lbl_cpu_info).horizontalAdvance(f"CPU  {cpu_val}") + 8
        else:
            self.lbl_cpu_info.setVisible(False)
            cpu_plain_w = 0

        inner_w = max(240, self.width() - 52)
        avail_llm_w = max(84, inner_w - cpu_plain_w - 12)
        llm_text = str(hw_info.get("llm_text", "⚪ 本地模型离线") or "⚪ 本地模型离线")
        self.lbl_llm_info.setText(self._format_llm_html(llm_text, avail_llm_w))
        self.lbl_llm_info.setToolTip(hw_info.get("llm_tooltip", ""))

        # 第二行：GPU 温度 / 显存 / 功耗 (无 N 卡时隐藏整行)
        gpu_metrics = self._parse_gpu_metrics(hw_info.get("gpu_text"))
        gpu_tip = str(hw_info.get("gpu_tooltip", "") or "")
        has_gpu = gpu_metrics is not None
        if has_gpu:
            temp_val, vram_val, power_val = gpu_metrics
            self.lbl_gpu_temp.setText(self._format_hw_metric_html("GPU", temp_val))
            self.lbl_gpu_temp.setToolTip(gpu_tip)
            self.lbl_gpu_temp.setVisible(bool(temp_val))

            self.lbl_gpu_vram.setText(self._format_hw_metric_html("显存", vram_val))
            self.lbl_gpu_vram.setToolTip(gpu_tip)
            self.lbl_gpu_vram.setVisible(bool(vram_val))

            self.lbl_gpu_power.setText(self._format_hw_metric_html("功耗", power_val))
            self.lbl_gpu_power.setToolTip(gpu_tip)
            self.lbl_gpu_power.setVisible(bool(power_val))

            self.hw_gpu_row.setToolTip(gpu_tip)
            self.hw_gpu_row.setVisible(True)
        else:
            self.hw_gpu_row.setVisible(False)

        sig = (True, has_gpu)
        if not self._is_collapsed and sig != self._last_hw_layout_sig:
            self._last_hw_layout_sig = sig
            self._relayout_after_content_change()
        else:
            self._last_hw_layout_sig = sig

    def _relayout_after_content_change(self):
        if self.is_collapsed:
            return
        self.adjustSize()
        if self._is_edge_hidden and self._dock_edge == "top":
            screen = self._get_current_screen()
            if screen:
                geo = screen.geometry()
                self.move(self.x(), geo.top() - self.height() + 6)
        elif self._dock_edge == "right" and not self._is_edge_hidden:
            screen = self._get_current_screen()
            if screen:
                geo = screen.geometry()
                self.move(geo.x() + geo.width() - self.width(), self.y())

    def update_data(self, antigravity_data: dict, web_quota: dict, 
                    proxy_info: dict, cache_info: dict, lowest_fraction: float):
        # 1. 刷新代理指示器与当前节点
        self.update_proxy_info(proxy_info)

        # 2. 刷新 Antigravity 配额池 (使用彻底分离策略，杜绝文字重叠)
        self._clear_layout(self.ide_buckets_container)
        if not antigravity_data.get("is_running", False):
            offline_lbl = QLabel(f"💡 {antigravity_data.get('message', 'IDE 未运行')}")
            offline_lbl.setStyleSheet("color: #94a3b8; font-size: 11px; padding: 6px 0;")
            offline_lbl.setMinimumHeight(18)
            self.ide_buckets_container.addWidget(offline_lbl)
        else:
            for g in antigravity_data.get("groups", []):
                g_title = QLabel(f"• {g.get('display_name', '')}")
                g_title.setStyleSheet("color: #e2e8f0; font-size: 11px; font-weight: bold; margin-top: 4px; margin-bottom: 2px;")
                g_title.setMinimumHeight(18)
                self.ide_buckets_container.addWidget(g_title)

                for b in g.get("buckets", []):
                    b_row = QVBoxLayout()
                    b_row.setSpacing(3)
                    b_row.setContentsMargins(0, 2, 0, 2)

                    # 第一行：名称与百分比
                    info_row = QHBoxLayout()
                    info_row.setContentsMargins(0, 0, 0, 0)
                    name_lbl = QLabel(f"{b['display_name']} ({b['window']})")
                    name_lbl.setStyleSheet("color: #94a3b8; font-size: 11px; padding: 1px 0;")
                    name_lbl.setMinimumHeight(18)
                    
                    percent_lbl = QLabel(f"{b['percent']:.1f}%")
                    percent_lbl.setStyleSheet("color: #38bdf8; font-size: 11px; font-weight: bold; padding: 1px 0;")
                    percent_lbl.setMinimumHeight(18)
                    info_row.addWidget(name_lbl)
                    info_row.addStretch()
                    info_row.addWidget(percent_lbl)
                    b_row.addLayout(info_row)

                    # 第二行：进度条
                    pbar = QProgressBar()
                    pbar.setRange(0, 100)
                    pbar.setValue(int(b["percent"]))
                    pbar.setTextVisible(False)
                    pbar.setFixedHeight(7)
                    chunk_color = "#22c55e" if b["percent"] > 50 else ("#eab308" if b["percent"] >= 20 else "#ef4444")
                    pbar.setStyleSheet(f"QProgressBar::chunk {{ background-color: {chunk_color}; border-radius: 3px; }}")
                    b_row.addWidget(pbar)

                    # 第三行：倒计时与燃烧率预估 (规范格式为 约XX.X小时耗尽)
                    sub_row = QHBoxLayout()
                    sub_row.setContentsMargins(0, 0, 0, 0)
                    reset_lbl = QLabel(f"重置: {b['countdown']}")
                    reset_lbl.setStyleSheet("color: #64748b; font-size: 10px; padding: 1px 0;")
                    reset_lbl.setMinimumHeight(18)
                    sub_row.addWidget(reset_lbl)

                    if b.get("burn_rate", 0) > 0:
                        eta_val = b.get('eta_hours')
                        eta_txt = f"约{eta_val:.1f}小时耗尽" if eta_val else "消耗中"
                        burn_lbl = QLabel(f"🔥 {b['burn_rate']:.1f}%/h ({eta_txt})")
                        burn_lbl.setStyleSheet("color: #fb923c; font-size: 10px; font-weight: 500; padding: 1px 0;")
                        burn_lbl.setMinimumHeight(18)
                        sub_row.addStretch()
                        sub_row.addWidget(burn_lbl)

                    b_row.addLayout(sub_row)
                    self.ide_buckets_container.addLayout(b_row)

        # 3. 刷新 Gemini 网页版 PRO 官方真实配额 (当前用量 + 每周限额)
        self._clear_layout(self.web_bars_container)
        if not web_quota or not web_quota.get("timestamp"):
            self.lbl_web_sync_time.setText("上次同步: 未同步")
            empty_lbl = QLabel("💡 尚未同步用量，请点击右侧「同步」前往官方页面。")
            empty_lbl.setStyleSheet("color: #94a3b8; font-size: 11px; padding: 6px 0;")
            empty_lbl.setMinimumHeight(18)
            self.web_bars_container.addWidget(empty_lbl)
        else:
            diff_sec = time.time() - web_quota["timestamp"]
            if diff_sec < 60:
                sync_time_str = "刚刚"
            elif diff_sec < 3600:
                sync_time_str = f"{int(diff_sec//60)}分钟前"
            else:
                sync_time_str = f"{int(diff_sec//3600)}小时前"
            self.lbl_web_sync_time.setText(f"同步: {sync_time_str}")

            curr_pct = float(web_quota.get("current_usage_percent", 0.0))
            curr_reset = web_quota.get("current_reset_time", "正常")
            self._render_web_quota_bar("当前用量", curr_pct, curr_reset)

            week_pct = float(web_quota.get("weekly_limit_percent", 0.0))
            week_reset = web_quota.get("weekly_reset_time", "正常")
            self._render_web_quota_bar("每周限额", week_pct, week_reset)

        # 4. 刷新缓存体积
        self.lbl_cache_size.setText(f"💾 缓存: {cache_info.get('size_str', '0 B')}")

        # 5. 更新迷你摘要文本
        if lowest_fraction >= 0:
            self.lbl_mini_summary.setText(f"⚡ {lowest_fraction*100:.0f}%")
        else:
            self.lbl_mini_summary.setText("⚡ 离线")

        # 6. 数据刷新后让窗口根据内容自动调整高度
        self._relayout_after_content_change()

    def _render_web_quota_bar(self, title: str, used_pct: float, reset_time: str):
        """渲染单条网页端配额进度条"""
        row_layout = QVBoxLayout()
        row_layout.setSpacing(3)
        row_layout.setContentsMargins(0, 2, 0, 2)

        info_row = QHBoxLayout()
        info_row.setContentsMargins(0, 0, 0, 0)
        name_lbl = QLabel(title)
        name_lbl.setStyleSheet("color: #cbd5e1; font-size: 11px; font-weight: 500; padding: 1px 0;")
        name_lbl.setMinimumHeight(18)
        
        val_lbl = QLabel(f"已使用 {used_pct:.0f}%")
        val_color = "#38bdf8" if used_pct < 50 else ("#f59e0b" if used_pct < 80 else "#ef4444")
        val_lbl.setStyleSheet(f"color: {val_color}; font-size: 11px; font-weight: bold; padding: 1px 0;")
        val_lbl.setMinimumHeight(18)
        
        info_row.addWidget(name_lbl)
        info_row.addStretch()
        info_row.addWidget(val_lbl)
        row_layout.addLayout(info_row)

        pbar = QProgressBar()
        pbar.setRange(0, 100)
        pbar.setValue(int(min(100, max(0, used_pct))))
        pbar.setTextVisible(False)
        pbar.setFixedHeight(7)
        chunk_color = "#38bdf8" if used_pct < 50 else ("#f59e0b" if used_pct < 80 else "#ef4444")
        pbar.setStyleSheet(f"QProgressBar::chunk {{ background-color: {chunk_color}; border-radius: 3px; }}")
        row_layout.addWidget(pbar)

        sub_row = QHBoxLayout()
        sub_row.setContentsMargins(0, 0, 0, 0)
        reset_lbl = QLabel(f"重置时间: {reset_time}")
        reset_lbl.setStyleSheet("color: #64748b; font-size: 10px; padding: 1px 0;")
        reset_lbl.setMinimumHeight(18)
        sub_row.addWidget(reset_lbl)
        row_layout.addLayout(sub_row)

        self.web_bars_container.addLayout(row_layout)

    def _clear_layout(self, layout):
        """物理移除并解绑父节点，彻底杜绝重叠重影渲染"""
        while layout.count():
            item = layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
            elif item.layout() is not None:
                self._clear_layout(item.layout())

    # -------------------------------------------------------------
    # 按钮槽函数 (带终端日志)
    # -------------------------------------------------------------
    def _on_close_clicked(self):
        print("[HUD] ✕ 按钮点击 → 隐藏浮窗到托盘")
        self.hide()

    # -------------------------------------------------------------
    # 极简迷你条折叠 / 展开切换
    # -------------------------------------------------------------
    def toggle_collapse(self, force_collapse=None):
        if force_collapse is True:
            self._is_collapsed = True
        elif force_collapse is False:
            self._is_collapsed = False
        else:
            self._is_collapsed = not self._is_collapsed
        self.is_collapsed = self._is_collapsed

        # 解除所有尺寸约束以允许自由调整
        self.setMinimumSize(0, 0)
        self.setMaximumSize(16777215, 16777215)

        hud_cfg = config_mgr.get("hud", {})
        target_w = hud_cfg.get("width", 360)

        if self._is_collapsed:
            print("[HUD] — 按钮点击 → 折叠为迷你条")
            # 切换为极简迷你条：隐藏下方详细卡片与设置按钮，仅保留顶栏，使用简短标题防止截断
            self.lbl_title.setText("HUD")
            self._render_proxy_indicator()
            self.content_widget.setVisible(False)
            self.btn_settings.setVisible(False)
            self.lbl_mini_summary.setVisible(True)
            self.btn_collapse.setText("▢")
            self.btn_collapse.setToolTip("展开为完整视图")

            # 临时放开窗口的最小高度限制再调整尺寸，使窗口真正缩成迷你顶栏
            self.setMinimumHeight(0)
            self.setMaximumHeight(16777215)
            self.setFixedWidth(285)
            self.adjustSize()
        else:
            print("[HUD] — 按钮点击 → 展开为完整视图")
            # 恢复完整详细卡片视图
            self.lbl_title.setText("GeminiQuotaHUD")
            self._render_proxy_indicator()
            self.lbl_mini_summary.setVisible(False)
            self.btn_settings.setVisible(True)
            self.content_widget.setVisible(True)
            self.btn_collapse.setText("—")
            self.btn_collapse.setToolTip("折叠为迷你条")

            # 只固定宽度，高度由内容自然撑开
            self.setMinimumHeight(0)
            self.setMaximumHeight(16777215)
            self.setFixedWidth(target_w)
            self.adjustSize()

        if self._is_edge_hidden:
            self._pop_out_from_edge(animate=False)
        elif self._dock_edge == "right":
            screen = self._get_current_screen()
            if screen:
                geo = screen.geometry()
                self.move(geo.x() + geo.width() - self.width(), self.y())

        self._save_position()
        self.toggle_mini_signal.emit(self._is_collapsed)

    def set_click_through(self, enable: bool):
        self._click_through_active = enable
        if enable:
            self._edge_hide_timer.stop()
            if self._is_edge_hidden:
                self._pop_out_from_edge(animate=False)
        set_window_click_through(int(self.winId()), enable)

    # -------------------------------------------------------------
    # 贴边自动隐藏 (支持屏幕顶部 & 最右侧边缘吸附、0.6s 缩进留 6px 提示条、悬停弹回)
    # -------------------------------------------------------------
    def _get_current_screen(self):
        screen = QGuiApplication.screenAt(self.frameGeometry().center())
        if screen is None:
            screen = self.screen() or QGuiApplication.primaryScreen()
        return screen

    def _check_edge_dock(self, snap: bool = True):
        if not self._edge_hide_enabled:
            self._dock_edge = None
            return
        screen = self._get_current_screen()
        if not screen:
            return
        geo = screen.geometry()
        screen_right = geo.x() + geo.width()
        screen_bottom = geo.y() + geo.height()

        dist_top = self.y() - geo.top()
        win_right = self.x() + self.width()
        dist_right = screen_right - win_right

        near_top = (-24 <= dist_top <= 10)
        near_right = (-24 <= dist_right <= 10)

        if near_top and near_right:
            dock = "top" if abs(dist_top) <= abs(dist_right) else "right"
        elif near_top:
            dock = "top"
        elif near_right:
            dock = "right"
        else:
            self._dock_edge = None
            self._is_edge_hidden = False
            self._edge_hide_timer.stop()
            self._edge_peek_timer.stop()
            self.card_frame.setStyleSheet("")
            return

        self._dock_edge = dock
        if snap:
            if dock == "top":
                snapped_x = max(geo.x(), min(self.x(), screen_right - self.width()))
                self.move(snapped_x, geo.top())
            else:
                snapped_y = max(geo.y(), min(self.y(), screen_bottom - self.height()))
                self.move(screen_right - self.width(), snapped_y)
            self._expanded_pos = self.pos()

    def _slide_to_edge(self):
        if (not self._edge_hide_enabled or not self._dock_edge or
                self._is_edge_hidden or not self.drag_position.isNull() or
                self._click_through_active or not self.isVisible()):
            return
        if self.frameGeometry().contains(QCursor.pos()):
            return

        screen = self._get_current_screen()
        if not screen:
            return
        geo = screen.geometry()
        self._expanded_pos = self.pos()

        if self._dock_edge == "top":
            target = QPoint(self.x(), geo.top() - self.height() + 6)
        else:
            target = QPoint(geo.x() + geo.width() - 6, self.y())

        self._is_edge_hidden = True
        self.card_frame.setStyleSheet(
            "#CardFrame { background-color: rgba(15, 23, 42, 0.96); "
            "border: 1px solid rgba(56, 189, 248, 0.65); border-radius: 12px; }"
        )
        self._edge_anim.stop()
        self._edge_anim.setDuration(220)
        self._edge_anim.setStartValue(self.pos())
        self._edge_anim.setEndValue(target)
        self._edge_anim.start()
        self._edge_peek_timer.start()

    def _pop_out_from_edge(self, animate: bool = True):
        self._edge_peek_timer.stop()
        self._edge_hide_timer.stop()
        if not self._is_edge_hidden:
            return
        screen = self._get_current_screen()
        if not screen:
            self._is_edge_hidden = False
            self.card_frame.setStyleSheet("")
            return
        geo = screen.geometry()
        if self._dock_edge == "top":
            target = QPoint(self.x(), geo.top())
        elif self._dock_edge == "right":
            target = QPoint(geo.x() + geo.width() - self.width(), self.y())
        else:
            target = self._expanded_pos or self.pos()

        self._is_edge_hidden = False
        self.card_frame.setStyleSheet("")
        self._edge_anim.stop()
        if animate:
            self._edge_anim.setDuration(180)
            self._edge_anim.setStartValue(self.pos())
            self._edge_anim.setEndValue(target)
            self._edge_anim.start()
        else:
            self.move(target)

    def _check_edge_peek_hover(self):
        if not self._is_edge_hidden or not self._edge_hide_enabled:
            self._edge_peek_timer.stop()
            return
        screen = self._get_current_screen()
        if not screen:
            return
        geo = screen.geometry()
        cursor = QCursor.pos()
        if self._dock_edge == "top":
            in_strip = (self.x() <= cursor.x() <= self.x() + self.width() and
                        geo.top() <= cursor.y() <= geo.top() + 8)
        elif self._dock_edge == "right":
            screen_right = geo.x() + geo.width()
            in_strip = (screen_right - 8 <= cursor.x() <= screen_right and
                        self.y() <= cursor.y() <= self.y() + self.height())
        else:
            in_strip = False

        if in_strip or self.frameGeometry().contains(cursor):
            self._pop_out_from_edge(animate=True)

    def set_edge_hide(self, enable: bool):
        self._edge_hide_enabled = bool(enable)
        print(f"[HUD] 贴边自动隐藏 → {'开启' if self._edge_hide_enabled else '关闭'}")
        if not self._edge_hide_enabled:
            self._edge_hide_timer.stop()
            self._edge_peek_timer.stop()
            if self._is_edge_hidden:
                self._pop_out_from_edge(animate=True)
            self._dock_edge = None
            self.card_frame.setStyleSheet("")
        else:
            self._check_edge_dock(snap=True)
            if self._dock_edge and not self.frameGeometry().contains(QCursor.pos()):
                self._edge_hide_timer.start()
        self._save_position()

    # -------------------------------------------------------------
    # 不透明度统一更新与滚轮调节 (顶部标题栏区域，步进 5%，范围 30%~100%)
    # -------------------------------------------------------------
    def get_opacity(self) -> float:
        return self._opacity

    def set_opacity(self, opacity: float, persist: bool = False, emit_changed: bool = True):
        """统一更新主浮窗不透明度（设置滑块预览、回滚与顶栏滚轮共用）"""
        new_opacity = round(max(self.MIN_OPACITY, min(self.MAX_OPACITY, float(opacity))), 2)
        changed = (new_opacity != self._opacity)
        self._opacity = new_opacity
        self.setWindowOpacity(self._opacity)
        if persist:
            self._opacity_save_timer.start()
        else:
            self._opacity_save_timer.stop()
        if changed and emit_changed:
            self.opacity_changed.emit(self._opacity)

    def wheelEvent(self, event):
        pos_y = event.position().toPoint().y()
        header_bottom = self.header_layout.geometry().bottom() + 4
        if self._is_collapsed or pos_y <= header_bottom:
            delta = event.angleDelta().y()
            if delta != 0:
                step = 0.05 if delta > 0 else -0.05
                prev_opacity = self._opacity
                self.set_opacity(self._opacity + step, persist=True, emit_changed=True)
                if self._opacity != prev_opacity:
                    print(f"[HUD] 滚轮调节透明度 → {int(round(self._opacity * 100))}%")
                event.accept()
                return
        super().wheelEvent(event)

    def enterEvent(self, event):
        self._edge_hide_timer.stop()
        if self._is_edge_hidden:
            self._pop_out_from_edge(animate=True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        if (self._edge_hide_enabled and self._dock_edge is not None and
                not self._is_edge_hidden and self.drag_position.isNull() and
                not self._click_through_active):
            if not self.frameGeometry().contains(QCursor.pos()):
                self._edge_hide_timer.start()
        super().leaveEvent(event)

    def get_anchor_geometry(self) -> QRect:
        """返回用于弹窗智能排布的主浮窗参考矩形（贴边隐藏时取展开态位置）"""
        if self._is_edge_hidden and self._expanded_pos is not None:
            return QRect(self._expanded_pos, self.size())
        return self.frameGeometry()

    def _schedule_raise_popups(self):
        QTimer.singleShot(0, self.activated_or_raised.emit)

    def changeEvent(self, event):
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            self._schedule_raise_popups()
        super().changeEvent(event)

    def showEvent(self, event):
        if self._is_edge_hidden:
            self._pop_out_from_edge(animate=False)
        self._schedule_raise_popups()
        super().showEvent(event)

    def hideEvent(self, event):
        self._edge_hide_timer.stop()
        self._edge_peek_timer.stop()
        super().hideEvent(event)

    # -------------------------------------------------------------
    # 鼠标拖拽：只有点在非交互子控件区域才启动拖拽
    # -------------------------------------------------------------
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            # 检查点击位置是否命中了某个可交互子控件 (QPushButton 等)
            child = self.childAt(event.position().toPoint())
            if isinstance(child, QPushButton):
                # 放行给子按钮处理，不启动拖拽
                event.ignore()
                return
            self._edge_hide_timer.stop()
            self._edge_anim.stop()
            self.drag_position = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self._schedule_raise_popups()
            event.accept()

    def mouseMoveEvent(self, event):
        if event.buttons() == Qt.MouseButton.LeftButton and not self.drag_position.isNull():
            self.move(event.globalPosition().toPoint() - self.drag_position)
            event.accept()

    def mouseReleaseEvent(self, event):
        was_dragging = not self.drag_position.isNull()
        self.drag_position = QPoint()
        if was_dragging:
            self._check_edge_dock(snap=True)
            if (self._dock_edge and self._edge_hide_enabled and
                    not self._click_through_active and
                    not self.frameGeometry().contains(QCursor.pos())):
                self._edge_hide_timer.start()
        self._save_position()
        event.accept()
