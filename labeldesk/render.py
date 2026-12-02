"""Turning a label design into the 1-bit bitmap the printer burns.

Text is drawn with Qt (any installed font, bold/italic/underline, several
lines, frame, white-on-black). QR codes, barcodes and pictures reuse
labelle's renderers, and the margins / print-head offset come from labelle's
MarginsRenderEngine, so what we send is exactly what labelle would send.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field

from PIL import Image, ImageOps
from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPen

from labelle.lib.constants import PIXELS_PER_MM, BarcodeType, Direction
from labelle.lib.devices.dymo_labeler import DymoLabeler
from labelle.lib.render_engines import (
    BarcodeRenderEngine,
    HorizontallyCombinedRenderEngine,
    MarginsRenderEngine,
    PictureRenderEngine,
    QrRenderEngine,
    RenderContext,
    RenderEngine,
)

TAPE_SIZES = (6, 9, 12, 19)
TAPE_COLOURS = {            # preview only: (tape, ink)
    "White": ("#f7f7f2", "#111111"),
    "Yellow": ("#f6d94a", "#111111"),
    "Clear": ("#dfe6e9", "#111111"),
    "Red": ("#c8312c", "#111111"),
    "Blue": ("#2d6cc0", "#111111"),
    "Green": ("#3c9a4c", "#111111"),
    "Black": ("#1c1c1c", "#f0f0f0"),
}


def mm(v: float) -> int:
    return round(v * PIXELS_PER_MM)


# ── the design ──────────────────────────────────────────────────────────────
@dataclass
class Block:
    kind: str = "text"                 # text | qr | barcode | picture
    text: str = ""
    font: str = ""                    # "" = the desktop's normal font
    bold: bool = True
    italic: bool = False
    underline: bool = False
    size: int = 90                     # font size as % of a line's height (labelle: 90)
    align: str = "center"              # left | center | right (between lines)
    frame: bool = False
    invert: bool = False
    barcode_type: str = "code128"
    path: str = ""

    def title(self) -> str:
        if self.kind == "text":
            first = self.text.strip().splitlines()[0] if self.text.strip() else "(empty)"
            return f"Text: {first[:28]}"
        if self.kind == "qr":
            return f"QR code: {self.text[:24] or '(empty)'}"
        if self.kind == "barcode":
            return f"Barcode: {self.text[:24] or '(empty)'}"
        return f"Picture: {self.path.rsplit('/', 1)[-1] or '(none)'}"


@dataclass
class Label:
    blocks: list[Block] = field(default_factory=lambda: [Block()])
    tape_mm: int = 12
    end_space_mm: float = 8.1          # blank tape before and after the content (>= cutter gap)
    gap_mm: float = 0.6                # between blocks (labelle: 4 px)
    min_length_mm: float = 0.0         # make short labels at least this long
    justify: str = "center"            # where content sits on a min-length label

    def to_dict(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict) -> "Label":
        blocks = [Block(**{k: v for k, v in b.items() if k in Block.__dataclass_fields__}) for b in d.get("blocks", [])]
        # gap_mm isn't adjustable in the window: always use the current default
        rest = {k: v for k, v in d.items() if k in Label.__dataclass_fields__ and k not in ("blocks", "gap_mm")}
        return Label(blocks=blocks or [Block()], **rest)

    def is_empty(self) -> bool:
        return all(not (b.text.strip() if b.kind != "picture" else b.path) for b in self.blocks)


# ── renderers ───────────────────────────────────────────────────────────────
def qimage_to_bits(img: QImage) -> Image.Image:
    """Grayscale QImage (dark = ink) -> PIL mode '1' where 1 = burned."""
    img = img.convertToFormat(QImage.Format.Format_Grayscale8)
    w, h, bpl = img.width(), img.height(), img.bytesPerLine()
    raw = bytes(img.constBits().asarray(bpl * h))
    gray = Image.frombuffer("L", (w, h), raw, "raw", "L", bpl, 1)
    return gray.point(lambda v: 255 if v < 128 else 0).convert("1")


class QtTextEngine(RenderEngine):
    def __init__(self, b: Block):
        super().__init__()
        self.b = b

    def render(self, context: RenderContext) -> Image.Image:
        b, H = self.b, context.height_px
        lines = b.text.split("\n") if b.text else [""]
        frame_w = max(1, round(H / 28)) if b.frame else 0
        inset = frame_w * 3 if b.frame else 0
        # Same spacing as labelle: each line gets an equal share of the tape
        # height, the font size is `size`% of that share (labelle's default
        # font scale is 90), and the only side padding is half the leftover.
        line_h = (H - 2 * inset) / len(lines)
        font = QFont(b.font) if b.font else QFont()
        font.setBold(b.bold)
        font.setItalic(b.italic)
        font.setUnderline(b.underline)
        size_px = max(4, round(line_h * max(10, min(100, b.size)) / 100))
        font.setPixelSize(size_px)
        fm = QFontMetricsF(font)
        ink = [fm.tightBoundingRect(t) if t.strip() else QRectF() for t in lines]
        widths = [r.width() for r in ink]
        pad = max(1, int((line_h - size_px) / 2)) + inset
        W = max(1, math.ceil(max(widths)) + 2 * pad)
        img = QImage(W, H, QImage.Format.Format_Grayscale8)
        img.fill(QColor("white"))
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.setFont(font)
        p.setPen(QColor("black"))
        for i, (t, r, w) in enumerate(zip(lines, ink, widths)):
            if b.align == "left":
                x = pad
            elif b.align == "right":
                x = W - pad - w
            else:
                x = (W - w) / 2
            # centre the line in its share, like labelle's "mm" anchor
            mid = inset + line_h * (i + 0.5)
            p.drawText(QPointF(x - r.left(), mid + (fm.ascent() - fm.descent()) / 2), t)
        if b.frame:
            pen = QPen(QColor("black"))
            pen.setWidthF(frame_w)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            o = frame_w / 2 + 1
            p.drawRoundedRect(QRectF(o, o, W - 2 * o, H - 2 * o), frame_w * 2, frame_w * 2)
        p.end()
        bits = qimage_to_bits(img)
        return ImageOps.invert(bits.convert("L")).convert("1") if b.invert else bits


class InvertEngine(RenderEngine):
    def __init__(self, inner: RenderEngine):
        super().__init__()
        self.inner = inner

    def render(self, context: RenderContext) -> Image.Image:
        im = self.inner.render(context)
        return ImageOps.invert(im.convert("L")).convert("1")


class CopiesStripEngine(RenderEngine):
    """Several copies on one strip with a dotted cut mark between them."""
    def __init__(self, inner: RenderEngine, copies: int, gap_px: int):
        super().__init__()
        self.inner, self.copies, self.gap = inner, copies, gap_px

    def render(self, context: RenderContext) -> Image.Image:
        one = self.inner.render(context)
        H = context.height_px
        step = one.width + 2 * self.gap + 1
        out = Image.new("1", (step * self.copies - 2 * self.gap - 1, H))
        for i in range(self.copies):
            out.paste(one, (i * step, 0))
            if i < self.copies - 1:
                x = i * step + one.width + self.gap
                for y in range(0, H, 6):
                    for yy in range(y, min(H, y + 3)):
                        out.putpixel((x, yy), 1)
        return out


def block_engine(b: Block) -> RenderEngine | None:
    if b.kind == "text":
        return QtTextEngine(b) if b.text.strip() else None
    if b.kind == "qr":
        e = QrRenderEngine(b.text) if b.text.strip() else None
    elif b.kind == "barcode":
        e = BarcodeRenderEngine(b.text, BarcodeType(b.barcode_type)) if b.text.strip() else None
    else:
        e = PictureRenderEngine(b.path) if b.path else None
    return InvertEngine(e) if e and b.invert else e


def content_engine(label: Label) -> RenderEngine:
    engines = [e for e in (block_engine(b) for b in label.blocks) if e]
    return HorizontallyCombinedRenderEngine(engines, padding=mm(label.gap_mm))


def _margins(label: Label, engine: RenderEngine, mode: str) -> MarginsRenderEngine:
    lab = DymoLabeler(tape_size_mm=label.tape_mm)
    return MarginsRenderEngine(
        render_engine=engine,
        mode=mode,
        justify=Direction(label.justify),
        # The print head sits 8.1 mm behind the cutter, so the label can't
        # have less blank tape than that at each end; asking for less made
        # labelle place the content before the start of the tape and the
        # first few millimetres of text were cut off.
        visible_horizontal_margin_px=max(mm(label.end_space_mm), math.ceil(lab.labeler_margin_px[0])),
        labeler_margin_px=lab.labeler_margin_px,
        min_width_px=mm(label.min_length_mm),
    )


def context_for(label: Label) -> RenderContext:
    return RenderContext(height_px=DymoLabeler(tape_size_mm=label.tape_mm).height_px,
                         preview_show_margins=False)


def print_bitmap(label: Label, copies_on_strip: int = 1) -> Image.Image:
    """The exact bitmap for DymoLabeler.print()."""
    engine = content_engine(label)
    if copies_on_strip > 1:
        engine = CopiesStripEngine(engine, copies_on_strip, mm(label.end_space_mm))
    bitmap, _ = _margins(label, engine, "print").render_with_meta(context_for(label))
    return bitmap


def preview(label: Label, colour: str = "White", copies_on_strip: int = 1) -> tuple[QImage, float]:
    """A picture of the finished label on its tape, and its length in mm."""
    engine = content_engine(label)
    if copies_on_strip > 1:
        engine = CopiesStripEngine(engine, copies_on_strip, mm(label.end_space_mm))
    bits, _ = _margins(label, engine, "preview").render_with_meta(context_for(label))
    # the tape is wider than what the head can print: centre it on the full tape
    tape_h = max(bits.height, mm(label.tape_mm))
    tape, ink = TAPE_COLOURS.get(colour, TAPE_COLOURS["White"])
    canvas = Image.new("RGB", (bits.width, tape_h), tape)
    inked = Image.new("RGB", bits.size, ink)
    canvas.paste(inked, (0, (tape_h - bits.height) // 2), mask=bits.convert("L"))
    data = canvas.tobytes()
    img = QImage(data, canvas.width, canvas.height, canvas.width * 3, QImage.Format.Format_RGB888).copy()
    return img, bits.width / PIXELS_PER_MM
