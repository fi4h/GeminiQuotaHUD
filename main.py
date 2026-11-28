"""
GeminiQuotaHUD - Windows 桌面监测小工具主程序入口
集成：
1. PySide6 应用程序生命周期 (常驻后台、系统托盘、无边框半透明 HUD)
2. 本地 HTTP 接收服务 (http.server.ThreadingHTTPServer 127.0.0.1:17890)
3. 后台配额采集与测速 Worker
4. 全局热键 (Alt+J)、鼠标穿透与前台全屏自动避让
"""

import sys
import os
import struct
import signal


def _ensure_stdio():
    """在 --windowed 无控制台打包或 pythonw 启动模式下兜底 stdout/stderr，防止 print() 崩溃"""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8", errors="replace")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8", errors="replace")


_ensure_stdio()

from typing import Optional, Tuple
from PySide6.QtCore import (
    QTimer, QObject, Signal, Qt, QAbstractNativeEventFilter,
    QPoint, QRect, QSize
)
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtWidgets import QApplication, QDialog

from config_manager import config_mgr
from database import db
from receiver_server import receiver_server
from userscript_generator import generate_userscript
from quota_worker import QuotaWorker
from hud_window import HUDWindow
from tray_manager import TrayManager
from settings_dialog import SettingsDialog
from chart_dialog import QuotaChartDialog
from win32_helper import GlobalHotkeyThread, is_foreground_fullscreen

WM_HOTKEY = 0x0312


def _find_ide_bucket_fraction(antigravity_data: dict, mode: str) -> float:
    """从 Antigravity 配额数据中检索指定 5h 模型池剩余比例"""
    for g in antigravity_data.get("groups", []) or []:
        g_low = str(g.get("display_name", "") or "").lower()
        for b in g.get("buckets", []) or []:
            b_id_low = str(b.get("bucket_id", "") or "").lower()
            b_name_low = str(b.get("display_name", "") or "").lower()
            win_low = str(b.get("window", "") or "").lower()
            is_5h = ("5h" in b_id_low) or ("5h" in win_low) or ("5h" in b_name_low)
            if not is_5h:
                continue
            if mode == "ide_gemini_5h":
                if "gemini" in b_id_low or "gemini" in g_low or "gemini" in b_name_low:
                    return float(b.get("remaining_fraction", -1.0))
            elif mode == "ide_claude_5h":
                if ("3p" in b_id_low or "claude" in g_low or "gpt" in g_low or
                        "claude" in b_name_low or "gpt" in b_name_low):
                    return float(b.get("remaining_fraction", -1.0))
    return -1.0


def resolve_tray_metric(
    source: str,
    antigravity_data: dict,
    web_summary: dict,
    lowest_fraction: float,
) -> Tuple[float, str, str]:
    """
    根据用户配置的托盘数据源计算托盘圆环比例、展示文字与 Tooltip 源描述。
    返回: (fraction_0_to_1_or_neg, label_override, source_label)
    """
    src = (source or "web_current").strip()

    if src == "ide_lowest":
        if lowest_fraction >= 0:
            return float(lowest_fraction), "", "Antigravity IDE 最低剩余"
        return -1.0, "OFF", "Antigravity IDE 未运行"

    if src == "ide_gemini_5h":
        if antigravity_data.get("is_running"):
            frac = _find_ide_bucket_fraction(antigravity_data, "ide_gemini_5h")
            if frac >= 0:
                return frac, "", "IDE Gemini 5h 剩余"
            return -1.0, "--", "IDE Gemini 5h 暂不可用"
        return -1.0, "OFF", "Antigravity IDE 未运行"

    if src == "ide_claude_5h":
        if antigravity_data.get("is_running"):
            frac = _find_ide_bucket_fraction(antigravity_data, "ide_claude_5h")
            if frac >= 0:
                return frac, "", "IDE Claude/GPT 5h 剩余"
            return -1.0, "--", "IDE Claude/GPT 5h 暂不可用"
        return -1.0, "OFF", "Antigravity IDE 未运行"

    # 默认: web_current (Gemini 网页版当前剩余额度)
    has_web = bool(
        web_summary
        and web_summary.get("timestamp")
        and web_summary.get("current_usage_percent") is not None
    )
    if has_web:
        used_pct = float(web_summary.get("current_usage_percent", 0.0))
        rem_pct = max(0, min(100, round(100.0 - used_pct)))
        return rem_pct / 100.0, str(rem_pct), "Gemini 网页版当前剩余"

    if lowest_fraction >= 0:
        return float(lowest_fraction), "", "网页未同步 · 回退 IDE 最低剩余"
    return -1.0, "--", "等待网页或 IDE 配额同步"


