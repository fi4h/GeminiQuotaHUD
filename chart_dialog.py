"""
GeminiQuotaHUD - 24 小时配额消耗曲线弹窗 (Pure PySide6 QPainter)
零第三方图表库依赖，使用原生 QPainter 开启抗锯齿绘制暗色极简折线图：
1. 顶部标签切换：IDE 5h额度 / IDE 每周额度 / 网页版 PRO
2. 鼠标悬停显示垂直参考线与精准时间点/百分比悬浮 Tooltip
3. 数据不足 2 个点时优雅提示“数据持续采集中，稍后查看曲线”
"""

from datetime import datetime
from typing import Dict, List, Optional
from PySide6.QtCore import Qt, QPoint, QPointF, QRectF
from PySide6.QtGui import (
    QPainter, QPainterPath, QPen, QColor, QFont, QLinearGradient
)
from PySide6.QtWidgets import (
    QDialog, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFrame
)
from database import db


class QuotaChartCanvas(QWidget):
    """基于原生 QPainter 的暗色抗锯齿折线图画布"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumSize(480, 250)
        self._series: List[Dict] = []
        self._hover_pos: Optional[QPoint] = None
        self._y_label_suffix = "%"

    def set_series(self, series_list: List[Dict], y_suffix: str = "%"):
        self._series = series_list or []
        self._y_label_suffix = y_suffix
        self.update()

    def mouseMoveEvent(self, event):
        self._hover_pos = event.position().toPoint()
        self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self._hover_pos = None
        self.update()
        super().leaveEvent(event)

    def _has_drawable_data(self) -> bool:
        return any(len(s.get("points", [])) >= 2 for s in self._series)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        w = self.width()
        h = self.height()

        # 画布背景卡片
        bg_rect = QRectF(0.5, 0.5, w - 1.0, h - 1.0)
        painter.setPen(QPen(QColor(255, 255, 255, 22), 1.0))
        painter.setBrush(QColor(15, 23, 42, 185))
        painter.drawRoundedRect(bg_rect, 8.0, 8.0)

        pad_left = 46.0
        pad_right = 18.0
        pad_top = 18.0
        pad_bottom = 30.0
        plot_w = max(10.0, w - pad_left - pad_right)
        plot_h = max(10.0, h - pad_top - pad_bottom)
        plot_rect = QRectF(pad_left, pad_top, plot_w, plot_h)

        # Y 轴网格线 (0% - 100%)
        axis_font = QFont("Segoe UI", 9)
        painter.setFont(axis_font)

        for pct in (0, 25, 50, 75, 100):
            y = pad_top + plot_h * (1.0 - pct / 100.0)
            grid_pen = QPen(QColor(255, 255, 255, 18 if pct > 0 else 32), 1.0)
            if pct > 0:
                grid_pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(grid_pen)
            painter.drawLine(QPointF(pad_left, y), QPointF(pad_left + plot_w, y))

            painter.setPen(QColor("#64748b"))
            painter.drawText(
                QRectF(4.0, y - 9.0, pad_left - 10.0, 18.0),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                f"{pct}{self._y_label_suffix}",
            )

        if not self._has_drawable_data():
            painter.setPen(QColor("#94a3b8"))
            empty_font = QFont("Segoe UI", 10)
            painter.setFont(empty_font)
            painter.drawText(
                plot_rect,
                Qt.AlignmentFlag.AlignCenter,
                "📊 数据持续采集中，稍后查看曲线",
            )
            painter.end()
            return

        # 汇总时间范围
        all_ts = [
            pt["ts"]
            for s in self._series
            if len(s.get("points", [])) >= 2
            for pt in s["points"]
        ]
        min_ts = min(all_ts)
        max_ts = max(all_ts)
        if max_ts - min_ts < 1.0:
            max_ts = min_ts + 60.0
        ts_span = max_ts - min_ts

        def map_x(ts_val: float) -> float:
            return pad_left + ((ts_val - min_ts) / ts_span) * plot_w

        def map_y(val: float) -> float:
            clamped = max(0.0, min(100.0, val))
            return pad_top + plot_h * (1.0 - clamped / 100.0)

        # X 轴时间刻度 (最多 5 个均匀刻度)
        cross_day = datetime.fromtimestamp(min_ts).date() != datetime.fromtimestamp(max_ts).date()
        tick_fmt = "%m-%d %H:%M" if cross_day else "%H:%M"
        painter.setFont(axis_font)
        tick_count = 5
        for i in range(tick_count):
            ratio = i / (tick_count - 1)
            t_val = min_ts + ts_span * ratio
            tx = pad_left + plot_w * ratio
            painter.setPen(QColor("#64748b"))
            label = datetime.fromtimestamp(t_val).strftime(tick_fmt)
            align = Qt.AlignmentFlag.AlignCenter
            rx = tx - 36.0
            rw = 72.0
            if i == 0:
                align = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
                rx = tx
            elif i == tick_count - 1:
                align = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                rx = tx - 72.0
            else:
                align = Qt.AlignmentFlag.AlignCenter
            painter.drawText(
                QRectF(rx, pad_top + plot_h + 6.0, rw, 18.0),
                align,
                label,
            )

        # 绘制各序列曲线与柔和渐变填充
        for s in self._series:
            pts = s.get("points", [])
            if len(pts) < 2:
                continue

            color = QColor(s.get("color", "#38bdf8"))
            line_path = QPainterPath()
            area_path = QPainterPath()

            coords = [QPointF(map_x(p["ts"]), map_y(p["value"])) for p in pts]
            line_path.moveTo(coords[0])
            area_path.moveTo(QPointF(coords[0].x(), pad_top + plot_h))
            area_path.lineTo(coords[0])

            for c in coords[1:]:
                line_path.lineTo(c)
                area_path.lineTo(c)

            area_path.lineTo(QPointF(coords[-1].x(), pad_top + plot_h))
            area_path.closeSubpath()

            grad = QLinearGradient(0.0, pad_top, 0.0, pad_top + plot_h)
            top_c = QColor(color)
            top_c.setAlpha(50)
            bot_c = QColor(color)
            bot_c.setAlpha(0)
            grad.setColorAt(0.0, top_c)
            grad.setColorAt(1.0, bot_c)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(grad)
            painter.drawPath(area_path)

            line_pen = QPen(color, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            painter.setPen(line_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(line_path)

            # 末端最新点圆点强调
            painter.setPen(QPen(QColor("#0f172a"), 1.5))
            painter.setBrush(color)
            painter.drawEllipse(coords[-1], 3.5, 3.5)

        # 悬停垂直参考线与精准悬浮 Tooltip
        if self._hover_pos and plot_rect.contains(QPointF(self._hover_pos)):
            hx = float(self._hover_pos.x())
            hover_ts = min_ts + ((hx - pad_left) / plot_w) * ts_span

            # 为每条序列寻找最接近悬停时间的数据点
            matched = []
            snap_ts = None
            best_dist = float("inf")
            for s in self._series:
                pts = s.get("points", [])
                if len(pts) < 2:
                    continue
                nearest = min(pts, key=lambda p: abs(p["ts"] - hover_ts))
                dist = abs(nearest["ts"] - hover_ts)
                if dist < best_dist:
                    best_dist = dist
                    snap_ts = nearest["ts"]
                matched.append((s, nearest))

            ref_x = map_x(snap_ts) if snap_ts is not None else hx
            ref_pen = QPen(QColor(255, 255, 255, 95), 1.0, Qt.PenStyle.DashLine)
            painter.setPen(ref_pen)
            painter.drawLine(QPointF(ref_x, pad_top), QPointF(ref_x, pad_top + plot_h))

            # 标记交叉圆点
            tooltip_lines = []
            display_ts = snap_ts if snap_ts is not None else hover_ts
            time_str = datetime.fromtimestamp(display_ts).strftime("%m-%d %H:%M:%S")
            for s, nearest in matched:
                pt_x = map_x(nearest["ts"])
                pt_y = map_y(nearest["value"])
                c = QColor(s.get("color", "#38bdf8"))
                painter.setPen(QPen(QColor("#ffffff"), 1.5))
                painter.setBrush(c)
                painter.drawEllipse(QPointF(pt_x, pt_y), 4.2, 4.2)
                tooltip_lines.append((c, f"{s['name']}: {nearest['value']:.1f}%"))

            # 绘制悬浮 Tooltip 卡片
            tip_font = QFont("Segoe UI", 9)
            painter.setFont(tip_font)
            fm = painter.fontMetrics()
            max_line_w = max([fm.horizontalAdvance(time_str)] + [fm.horizontalAdvance(txt) + 14 for _, txt in tooltip_lines])
            box_w = max_line_w + 20.0
            box_h = 24.0 + len(tooltip_lines) * 18.0

            box_x = ref_x + 12.0
            if box_x + box_w > w - 8.0:
                box_x = ref_x - box_w - 12.0
            box_x = max(8.0, box_x)
            box_y = max(pad_top, min(float(self._hover_pos.y()) - box_h / 2.0, pad_top + plot_h - box_h))

            tip_rect = QRectF(box_x, box_y, box_w, box_h)
            painter.setPen(QPen(QColor(255, 255, 255, 45), 1.0))
            painter.setBrush(QColor(15, 23, 42, 240))
            painter.drawRoundedRect(tip_rect, 6.0, 6.0)

            painter.setPen(QColor("#94a3b8"))
            painter.drawText(QRectF(box_x + 10.0, box_y + 4.0, box_w - 16.0, 16.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, time_str)

            row_y = box_y + 22.0
            for c, txt in tooltip_lines:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(c)
                painter.drawEllipse(QPointF(box_x + 13.0, row_y + 8.0), 3.2, 3.2)
                painter.setPen(QColor("#f8fafc"))
                painter.drawText(QRectF(box_x + 22.0, row_y, box_w - 28.0, 16.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, txt)
                row_y += 18.0

        painter.end()


class QuotaChartDialog(QDialog):
    """24 小时配额消耗趋势弹窗"""

    TABS = [
        ("ide_5h", "IDE 5h额度"),
        ("ide_weekly", "IDE 每周额度"),
        ("web_pro", "网页版 PRO"),
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self._drag_pos = QPoint()
        self._active_tab = "ide_5h"
        self._history_data: Dict[str, List[Dict]] = {}
        self._tab_buttons: Dict[str, QPushButton] = {}

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint |
            Qt.WindowType.Dialog |
            Qt.WindowType.WindowStaysOnTopHint
        )
        self.setModal(False)
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedSize(560, 385)

        self._init_ui()
        self._apply_styles()
        self.refresh_data()

    def _init_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        self.card_frame = QFrame(self)
        self.card_frame.setObjectName("ChartCard")
        card_layout = QVBoxLayout(self.card_frame)
        card_layout.setContentsMargins(16, 14, 16, 14)
        card_layout.setSpacing(10)

        # 1. 顶部标题栏
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        lbl_title = QLabel("📈 24 小时配额消耗趋势")
        lbl_title.setObjectName("ChartTitle")

        self.btn_refresh = QPushButton("🔄 刷新")
        self.btn_refresh.setObjectName("ChartActionBtn")
        self.btn_refresh.clicked.connect(self.refresh_data)

        self.btn_close = QPushButton("✕")
        self.btn_close.setObjectName("ChartCloseBtn")
        self.btn_close.setFixedSize(24, 24)
        self.btn_close.clicked.connect(self.hide)

        header.addWidget(lbl_title)
        header.addStretch()
        header.addWidget(self.btn_refresh)
        header.addWidget(self.btn_close)
        card_layout.addLayout(header)

        # 2. 标签切换栏 + 图例摘要
        tab_row = QHBoxLayout()
        tab_row.setSpacing(6)
        for tab_key, tab_title in self.TABS:
            btn = QPushButton(tab_title)
            btn.setObjectName("TabBtn")
            btn.setCheckable(True)
            btn.clicked.connect(lambda _checked=False, k=tab_key: self._switch_tab(k))
            self._tab_buttons[tab_key] = btn
            tab_row.addWidget(btn)
        tab_row.addStretch()

        self.lbl_legend = QLabel("")
        self.lbl_legend.setObjectName("ChartLegend")
        tab_row.addWidget(self.lbl_legend)
        card_layout.addLayout(tab_row)

        # 3. 图表画布
        self.canvas = QuotaChartCanvas(self)
        card_layout.addWidget(self.canvas, 1)

        # 4. 底部说明
        self.lbl_hint = QLabel("💡 提示：IDE 曲线展示剩余百分比 (越低消耗越多)；网页版 PRO 展示已使用百分比。")
        self.lbl_hint.setObjectName("ChartHint")
        card_layout.addWidget(self.lbl_hint)

        root.addWidget(self.card_frame)

    def _apply_styles(self):
        self.setStyleSheet("""
            #ChartCard {
                background-color: rgba(15, 23, 42, 0.96);
                border: 1px solid rgba(255, 255, 255, 0.16);
                border-radius: 12px;
            }
            #ChartTitle {
                color: #f8fafc;
                font-size: 13px;
                font-weight: bold;
                font-family: "Segoe UI", system-ui, sans-serif;
            }
            #ChartActionBtn {
                background-color: rgba(255, 255, 255, 0.08);
                color: #cbd5e1;
                border: 1px solid rgba(255, 255, 255, 0.12);
                border-radius: 5px;
                padding: 3px 10px;
                font-size: 11px;
            }
            #ChartActionBtn:hover {
                background-color: rgba(255, 255, 255, 0.16);
                color: #ffffff;
            }
            #ChartCloseBtn {
                background: transparent;
                border: none;
                color: #94a3b8;
                font-size: 12px;
                font-weight: bold;
                border-radius: 4px;
            }
            #ChartCloseBtn:hover {
                background-color: rgba(255, 255, 255, 0.12);
                color: #ffffff;
            }
            #TabBtn {
                background-color: rgba(30, 41, 59, 0.7);
                color: #94a3b8;
                border: 1px solid rgba(255, 255, 255, 0.08);
                border-radius: 6px;
                padding: 4px 10px;
                font-size: 11px;
                font-weight: 500;
            }
            #TabBtn:hover {
                color: #e2e8f0;
                background-color: rgba(51, 65, 85, 0.8);
            }
            #TabBtn:checked {
                background-color: rgba(56, 189, 248, 0.22);
                color: #38bdf8;
                border: 1px solid rgba(56, 189, 248, 0.45);
                font-weight: bold;
            }
            #ChartLegend {
                color: #94a3b8;
                font-size: 11px;
            }
            #ChartHint {
                color: #64748b;
                font-size: 10px;
            }
            QLabel {
                font-family: "Segoe UI", system-ui, sans-serif;
            }
        """)

    def refresh_data(self):
        """从 history.db 重新读取过去 24 小时快照并刷新画布"""
        self._history_data = db.get_24h_history(hours=24.0)
        self._switch_tab(self._active_tab)

    def _switch_tab(self, tab_key: str):
        self._active_tab = tab_key
        for k, btn in self._tab_buttons.items():
            btn.setChecked(k == tab_key)

        series_list = self._history_data.get(tab_key, [])
        self.canvas.set_series(series_list)

        if not series_list:
            self.lbl_legend.setText("")
        else:
            legend_parts = []
            for s in series_list:
                pts = s.get("points", [])
                latest_str = f" {pts[-1]['value']:.0f}%" if pts else ""
                legend_parts.append(
                    f"<span style='color:{s['color']}'>●</span> {s['name']}{latest_str}"
                )
            self.lbl_legend.setText("  ".join(legend_parts))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            child = self.childAt(event.position().toPoint())
            if isinstance(child, (QPushButton, QuotaChartCanvas)):
                event.ignore()
                return
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event):
        if event.buttons() == Qt.MouseButton.LeftButton and not self._drag_pos.isNull():
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()

    def mouseReleaseEvent(self, event):
        self._drag_pos = QPoint()
        event.accept()
