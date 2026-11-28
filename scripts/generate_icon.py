"""
GeminiQuotaHUD - 应用图标生成脚本
使用 PySide6 QPainter 绘制与托盘同风格的深色发光圆环图标，
并将多尺寸 PNG 封装为标准 Windows .ico 文件 (assets/app.ico)。
"""

import struct
import sys
from pathlib import Path
from PySide6.QtCore import Qt, QBuffer, QIODevice, QPointF, QRectF
from PySide6.QtGui import (
    QBrush,
    QColor,
    QGuiApplication,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)

ICON_SIZES = [16, 24, 32, 48, 64, 128, 256]


def render_icon_image(size: int) -> QImage:
    """绘制指定边长的深色发光圆环图标 (RGBA)"""
    img = QImage(size, size, QImage.Format.Format_RGBA8888)
    img.fill(Qt.GlobalColor.transparent)

    painter = QPainter(img)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    s = float(size)
    outer_pad = max(1.0, s * 0.04)
    badge_rect = QRectF(outer_pad, outer_pad, s - 2.0 * outer_pad, s - 2.0 * outer_pad)

    # 1. 深色圆形底板与微弱边界光晕
    bg_grad = QRadialGradient(QPointF(s * 0.38, s * 0.32), s * 0.65)
    bg_grad.setColorAt(0.0, QColor("#1e293b"))
    bg_grad.setColorAt(0.65, QColor("#0f172a"))
    bg_grad.setColorAt(1.0, QColor("#090f1d"))
    painter.setBrush(QBrush(bg_grad))
    painter.setPen(QPen(QColor(255, 255, 255, 42), max(1.0, s * 0.02)))
    painter.drawEllipse(badge_rect)

    # 2. 半透明圆环底轨
    ring_margin = s * 0.19
    ring_rect = QRectF(ring_margin, ring_margin, s - 2.0 * ring_margin, s - 2.0 * ring_margin)
    stroke_w = max(1.6, s * 0.095)

    track_pen = QPen(QColor(255, 255, 255, 42), stroke_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    painter.setPen(track_pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawEllipse(ring_rect)

    # 3. 发光进度圆弧 (与托盘同风格的青绿渐变辉光弧)
    start_angle = 90 * 16
    span_angle = -int(round(0.78 * 360 * 16))

    ring_grad = QLinearGradient(ring_rect.topLeft(), ring_rect.bottomRight())
    ring_grad.setColorAt(0.0, QColor("#38bdf8"))
    ring_grad.setColorAt(0.55, QColor("#22c55e"))
    ring_grad.setColorAt(1.0, QColor("#34d399"))

    glow_outer = QColor("#22c55e")
    glow_outer.setAlpha(55)
    painter.setPen(QPen(glow_outer, stroke_w * 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.drawArc(ring_rect, start_angle, span_angle)

    glow_inner = QColor("#38bdf8")
    glow_inner.setAlpha(115)
    painter.setPen(QPen(glow_inner, stroke_w * 1.45, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.drawArc(ring_rect, start_angle, span_angle)

    painter.setPen(QPen(QBrush(ring_grad), stroke_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.drawArc(ring_rect, start_angle, span_angle)

    # 4. 中心洁白四角星徽标 (在 16px 到 256px 均保持清晰辨识度)
    cx, cy = s * 0.5, s * 0.5
    r_outer = s * 0.21
    r_inner = s * 0.072
    star = QPainterPath()
    star.moveTo(cx, cy - r_outer)
    star.quadTo(cx + r_inner * 0.45, cy - r_inner * 0.45, cx + r_outer, cy)
    star.quadTo(cx + r_inner * 0.45, cy + r_inner * 0.45, cx, cy + r_outer)
    star.quadTo(cx - r_inner * 0.45, cy + r_inner * 0.45, cx - r_outer, cy)
    star.quadTo(cx - r_inner * 0.45, cy - r_inner * 0.45, cx, cy - r_outer)
    star.closeSubpath()

    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#f8fafc"))
    painter.drawPath(star)

    painter.end()
    return img


def build_ico(output_path: Path, sizes=ICON_SIZES):
    """将多尺寸 PNG 帧直接封装为标准 Windows .ico 文件"""
    app = QGuiApplication.instance() or QGuiApplication(sys.argv)

    png_frames = []
    for sz in sizes:
        img = render_icon_image(sz)
        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        if not img.save(buf, "PNG"):
            raise RuntimeError(f"Failed to encode {sz}x{sz} icon frame as PNG")
        png_frames.append((sz, bytes(buf.data())))
        buf.close()

    header = struct.pack("<HHH", 0, 1, len(png_frames))
    offset = 6 + 16 * len(png_frames)
    entries = bytearray()
    payload = bytearray()

    for sz, png_bytes in png_frames:
        dim = 0 if sz >= 256 else sz
        entries.extend(struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(png_bytes), offset))
        payload.extend(png_bytes)
        offset += len(png_bytes)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(header + bytes(entries) + bytes(payload))
    print(f"[IconGen] 已生成标准多尺寸图标: {output_path} ({output_path.stat().st_size} bytes)")
    return app


if __name__ == "__main__":
    out_file = Path(__file__).resolve().parent.parent / "assets" / "app.ico"
    build_ico(out_file)