class HotkeySignalBridge(QObject):
    """用于在后台热键线程与 Qt 主线程界面之间安全传递信号"""
    hotkey_triggered = Signal()


class HotkeyNativeFilter(QAbstractNativeEventFilter):
    """
    Qt 原生事件过滤器，监听 WM_HOTKEY 消息。
    作为线程级 RegisterHotKey 的补充：当热键线程收到消息时通过
    signal/slot 跨线程传递；此 filter 也能捕获主线程消息循环中的 WM_HOTKEY。
    """
    def __init__(self, hotkey_id: int, bridge: HotkeySignalBridge):
        super().__init__()
        self.hotkey_id = hotkey_id
        self.bridge = bridge

    def nativeEventFilter(self, event_type, message):
        # PySide6 on Windows: event_type == b'windows_generic_MSG'
        if event_type == b'windows_generic_MSG':
            try:
                # message is a sip.voidptr; read MSG struct
                # MSG: HWND(8) + UINT(4) + WPARAM(8) + LPARAM(8) ...
                msg_bytes = bytes(message)
                ptr_size = struct.calcsize('P')  # 8 on 64-bit
                # offset: hwnd(ptr_size) -> message starts at ptr_size
                msg_id = struct.unpack_from('I', msg_bytes, ptr_size)[0]
                if msg_id == WM_HOTKEY:
                    wparam = struct.unpack_from('P', msg_bytes, ptr_size + 4)[0]
                    if wparam == self.hotkey_id:
                        print(f"[NativeFilter] 🔔 WM_HOTKEY 捕获 (id={self.hotkey_id})")
                        self.bridge.hotkey_triggered.emit()
                        return True, 0
            except Exception:
                pass
        return False, 0


