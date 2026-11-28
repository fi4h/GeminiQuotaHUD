"""
GeminiQuotaHUD - 设置对话框 (Settings Dialog)
提供：
1. 独立代理配置与一键测速 (HTTP/SOCKS5, host, port, trust_env=False)
2. 全局热键修改、鼠标穿透开关、硬件状态栏开关
3. 低水位、回满与重置预警设置
"""

import time
import httpx
from typing import Optional
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QCheckBox, QComboBox, QSpinBox, QSlider, QPushButton, QGroupBox,
    QMessageBox, QFormLayout
)
from config_manager import config_mgr
from win32_helper import is_auto_start_enabled, set_auto_start


class SettingsDialog(QDialog):
    settings_saved = Signal()
    test_alert_requested = Signal(bool)
    opacity_preview_changed = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.initial_opacity = 0.92
        self._opacity_previewed = False
        self.setWindowTitle("GeminiQuotaHUD - 设置")
        self.setMinimumSize(460, 520)
        self.setWindowFlags(
            (self.windowFlags() & ~Qt.WindowType.WindowContextHelpButtonHint)
            | Qt.WindowType.Dialog
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setModal(False)
        self.setWindowModality(Qt.WindowModality.NonModal)
        self._init_ui()
        self._load_values()

    def _init_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setSpacing(12)

        # ---------------- 1. 独立代理配置 ----------------
        proxy_group = QGroupBox("网络与独立代理 (用于 Google 测速与节点识别)")
        proxy_layout = QFormLayout(proxy_group)

        self.cb_proxy_enable = QCheckBox("启用独立代理")
        self.combo_proxy_type = QComboBox()
        self.combo_proxy_type.addItems(["HTTP", "SOCKS5"])

        self.edit_proxy_host = QLineEdit()
        self.spin_proxy_port = QSpinBox()
        self.spin_proxy_port.setRange(1, 65535)

        self.edit_clash_url = QLineEdit()
        self.edit_clash_url.setPlaceholderText("留空则自动探测 127.0.0.1:9097 / 9090")
        self.edit_clash_secret = QLineEdit()
        self.edit_clash_secret.setPlaceholderText("可选，外部控制密钥 (Secret)")

        # 测速按钮与结果显示
        test_layout = QHBoxLayout()
        self.btn_test_proxy = QPushButton("⚡ 一键测速")
        self.btn_test_proxy.clicked.connect(self._test_proxy)
        self.lbl_proxy_test_res = QLabel("未测速")
        test_layout.addWidget(self.btn_test_proxy)
        test_layout.addWidget(self.lbl_proxy_test_res)
        test_layout.addStretch()

        proxy_layout.addRow("", self.cb_proxy_enable)
        proxy_layout.addRow("代理类型:", self.combo_proxy_type)
        proxy_layout.addRow("代理地址:", self.edit_proxy_host)
        proxy_layout.addRow("代理端口:", self.spin_proxy_port)
        proxy_layout.addRow("Clash API:", self.edit_clash_url)
        proxy_layout.addRow("API Secret:", self.edit_clash_secret)
        proxy_layout.addRow("连接测试:", test_layout)
        main_layout.addWidget(proxy_group)

        # ---------------- 2. 桌面交互与智能通知 ----------------
        notify_group = QGroupBox("桌面交互与系统通知")
        notify_layout = QFormLayout(notify_group)

        self.edit_hotkey = QLineEdit()
        self.combo_tray_source = QComboBox()
        self.combo_tray_source.addItem("Gemini 网页版当前剩余（默认）", "web_current")
        self.combo_tray_source.addItem("Antigravity IDE 最低剩余", "ide_lowest")
        self.combo_tray_source.addItem("IDE Gemini 5h 剩余", "ide_gemini_5h")
        self.combo_tray_source.addItem("IDE Claude/GPT 5h 剩余", "ide_claude_5h")

        opacity_row = QHBoxLayout()
        opacity_row.setContentsMargins(0, 0, 0, 0)
        opacity_row.setSpacing(10)
        self.slider_opacity = QSlider(Qt.Orientation.Horizontal)
        self.slider_opacity.setRange(30, 100)
        self.slider_opacity.setSingleStep(1)
        self.slider_opacity.setPageStep(5)
        self.slider_opacity.valueChanged.connect(self._on_opacity_slider_changed)
        self.lbl_opacity_val = QLabel("92%")
        self.lbl_opacity_val.setMinimumWidth(40)
        self.lbl_opacity_val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        opacity_row.addWidget(self.slider_opacity, 1)
        opacity_row.addWidget(self.lbl_opacity_val)

        self.cb_click_through = QCheckBox("开启鼠标穿透 (点击穿透悬浮窗)")
        self.cb_show_hw_bar = QCheckBox("显示 CPU / GPU 与本地模型状态栏")
        self.cb_auto_start = QCheckBox("随 Windows 开机自动启动")
        self.cb_notify_low = QCheckBox("配额低于 20% 时弹出低水位警报")
        self.cb_notify_refill = QCheckBox("配额重置回满 100% 时弹出提醒")
        self.cb_reset_alert = QCheckBox("开启 5h 回血 & 即将重置倒计时提醒")
        self.cb_alert_sound = QCheckBox("提醒时播放 Windows 轻提示音")

        test_alert_row = QHBoxLayout()
        self.btn_test_alert = QPushButton("🔔 测试提醒与音效")
        self.btn_test_alert.clicked.connect(self._on_test_alert)
        test_alert_row.addWidget(self.btn_test_alert)
        test_alert_row.addStretch()

        notify_layout.addRow("全局显隐热键:", self.edit_hotkey)
        notify_layout.addRow("托盘进度显示源:", self.combo_tray_source)
        notify_layout.addRow("浮窗不透明度:", opacity_row)
        notify_layout.addRow("", self.cb_click_through)
        notify_layout.addRow("", self.cb_show_hw_bar)
        notify_layout.addRow("", self.cb_auto_start)
        notify_layout.addRow("", self.cb_notify_low)
        notify_layout.addRow("", self.cb_notify_refill)
        notify_layout.addRow("", self.cb_reset_alert)
        notify_layout.addRow("", self.cb_alert_sound)
        notify_layout.addRow("提醒验证:", test_alert_row)
        main_layout.addWidget(notify_group)

        # ---------------- 底部按钮 ----------------
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()
        self.btn_save = QPushButton("保存设置")
        self.btn_save.setStyleSheet("background-color: #2563eb; color: white; padding: 6px 16px; border-radius: 4px;")
        self.btn_save.clicked.connect(self._save_values)

        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.clicked.connect(self.reject)

        btn_layout.addWidget(self.btn_cancel)
        btn_layout.addWidget(self.btn_save)
        main_layout.addLayout(btn_layout)

    def set_opacity_value(self, opacity: float):
        """同步滑块位置与百分比文本（屏蔽信号防止与主浮窗滚轮循环触发）"""
        pct = max(30, min(100, int(round(float(opacity) * 100))))
        self.slider_opacity.blockSignals(True)
        self.slider_opacity.setValue(pct)
        self.slider_opacity.blockSignals(False)
        self.lbl_opacity_val.setText(f"{pct}%")

    def _on_opacity_slider_changed(self, value: int):
        """滑块拖动实时预览主浮窗不透明度"""
        self._opacity_previewed = True
        self.lbl_opacity_val.setText(f"{value}%")
        self.opacity_preview_changed.emit(round(value / 100.0, 2))

    def _load_values(self, current_opacity: Optional[float] = None):
        """从 config_mgr 填充 UI"""
        p = config_mgr.get("proxy", {})
        self.cb_proxy_enable.setChecked(p.get("enabled", True))
        self.combo_proxy_type.setCurrentText(p.get("type", "http").upper())
        self.edit_proxy_host.setText(p.get("host", "127.0.0.1"))
        self.spin_proxy_port.setValue(p.get("port", 7897))
        self.edit_clash_url.setText(p.get("clash_api_url", ""))
        self.edit_clash_secret.setText(p.get("clash_api_secret", ""))
        self.lbl_proxy_test_res.setText("未测速")
        self.lbl_proxy_test_res.setStyleSheet("")

        hotkey = config_mgr.get("hotkey", {}).get("toggle_hud", "Alt+J")
        self.edit_hotkey.setText(hotkey)

        hud = config_mgr.get("hud", {})
        tray_src = hud.get("tray_metric_source") or config_mgr.get("tray_metric_source") or "web_current"
        idx = self.combo_tray_source.findData(tray_src)
        self.combo_tray_source.setCurrentIndex(idx if idx >= 0 else 0)

        if current_opacity is None:
            parent_hud = self.parent()
            if parent_hud is not None and hasattr(parent_hud, "get_opacity"):
                current_opacity = parent_hud.get_opacity()
            else:
                current_opacity = hud.get("opacity", 0.92)
        self.initial_opacity = round(max(0.30, min(1.0, float(current_opacity))), 2)
        self._opacity_previewed = False
        self.set_opacity_value(self.initial_opacity)

        self.cb_click_through.setChecked(hud.get("click_through", False))
        self.cb_show_hw_bar.setChecked(bool(hud.get("show_hw_bar", False)))
        self.cb_auto_start.setChecked(is_auto_start_enabled())

        notif = config_mgr.get("notifications", {})
        self.cb_notify_low.setChecked(notif.get("notify_low", True))
        self.cb_notify_refill.setChecked(notif.get("notify_refill", True))
        self.cb_reset_alert.setChecked(notif.get("enable_reset_alert", True))
        self.cb_alert_sound.setChecked(notif.get("enable_alert_sound", True))

    def _on_test_alert(self):
        """触发测试通知气泡与轻提示音"""
        self.test_alert_requested.emit(self.cb_alert_sound.isChecked())

    def _save_values(self):
        """保存 UI 数据回 config_mgr"""
        config_mgr.set("proxy", {
            "enabled": self.cb_proxy_enable.isChecked(),
            "type": self.combo_proxy_type.currentText().lower(),
            "host": self.edit_proxy_host.text().strip() or "127.0.0.1",
            "port": self.spin_proxy_port.value(),
            "clash_api_url": self.edit_clash_url.text().strip(),
            "clash_api_secret": self.edit_clash_secret.text().strip()
        })

        config_mgr.set("hotkey", {
            "toggle_hud": self.edit_hotkey.text().strip() or "Alt+J"
        })

        hud = config_mgr.get("hud", {})
        hud["click_through"] = self.cb_click_through.isChecked()
        hud["show_hw_bar"] = self.cb_show_hw_bar.isChecked()
        hud["tray_metric_source"] = self.combo_tray_source.currentData() or "web_current"
        hud["opacity"] = round(self.slider_opacity.value() / 100.0, 2)
        config_mgr.set("hud", hud)

        old_notif = config_mgr.get("notifications", {})
        config_mgr.set("notifications", {
            "low_watermark_percent": old_notif.get("low_watermark_percent", 20),
            "notify_low": self.cb_notify_low.isChecked(),
            "notify_refill": self.cb_notify_refill.isChecked(),
            "enable_reset_alert": self.cb_reset_alert.isChecked(),
            "enable_alert_sound": self.cb_alert_sound.isChecked()
        })

        want_auto_start = self.cb_auto_start.isChecked()
        if not set_auto_start(want_auto_start):
            QMessageBox.warning(
                self,
                "开机自启设置失败",
                "无法写入或删除 Windows 开机启动项，请检查系统权限或安全软件拦截。"
            )
        actual_auto_start = is_auto_start_enabled()
        self.cb_auto_start.setChecked(actual_auto_start)
        config_mgr.set("startup", {"auto_start": actual_auto_start})

        self.initial_opacity = hud["opacity"]
        self._opacity_previewed = False
        self.settings_saved.emit()
        self.accept()

    def reject(self):
        """取消或直接关闭设置窗（未保存）时，自动回滚为打开设置前的 initial_opacity"""
        if self._opacity_previewed:
            self.set_opacity_value(self.initial_opacity)
            self.opacity_preview_changed.emit(self.initial_opacity)
            hud_cfg = config_mgr.get("hud", {})
            if hud_cfg.get("opacity") != self.initial_opacity:
                hud_cfg["opacity"] = self.initial_opacity
                config_mgr.set("hud", hud_cfg)
            self._opacity_previewed = False
        super().reject()

    def _test_proxy(self):
        """一键测速"""
        p_type = self.combo_proxy_type.currentText().lower()
        host = self.edit_proxy_host.text().strip() or "127.0.0.1"
        port = self.spin_proxy_port.value()
        proxy_url = f"{p_type}://{host}:{port}"

        self.lbl_proxy_test_res.setText("正在测速...")
        self.lbl_proxy_test_res.setStyleSheet("color: #94a3b8;")
        self.repaint()

        try:
            t0 = time.perf_counter()
            with httpx.Client(proxy=proxy_url, trust_env=False, timeout=5.0) as client:
                resp = client.get("http://www.google.com/generate_204")
                latency = int((time.perf_counter() - t0) * 1000)
                if resp.status_code == 204:
                    self.lbl_proxy_test_res.setText(f"🟢 连通成功 ({latency} ms)")
                    self.lbl_proxy_test_res.setStyleSheet("color: #22c55e; font-weight: bold;")
                else:
                    self.lbl_proxy_test_res.setText(f"⚠️ 状态码: {resp.status_code} ({latency} ms)")
                    self.lbl_proxy_test_res.setStyleSheet("color: #eab308;")
        except Exception as e:
            self.lbl_proxy_test_res.setText(f"🔴 失败: {e}")
            self.lbl_proxy_test_res.setStyleSheet("color: #ef4444;")
