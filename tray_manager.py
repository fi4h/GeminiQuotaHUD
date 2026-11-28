"""
GeminiQuotaHUD - 系统托盘管理器 (System Tray Manager)
负责：
1. 根据最低配额动态生成变色图标 (绿/黄/红/灰)
2. 托盘右键菜单 (显隐切换、折叠迷你条、鼠标穿透开关、导出油猴脚本、设置面板、打开缓存、退出)
3. 智能低水位与回满系统原生弹窗通知
"""

from PySide6.QtCore import Qt, Signal, QObject, QRectF
from PySide6.QtGui import QIcon, QPixmap, QPainter, QColor, QFont, QPen
from PySide6.QtWidgets import QSystemTrayIcon, QMenu
from cache_helper import open_cache_folder
from userscript_generator import generate_userscript, USERSCRIPT_FILE
from config_manager import config_mgr
import os
import winsound


class TrayManager(QObject):
    toggle_hud_requested = Signal()
    toggle_mini_requested = Signal()
    open_chart_requested = Signal()
    settings_requested = Signal()
    exit_requested = Signal()
    click_through_toggled = Signal(bool)
    edge_hide_toggled = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.tray_icon = QSystemTrayIcon(parent)
        self.menu = QMenu()
        self._init_menu()
        self.tray_icon.setContextMenu(self.menu)
        self.tray_icon.activated.connect(self._on_activated)
        
        # 初始灰色托盘图标 (未就绪状态)
        self.update_tray_icon(-1.0)
        self.tray_icon.show()

    def _init_menu(self):
        # 1. 显隐浮窗
        self.act_toggle_hud = self.menu.addAction("🖥️ 显示 / 隐藏浮窗")
        self.act_toggle_hud.triggered.connect(self.toggle_hud_requested.emit)

        # 2. 折叠迷你条
        self.act_toggle_mini = self.menu.addAction("📌 折叠 / 展开迷你条")
        self.act_toggle_mini.triggered.connect(self.toggle_mini_requested.emit)

        # 3. 24h 消耗曲线
        self.act_open_chart = self.menu.addAction("📈 查看 24h 消耗曲线")
        self.act_open_chart.triggered.connect(self.open_chart_requested.emit)

        # 4. 鼠标穿透开关
        self.act_click_through = self.menu.addAction("🖱️ 鼠标穿透 (点击穿透)")
        self.act_click_through.setCheckable(True)
        self.act_click_through.toggled.connect(self.click_through_toggled.emit)

        # 4. 贴边自动隐藏开关
        self.act_edge_hide = self.menu.addAction("🧲 贴边自动隐藏")
        self.act_edge_hide.setCheckable(True)
        self.act_edge_hide.setChecked(config_mgr.get("hud", {}).get("edge_hide", True))
        self.act_edge_hide.toggled.connect(self.edge_hide_toggled.emit)

        self.menu.addSeparator()

        # 4. 导出油猴脚本
        self.act_export_script = self.menu.addAction("📜 导出/查看已填密油猴脚本")
        self.act_export_script.triggered.connect(self._export_script)

        # 5. 打开缓存文件夹
        self.act_open_cache = self.menu.addAction("📂 打开 Antigravity 缓存目录")
        self.act_open_cache.triggered.connect(lambda: open_cache_folder())

        # 6. 设置面板
        self.act_settings = self.menu.addAction("⚙️ 设置面板")
        self.act_settings.triggered.connect(self.settings_requested.emit)

        self.menu.addSeparator()

        # 7. 退出
        self.act_exit = self.menu.addAction("❌ 退出程序")
        self.act_exit.triggered.connect(self.exit_requested.emit)

    def update_tray_icon(
        self,
        lowest_fraction: float,
        label_override: str = "",
        source_label: str = "",
    ):
        """
        动态绘制透明背景发光进度圆环图标：
        - lowest_fraction < 0: 灰色 (#64748b, 未就绪/离线)
        - lowest_fraction > 0.50: 绿色 (#22c55e)
        - lowest_fraction >= 0.20: 黄色 (#f59e0b)
        - lowest_fraction < 0.20: 红色 (#ef4444)
        """
        size = 64
        pix = QPixmap(size, size)
        pix.fill(Qt.GlobalColor.transparent)

        painter = QPainter(pix)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        if lowest_fraction < 0:
            ring_color = QColor("#64748b")
            pct_val = 0.0
            label_text = label_override or "OFF"
            desc = source_label or "Antigravity IDE 未运行"
            tooltip = f"GeminiQuotaHUD - {desc}"
        else:
            pct_val = min(1.0, max(0.0, float(lowest_fraction)))
            pct_int = max(0, min(100, int(round(pct_val * 100.0))))
            label_text = label_override or f"{pct_int}"
            pct_display = f"{pct_val * 100:.1f}%" if abs(pct_val * 100.0 - pct_int) >= 0.05 else f"{pct_int}%"
            src_prefix = f"{source_label} · " if source_label else ""

            if pct_val > 0.50:
                ring_color = QColor("#22c55e")
                status_word = "充沛"
            elif pct_val >= 0.20:
                ring_color = QColor("#f59e0b")
                status_word = "注意"
            else:
                ring_color = QColor("#ef4444")
                status_word = "极低警报"

            tooltip = f"GeminiQuotaHUD - {src_prefix}{status_word} ({pct_display})"

        margin = 7.0
        ring_rect = QRectF(margin, margin, size - 2 * margin, size - 2 * margin)

        # 1. 柔和半透明圆环底轨
        track_pen = QPen(QColor(255, 255, 255, 42), 5.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(track_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(ring_rect)

        # 2. 外圈发光进度弧
        if lowest_fraction >= 0 and pct_val > 0:
            start_angle = 90 * 16
            span_angle = -int(round(pct_val * 360 * 16))

            # 外层柔光晕
            glow_outer = QColor(ring_color)
            glow_outer.setAlpha(55)
            painter.setPen(QPen(glow_outer, 11.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawArc(ring_rect, start_angle, span_angle)

            # 内层辉光
            glow_inner = QColor(ring_color)
            glow_inner.setAlpha(115)
            painter.setPen(QPen(glow_inner, 8.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawArc(ring_rect, start_angle, span_angle)

            # 主体高饱和进度弧
            painter.setPen(QPen(ring_color, 5.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawArc(ring_rect, start_angle, span_angle)
        elif lowest_fraction < 0:
            offline_color = QColor(ring_color)
            offline_color.setAlpha(150)
            painter.setPen(QPen(offline_color, 5.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawEllipse(ring_rect)

        # 3. 居中绘制干净加粗白色数字
        font = QFont("Segoe UI")
        font.setWeight(QFont.Weight.Bold)
        font.setPixelSize(18 if len(label_text) >= 3 else 24)
        painter.setFont(font)
        painter.setPen(QColor("#ffffff"))
        painter.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, label_text)
        painter.end()

        icon = QIcon(pix)
        self.tray_icon.setIcon(icon)
        self.tray_icon.setToolTip(tooltip)

    def play_alert_sound(self):
        """播放 Windows 内置轻提示音 (零外部音频依赖)"""
        try:
            winsound.MessageBeep(winsound.MB_OK)
        except Exception:
            pass

    def show_message(self, title: str, message: str, is_warning: bool = False, play_sound: bool = False):
        """弹出系统原生通知气泡 (可选播放轻提示音)"""
        if play_sound:
            self.play_alert_sound()
        icon_type = QSystemTrayIcon.MessageIcon.Warning if is_warning else QSystemTrayIcon.MessageIcon.Information
        self.tray_icon.showMessage(title, message, icon_type, 5000)

    def _on_activated(self, reason):
        """双击或单击托盘图标切换浮窗显隐"""
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.toggle_hud_requested.emit()

    def _export_script(self):
        """生成并用记事本或资源管理器展示油猴脚本"""
        generate_userscript()
        if USERSCRIPT_FILE.exists():
            try:
                os.startfile(USERSCRIPT_FILE.parent)
                self.show_message("📜 油猴脚本已导出", f"脚本位于: {USERSCRIPT_FILE}\n已在文件夹中为您定位。")
            except Exception as e:
                print(f"[TrayManager] 打开油猴脚本目录失败: {e}")