def compute_popup_position(
    popup_size: QSize,
    anchor_rect: Optional[QRect],
    avail_rect: QRect,
    gap: int = 12,
) -> QPoint:
    """
    计算非模态弹窗的智能不重叠坐标：
    优先放在主浮窗左侧或右侧不重叠处；若两侧空间均不足或主浮窗隐藏，则在屏幕可用区域居中。
    """
    pop_w = max(1, popup_size.width())
    pop_h = max(1, popup_size.height())
    avail_left = avail_rect.x()
    avail_top = avail_rect.y()
    avail_right = avail_rect.x() + avail_rect.width()
    avail_bottom = avail_rect.y() + avail_rect.height()

    max_x = max(avail_left, avail_right - pop_w)
    max_y = max(avail_top, avail_bottom - pop_h)

    if anchor_rect is not None and anchor_rect.isValid():
        hud_left = anchor_rect.x()
        hud_right = anchor_rect.x() + anchor_rect.width()
        space_left = hud_left - avail_left
        space_right = avail_right - hud_right
        needed = pop_w + gap

        can_left = space_left >= needed
        can_right = space_right >= needed

        if can_left or can_right:
            if can_left and can_right:
                place_right = space_right >= space_left
            else:
                place_right = can_right

            x = (hud_right + gap) if place_right else (hud_left - gap - pop_w)
            x = max(avail_left, min(x, max_x))
            y = max(avail_top, min(anchor_rect.y(), max_y))
            return QPoint(x, y)

    center_x = avail_left + max(0, (avail_rect.width() - pop_w) // 2)
    center_y = avail_top + max(0, (avail_rect.height() - pop_h) // 2)
    return QPoint(max(avail_left, min(center_x, max_x)), max(avail_top, min(center_y, max_y)))


class ApplicationController(QObject):
    def __init__(self, app: QApplication):
        super().__init__()
        self.app = app
        self._auto_hidden_by_fullscreen = False

        # 1. 确保最新油猴脚本生成
        generate_userscript()

        # 2. 启动本地后台 HTTP 接收服务 (127.0.0.1:17890)
        receiver_server.start(daemon=True)

        # 3. 初始化主界面与托盘组件
        self.hud = HUDWindow()
        self.tray = TrayManager()
        self.settings_dlg = SettingsDialog(self.hud)
        self.chart_dlg = None

        self._latest_antigravity = {}
        self._latest_web_summary = db.get_latest_web_quota_snapshot() or {}
        self._latest_lowest_fraction = -1.0
        self._refresh_tray_icon()

        # 4. 初始化数据采集 Worker
        self.worker = QuotaWorker()
        self.worker.data_updated.connect(self._on_data_updated)
        self.worker.hw_updated.connect(self.hud.update_hw_info)
        self.worker.proxy_updated.connect(self.hud.update_proxy_info)
        self.worker.notify_requested.connect(self.tray.show_message)
        self.worker.alert_requested.connect(self.tray.show_message)

        # 5. 连接交互信号
        self.tray.toggle_hud_requested.connect(self._toggle_hud_visibility)
        self.tray.toggle_mini_requested.connect(self.hud.toggle_collapse)
        self.tray.open_chart_requested.connect(self._show_chart_dialog)
        self.tray.click_through_toggled.connect(self.hud.set_click_through)
        self.tray.edge_hide_toggled.connect(self.hud.set_edge_hide)
        self.tray.settings_requested.connect(self._open_settings_dialog)
        self.tray.exit_requested.connect(self.quit_app)
        self.hud.settings_requested.connect(self._open_settings_dialog)
        self.hud.proxy_retest_requested.connect(self.worker.retest_proxy_async)
        self.hud.open_chart_requested.connect(self._show_chart_dialog)
        self.hud.activated_or_raised.connect(self._raise_open_popups)
        self.hud.opacity_changed.connect(self._on_hud_opacity_changed)

        self.settings_dlg.settings_saved.connect(self._on_settings_saved)
        self.settings_dlg.test_alert_requested.connect(self._on_test_alert)
        self.settings_dlg.opacity_preview_changed.connect(self._on_opacity_preview_changed)

        # 6. 设置全局热键
        self.hotkey_bridge = HotkeySignalBridge()
        self.hotkey_bridge.hotkey_triggered.connect(self._toggle_hud_visibility)

        # 安装原生事件过滤器以在 Qt 消息循环中也能捕获 WM_HOTKEY
        self.native_filter = HotkeyNativeFilter(1001, self.hotkey_bridge)
        self.app.installNativeEventFilter(self.native_filter)

        self.hotkey_thread = None
        self._start_hotkey_listener()

        # 7. 定时数据刷新定时器 (默认 30 秒，后台线程非阻塞执行)
        self.poll_timer = QTimer(self)
        self.poll_timer.timeout.connect(self.worker.run_once_async)
        self.poll_timer.start(30000)

        # 8. 全屏避让检测定时器 (每 2 秒检测一次前台应用是否全屏)
        self.fullscreen_timer = QTimer(self)
        self.fullscreen_timer.timeout.connect(self._check_fullscreen_avoidance)
        self.fullscreen_timer.start(2000)

        # 9. 启动显卡 & 本地模型 4 秒后台监控线程，并显示浮窗触发首次刷新
        self.worker.start_hw_monitor()
        self.hud.show()
        QTimer.singleShot(100, self.worker.run_once_async)

    def _toggle_hud_visibility(self):
        """显隐切换"""
        if self.hud.isVisible():
            self.hud.hide()
            print("[HUD] 热键/托盘 → 隐藏浮窗")
        else:
            self.hud.show()
            self.hud.raise_()
            self.hud.activateWindow()
            print("[HUD] 热键/托盘 → 显示浮窗")

    def _start_hotkey_listener(self):
        """启动或重置全局热键监听线程"""
        if self.hotkey_thread:
            try:
                self.hotkey_thread.stop()
            except Exception:
                pass
        hotkey_str = config_mgr.get("hotkey", {}).get("toggle_hud", "Alt+J")
        self.hotkey_thread = GlobalHotkeyThread(
            hotkey_str,
            lambda: self.hotkey_bridge.hotkey_triggered.emit()
        )
        self.hotkey_thread.start()

    def _raise_open_popups(self):
        """主浮窗被点击、显示或激活时，确保已打开的非模态弹窗始终位于主浮窗上方"""
        popups = [d for d in (self.settings_dlg, self.chart_dlg) if d is not None and d.isVisible()]
        if not popups or any(d.isActiveWindow() for d in popups):
            return
        for dlg in popups:
            dlg.raise_()

    def _get_popup_screen_and_anchor(self):
        """获取智能排布参考矩形与所在屏幕可用区"""
        if self.hud and self.hud.isVisible():
            anchor = self.hud.get_anchor_geometry()
            screen = (
                QGuiApplication.screenAt(anchor.center())
                or self.hud.screen()
                or QGuiApplication.primaryScreen()
            )
            return anchor, (screen.availableGeometry() if screen else QRect(0, 0, 1920, 1080))
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        return None, (screen.availableGeometry() if screen else QRect(0, 0, 1920, 1080))

    @staticmethod
    def _estimate_dialog_outer_size(dialog: QDialog) -> QSize:
        dialog.ensurePolished()
        if not (dialog.windowFlags() & Qt.WindowType.FramelessWindowHint):
            dialog.adjustSize()
        fg = dialog.frameGeometry()
        sz = dialog.size()
        hint = dialog.sizeHint()
        w = max(fg.width(), sz.width(), hint.width())
        h = max(fg.height(), sz.height(), hint.height())
        if not (dialog.windowFlags() & Qt.WindowType.FramelessWindowHint):
            extra_h = fg.height() - sz.height()
            if extra_h <= 0:
                h += 34
        return QSize(w, h)

    def _show_non_modal_popup(self, dialog: QDialog):
        """统一非模态置顶单例显示：智能定位并唤至最前"""
        if dialog.isVisible():
            if dialog.isMinimized():
                dialog.showNormal()
            dialog.raise_()
            dialog.activateWindow()
            return

        anchor, avail = self._get_popup_screen_and_anchor()
        outer_size = self._estimate_dialog_outer_size(dialog)
        pos = compute_popup_position(outer_size, anchor, avail)
        dialog.move(pos)
        dialog.show()

        # 首次显示后按真实外框尺寸微调垂直边界，确保不被任务栏遮挡
        real_fg = dialog.frameGeometry()
        avail_top = avail.y()
        avail_bottom = avail.y() + avail.height()
        clamped_y = max(avail_top, min(dialog.y(), max(avail_top, avail_bottom - real_fg.height())))
        if clamped_y != dialog.y():
            dialog.move(dialog.x(), clamped_y)

        dialog.raise_()
        dialog.activateWindow()

    def _on_opacity_preview_changed(self, opacity: float):
        """设置滑块拖动预览或取消回滚时，直接同步主浮窗不透明度（暂不落盘）"""
        self.hud.set_opacity(opacity, persist=False, emit_changed=False)

    def _on_hud_opacity_changed(self, opacity: float):
        """主浮窗顶栏滚轮调节透明度时，双向同步设置面板滑块"""
        if self.settings_dlg.isVisible():
            self.settings_dlg.set_opacity_value(opacity)

    def _open_settings_dialog(self):
        """打开设置面板（非模态单例显示，避免锁定主浮窗并防止重复多开）"""
        if not self.settings_dlg.isVisible():
            self.settings_dlg._load_values(current_opacity=self.hud.get_opacity())
        self._show_non_modal_popup(self.settings_dlg)

    def _on_settings_saved(self):
        """设置更新回调：重置热键与穿透并立刻刷新"""
        self._start_hotkey_listener()
        hud_cfg = config_mgr.get("hud", {})
        enable_ct = hud_cfg.get("click_through", False)
        self.hud.set_click_through(enable_ct)
        self.hud.set_opacity(hud_cfg.get("opacity", self.hud.get_opacity()), persist=False, emit_changed=False)
        self.tray.act_click_through.setChecked(enable_ct)
        self._refresh_tray_icon()
        self.worker.sync_hw_monitor()
        self.worker.run_once_async()

    def _show_chart_dialog(self):
        """打开或聚焦 24 小时消耗曲线弹窗（非模态置顶单例）"""
        if self.chart_dlg is None:
            self.chart_dlg = QuotaChartDialog(self.hud)
        else:
            self.chart_dlg.refresh_data()
        self._show_non_modal_popup(self.chart_dlg)

    def _on_test_alert(self, play_sound: bool):
        """设置面板点击测试提醒与音效"""
        self.tray.show_message(
            "🔔 GeminiQuotaHUD 测试提醒",
            "通知弹窗与 Windows 轻提示音工作正常！",
            is_warning=False,
            play_sound=play_sound
        )

    def _refresh_tray_icon(self):
        """按当前配置的托盘显示源刷新系统托盘进度圆环"""
        hud_cfg = config_mgr.get("hud", {})
        source = hud_cfg.get("tray_metric_source") or config_mgr.get("tray_metric_source") or "web_current"
        frac, label_override, source_label = resolve_tray_metric(
            source,
            self._latest_antigravity,
            self._latest_web_summary,
            self._latest_lowest_fraction,
        )
        self.tray.update_tray_icon(frac, label_override=label_override, source_label=source_label)

    def _on_data_updated(self, antigravity_data, web_summary, proxy_info, cache_info, lowest_fraction):
        """Worker 采集完成，更新 HUD 与托盘图标"""
        self._latest_antigravity = antigravity_data or {}
        self._latest_web_summary = web_summary or {}
        self._latest_lowest_fraction = lowest_fraction
        self.hud.update_data(antigravity_data, web_summary, proxy_info, cache_info, lowest_fraction)
        self._refresh_tray_icon()
        if self.chart_dlg and self.chart_dlg.isVisible():
            self.chart_dlg.refresh_data()

    def _check_fullscreen_avoidance(self):
        """前台全屏检测让位：遇到全屏游戏/视频播放时自动隐藏，离开全屏后恢复"""
        try:
            hud_hwnd = int(self.hud.winId()) if self.hud else 0
            is_fs = is_foreground_fullscreen(exclude_hwnd=hud_hwnd)
            
            if is_fs and self.hud.isVisible():
                self.hud.hide()
                self._auto_hidden_by_fullscreen = True
                print("[HUD] 检测到前台全屏应用，自动隐藏浮窗以避免干扰。")
            elif not is_fs and self._auto_hidden_by_fullscreen:
                self.hud.show()
                self._auto_hidden_by_fullscreen = False
                print("[HUD] 前台全屏应用已退出，自动恢复浮窗显示。")
        except Exception:
            pass

    def quit_app(self):
        """清理资源并优雅退出"""
        print("[GeminiQuotaHUD] 正在安全退出...")
        if self.poll_timer:
            self.poll_timer.stop()
        if self.fullscreen_timer:
            self.fullscreen_timer.stop()
        if self.worker:
            self.worker.stop_hw_monitor()
        if self.hotkey_thread:
            self.hotkey_thread.stop()
        if self.settings_dlg and self.settings_dlg.isVisible():
            self.settings_dlg.reject()
        if self.hud:
            self.hud._save_position()
        receiver_server.stop()
        self.app.quit()


def main():
    _ensure_stdio()
    # 支持 Ctrl+C 信号响应
    signal.signal(signal.SIGINT, signal.SIG_DFL)

    app = QApplication(sys.argv)
    # 关键设置：关闭窗口不退出程序，保持托盘常驻
    app.setQuitOnLastWindowClosed(False)

    controller = ApplicationController(app)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
