"""LabelDesk main window."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from PyQt6.QtCore import QSettings, QSize, Qt, QTimer
from PyQt6.QtGui import QAction, QFont, QIcon, QKeySequence, QPixmap
from PyQt6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
    QFontComboBox, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QMainWindow,
    QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QSlider, QSpinBox,
    QDoubleSpinBox, QStackedWidget, QToolButton, QVBoxLayout, QWidget,
)

from labelle.lib.constants import BarcodeType

from . import fixer, render
from .printer import PrinterService, State, Status
from .render import Block, Label

APP = "LabelDesk"
RES = Path(__file__).parent / "resources"
STATE_COLOURS = {State.READY: "#2e9d4f", State.PRINTING: "#2d6cc0", State.NOT_FOUND: "#8a8a8a",
                 State.BUSY: "#d08a1c", State.NEEDS_SWITCH: "#d08a1c", State.NO_PERMISSION: "#d08a1c",
                 State.ERROR: "#c8312c", State.NO_USB: "#c8312c"}
FIX_LABELS = {"permissions": "Fix it", "modeswitch": "Switch it to printer mode", "replug": "Try again"}


class StatusBar(QFrame):
    def __init__(self, on_fix):
        super().__init__()
        self.setObjectName("statusbar")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        self.dot = QLabel("●")
        self.dot.setFont(QFont(self.font().family(), 18))
        self.title = QLabel("Looking for the label maker…")
        f = self.title.font(); f.setPointSizeF(f.pointSizeF() * 1.25); f.setBold(True); self.title.setFont(f)
        self.detail = QLabel("")
        self.detail.setWordWrap(True)
        text = QVBoxLayout(); text.setSpacing(0)
        text.addWidget(self.title); text.addWidget(self.detail)
        self.button = QPushButton()
        self.button.setMinimumHeight(36)
        self.button.clicked.connect(lambda: on_fix(self.fix))
        self.button.hide()
        lay.addWidget(self.dot); lay.addLayout(text, 1); lay.addWidget(self.button)
        self.fix = ""
        self.state = State.NOT_FOUND

    def show_status(self, s: Status):
        self.state = s.state
        self.fix = s.fix
        self.dot.setStyleSheet(f"color: {STATE_COLOURS.get(s.state, '#888')}")
        self.title.setText(s.title)
        self.detail.setText(s.detail)
        self.detail.setVisible(bool(s.detail))
        self.button.setText(FIX_LABELS.get(s.fix, ""))
        self.button.setVisible(bool(s.fix))


class BlockEditor(QStackedWidget):
    """Edits one part of the label; calls changed() on every edit."""
    def __init__(self, changed):
        super().__init__()
        self.changed = changed
        self.block: Block | None = None
        self._loading = False

        # text
        t = QWidget(); tl = QVBoxLayout(t); tl.setContentsMargins(0, 0, 0, 0)
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("Type your label here.\nPress Enter for a second line.")
        f = self.text.font(); f.setPointSizeF(f.pointSizeF() * 1.4); self.text.setFont(f)
        self.text.setMaximumHeight(110)
        self.font_box = QFontComboBox()
        style = QHBoxLayout()
        self.bold, self.italic, self.underline = (self._toggle(c, tip) for c, tip in
                                                  (("B", "Bold"), ("I", "Italic"), ("U", "Underline")))
        self.bold.setStyleSheet("font-weight: bold"); self.italic.setStyleSheet("font-style: italic")
        self.underline.setStyleSheet("text-decoration: underline")
        for w in (self.bold, self.italic, self.underline):
            style.addWidget(w)
        style.addSpacing(12)
        self.align = QButtonGroup(self)
        self._align_buttons = []           # keep Python references until the layout owns them
        for i, sym in enumerate(("⯇ Left", "Centre", "Right ⯈")):
            b = QToolButton(); b.setText(sym); b.setCheckable(True)
            self.align.addButton(b, i)
            style.addWidget(b)
            self._align_buttons.append(b)
        style.addStretch()
        self.size = QSlider(Qt.Orientation.Horizontal); self.size.setRange(30, 100)
        self.frame = QCheckBox("Box around it")
        self.invert_t = QCheckBox("White on black")
        opts = QHBoxLayout(); opts.addWidget(self.frame); opts.addWidget(self.invert_t); opts.addStretch()
        form = QFormLayout()
        form.addRow("Font", self.font_box)
        form.addRow("Text size", self.size)
        tl.addWidget(self.text); tl.addLayout(style); tl.addLayout(form); tl.addLayout(opts); tl.addStretch()
        self.addWidget(t)

        # qr / barcode
        c = QWidget(); cl = QFormLayout(c); cl.setContentsMargins(0, 0, 0, 0)
        self.code = QLineEdit(); self.code.setPlaceholderText("Web address, text or number")
        self.code_type = QComboBox(); self.code_type.addItems([b.value for b in BarcodeType])
        self.code_type_label = QLabel("Barcode type")
        self.invert_c = QCheckBox("White on black")
        cl.addRow("Contents", self.code); cl.addRow(self.code_type_label, self.code_type); cl.addRow("", self.invert_c)
        self.addWidget(c)

        # picture
        p = QWidget(); pl = QVBoxLayout(p); pl.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.path = QLineEdit(); self.path.setReadOnly(True); self.path.setPlaceholderText("No picture chosen")
        browse = QPushButton("Choose picture…"); browse.clicked.connect(self._browse)
        row.addWidget(self.path, 1); row.addWidget(browse)
        self.invert_p = QCheckBox("White on black")
        hint = QLabel("Simple black-and-white logos and icons print best.")
        hint.setStyleSheet("color: palette(mid)")
        pl.addLayout(row); pl.addWidget(self.invert_p); pl.addWidget(hint); pl.addStretch()
        self.addWidget(p)

        for sig in (self.text.textChanged, self.font_box.currentFontChanged, self.size.valueChanged,
                    self.frame.toggled, self.invert_t.toggled, self.code.textChanged,
                    self.code_type.currentIndexChanged, self.invert_c.toggled, self.invert_p.toggled,
                    self.bold.toggled, self.italic.toggled, self.underline.toggled, self.align.idClicked):
            sig.connect(self._save)

    def _toggle(self, text, tip):
        b = QToolButton(); b.setText(text); b.setCheckable(True); b.setToolTip(tip); b.setMinimumWidth(32)
        return b

    def _browse(self):
        f, _ = QFileDialog.getOpenFileName(self, "Choose a picture", str(Path.home()),
                                           "Pictures (*.png *.jpg *.jpeg *.bmp *.gif *.webp)")
        if f:
            self.path.setText(f)
            self._save()

    def load(self, b: Block):
        self._loading = True
        self.block = b
        self.setCurrentIndex({"text": 0, "qr": 1, "barcode": 1, "picture": 2}[b.kind])
        self.text.setPlainText(b.text)
        self.font_box.setCurrentFont(QFont(b.font) if b.font else QFont())
        self.bold.setChecked(b.bold); self.italic.setChecked(b.italic); self.underline.setChecked(b.underline)
        self.align.button({"left": 0, "center": 1, "right": 2}.get(b.align, 1)).setChecked(True)
        self.size.setValue(b.size)
        self.frame.setChecked(b.frame)
        for w in (self.invert_t, self.invert_c, self.invert_p):
            w.setChecked(b.invert)
        self.code.setText(b.text)
        self.code_type.setCurrentText(b.barcode_type)
        self.code_type.setVisible(b.kind == "barcode"); self.code_type_label.setVisible(b.kind == "barcode")
        self.code.setPlaceholderText("Web address, text or number" if b.kind == "qr" else "Numbers or text")
        self.path.setText(b.path)
        self._loading = False

    def _save(self, *_):
        if self._loading or not self.block:
            return
        b = self.block
        if b.kind == "text":
            b.text = self.text.toPlainText()
            b.font = self.font_box.currentFont().family()
            b.bold, b.italic, b.underline = self.bold.isChecked(), self.italic.isChecked(), self.underline.isChecked()
            b.align = ("left", "center", "right")[max(0, self.align.checkedId())]
            b.size = self.size.value()
            b.frame = self.frame.isChecked()
            b.invert = self.invert_t.isChecked()
        elif b.kind in ("qr", "barcode"):
            b.text = self.code.text()
            b.barcode_type = self.code_type.currentText()
            b.invert = self.invert_c.isChecked()
        else:
            b.path = self.path.text()
            b.invert = self.invert_p.isChecked()
        self.changed()


class CutDialog(QDialog):
    """Between copies: the cutter can't be seen over USB, so ask."""
    def __init__(self, parent, done: int, total: int):
        super().__init__(parent)
        self.setWindowTitle("Cut this label")
        lay = QVBoxLayout(self)
        big = QLabel(f"Copy {done} of {total} is printed.")
        f = big.font(); f.setPointSizeF(f.pointSizeF() * 1.5); f.setBold(True); big.setFont(f)
        lay.addWidget(big)
        lay.addWidget(QLabel("Press the cut button on the label maker, take the label,\n"
                             "then press Next (or Enter) for the next one."))
        bb = QDialogButtonBox()
        self.next = bb.addButton(f"Next  ({done + 1} of {total})", QDialogButtonBox.ButtonRole.AcceptRole)
        bb.addButton("Stop", QDialogButtonBox.ButtonRole.RejectRole)
        self.next.setDefault(True); self.next.setMinimumHeight(40)
        bb.accepted.connect(self.accept); bb.rejected.connect(self.reject)
        lay.addWidget(bb)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP)
        self.setWindowIcon(QIcon(str(RES / "labeldesk.svg")))
        self.settings = QSettings("LabelDesk", "LabelDesk")
        self.label = self._restore_label()
        self.printer = PrinterService(self)
        self.job: dict | None = None
        self.current_file: Path | None = None
        self._last_status = Status(State.NOT_FOUND, "")
        self._render_ok = False

        central = QWidget(); root = QVBoxLayout(central); root.setContentsMargins(12, 12, 12, 12)
        self.status = StatusBar(self.fix)
        root.addWidget(self.status)

        body = QHBoxLayout()
        # left: parts of the label
        left = QVBoxLayout()
        left.addWidget(self._heading("What's on the label"))
        self.parts = QListWidget()
        self.parts.setMaximumHeight(140)
        self.parts.currentRowChanged.connect(self._select)
        left.addWidget(self.parts)
        add = QHBoxLayout()
        for kind, text in (("text", "+ Text"), ("qr", "+ QR code"), ("barcode", "+ Barcode"), ("picture", "+ Picture")):
            b = QPushButton(text); b.clicked.connect(lambda _, k=kind: self.add_block(k)); add.addWidget(b)
        left.addLayout(add)
        order = QHBoxLayout()
        for text, fn in (("Move left", lambda: self.move_block(-1)), ("Move right", lambda: self.move_block(1)),
                         ("Remove", self.remove_block)):
            b = QPushButton(text); b.clicked.connect(fn); order.addWidget(b)
        left.addLayout(order)
        left.addSpacing(8)
        self.editor = BlockEditor(self.changed)
        left.addWidget(self.editor, 1)
        lw = QWidget(); lw.setLayout(left); lw.setMinimumWidth(380); lw.setMaximumWidth(460)
        body.addWidget(lw)

        # right: preview and printing
        right = QVBoxLayout()
        right.addWidget(self._heading("Preview"))
        self.preview = QLabel(); self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        scroll = QScrollArea(); scroll.setWidget(self.preview); scroll.setWidgetResizable(True)
        scroll.setMinimumHeight(200)
        right.addWidget(scroll, 1)
        self.info = QLabel(""); self.info.setWordWrap(True)
        right.addWidget(self.info)

        opts = QFormLayout()
        self.tape = QComboBox(); self.tape.addItems([f"{t} mm" for t in render.TAPE_SIZES])
        self.colour = QComboBox(); self.colour.addItems(render.TAPE_COLOURS)
        tape_row = QHBoxLayout(); tape_row.addWidget(self.tape); tape_row.addWidget(QLabel("colour")); tape_row.addWidget(self.colour); tape_row.addStretch()
        opts.addRow("Tape", tape_row)
        self.copies = QSpinBox(); self.copies.setRange(1, 99)
        self.copy_mode = QComboBox()
        self.copy_mode.addItems(["Stop after each one so I can cut it", "All in one strip with cut marks"])
        copy_row = QHBoxLayout(); copy_row.addWidget(self.copies); copy_row.addWidget(self.copy_mode, 1)
        opts.addRow("Copies", copy_row)
        self.min_len = QDoubleSpinBox(); self.min_len.setRange(0, 300); self.min_len.setSuffix(" mm")
        self.min_len.setSpecialValueText("as short as possible")
        self.end_space = QDoubleSpinBox(); self.end_space.setRange(8.1, 30); self.end_space.setSuffix(" mm")
        self.end_space.setToolTip("The cutter is 8.1 mm from the print head, so this is the least blank tape possible.")
        len_row = QHBoxLayout(); len_row.addWidget(self.min_len); len_row.addWidget(QLabel("blank at each end")); len_row.addWidget(self.end_space); len_row.addStretch()
        opts.addRow("Length", len_row)
        right.addLayout(opts)

        self.print_btn = QPushButton("Print")
        self.print_btn.setMinimumHeight(52)
        f = self.print_btn.font(); f.setPointSizeF(f.pointSizeF() * 1.5); f.setBold(True); self.print_btn.setFont(f)
        self.print_btn.clicked.connect(self.start_print)
        right.addWidget(self.print_btn)
        body.addLayout(right, 1)
        root.addLayout(body, 1)
        self.setCentralWidget(central)
        self._menus()

        self.tape.setCurrentIndex(render.TAPE_SIZES.index(self.label.tape_mm) if self.label.tape_mm in render.TAPE_SIZES else 2)
        self.colour.setCurrentText(self.settings.value("colour", "White"))
        self.min_len.setValue(self.label.min_length_mm)
        self.end_space.setValue(self.label.end_space_mm)
        for w, sig in ((self.tape, "currentIndexChanged"), (self.colour, "currentIndexChanged"),
                       (self.copies, "valueChanged"), (self.copy_mode, "currentIndexChanged"),
                       (self.min_len, "valueChanged"), (self.end_space, "valueChanged")):
            getattr(w, sig).connect(self._options_changed)

        self._debounce = QTimer(self); self._debounce.setSingleShot(True); self._debounce.setInterval(120)
        self._debounce.timeout.connect(self.update_preview)
        self.printer.status.connect(self._on_status)
        self.printer.printed.connect(self._on_printed)
        self.printer.failed.connect(self._on_failed)
        self._fill_parts(0)
        self.resize(self.settings.value("size", QSize(1100, 640)))
        self.update_preview()

    # ── layout helpers ──
    def _heading(self, text):
        l = QLabel(text); f = l.font(); f.setBold(True); f.setPointSizeF(f.pointSizeF() * 1.1); l.setFont(f)
        return l

    def _menus(self):
        m = self.menuBar().addMenu("&Label")
        for text, key, fn in (("New", QKeySequence.StandardKey.New, self.new_label),
                              ("Open…", QKeySequence.StandardKey.Open, self.open_label),
                              ("Save…", QKeySequence.StandardKey.Save, self.save_label),
                              ("Print", QKeySequence.StandardKey.Print, self.start_print)):
            a = QAction(text, self); a.setShortcut(key); a.triggered.connect(fn); m.addAction(a)
        self.recent_menu = self.menuBar().addMenu("&Recent")
        self.recent_menu.aboutToShow.connect(self._fill_recent)
        h = self.menuBar().addMenu("&Help")
        a = QAction("Fix label maker access…", self); a.triggered.connect(lambda: self.fix("permissions")); h.addAction(a)
        a = QAction("Look for the label maker again", self); a.triggered.connect(self.printer.refresh); h.addAction(a)

    # ── the design ──
    def _restore_label(self) -> Label:
        try:
            return Label.from_dict(json.loads(self.settings.value("current", "")))
        except Exception:
            return Label()

    def _fill_parts(self, select: int):
        self.parts.blockSignals(True)
        self.parts.clear()
        for b in self.label.blocks:
            self.parts.addItem(b.title())
        self.parts.blockSignals(False)
        self.parts.setCurrentRow(max(0, min(select, len(self.label.blocks) - 1)))
        self._select(self.parts.currentRow())

    def _select(self, row: int):
        if 0 <= row < len(self.label.blocks):
            self.editor.load(self.label.blocks[row])
            if self.label.blocks[row].kind == "text":
                self.editor.text.setFocus()

    def add_block(self, kind: str):
        self.label.blocks.append(Block(kind=kind, bold=kind == "text"))
        self._fill_parts(len(self.label.blocks) - 1)
        if kind == "picture":
            self.editor._browse()
        self.changed()

    def remove_block(self):
        row = self.parts.currentRow()
        if len(self.label.blocks) <= 1:
            self.label.blocks = [Block()]
        else:
            del self.label.blocks[row]
        self._fill_parts(row)
        self.changed()

    def move_block(self, d: int):
        row = self.parts.currentRow(); new = row + d
        if 0 <= new < len(self.label.blocks):
            bl = self.label.blocks
            bl[row], bl[new] = bl[new], bl[row]
            self._fill_parts(new)
            self.changed()

    def changed(self):
        row = self.parts.currentRow()
        if 0 <= row < self.parts.count():
            self.parts.item(row).setText(self.label.blocks[row].title())
        self._debounce.start()

    def _options_changed(self, *_):
        self.label.tape_mm = render.TAPE_SIZES[self.tape.currentIndex()]
        self.label.min_length_mm = self.min_len.value()
        self.label.end_space_mm = self.end_space.value()
        self._debounce.start()

    def _strip_copies(self) -> int:
        return self.copies.value() if self.copy_mode.currentIndex() == 1 else 1

    def update_preview(self):
        try:
            if self.label.is_empty():
                raise ValueError("Type something to see your label.")
            img, length = render.preview(self.label, self.colour.currentText(), self._strip_copies())
            pm = QPixmap.fromImage(img)
            avail = max(200, self.preview.width() - 20)
            scale = min(6.0, max(1.0, avail / max(1, pm.width())), 220 / max(1, pm.height()))
            self.preview.setPixmap(pm.scaled(int(pm.width() * scale), int(pm.height() * scale),
                                             Qt.AspectRatioMode.KeepAspectRatio,
                                             Qt.TransformationMode.FastTransformation))
            each = " in total" if self._strip_copies() > 1 else ""
            self.info.setText(f"About {length / 10:.1f} cm long{each}.")
            self.info.setStyleSheet("")
            self._render_ok = True
        except Exception as e:     # noqa: BLE001 - shown to the user
            self.preview.setPixmap(QPixmap())
            msg = str(e) or e.__class__.__name__
            if "QR" in msg or "Too much" in msg:
                msg = "That's too much for a QR code on this tape. Use a shorter text or wider tape."
            elif "Barcode" in msg:
                msg = f"That can't be made into a {self._current_barcode_type()} barcode. Check the numbers, or pick code128."
            self.info.setText(msg)
            self.info.setStyleSheet("color: #c8312c" if not self.label.is_empty() else "color: palette(mid)")
            self._render_ok = False
        self._update_print_button()
        self.settings.setValue("current", json.dumps(self.label.to_dict()))

    def _current_barcode_type(self):
        row = self.parts.currentRow()
        return self.label.blocks[row].barcode_type if 0 <= row < len(self.label.blocks) else "this"

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._debounce.start()

    # ── files and recent ──
    def new_label(self):
        self.label = Label(tape_mm=self.label.tape_mm, end_space_mm=self.label.end_space_mm)
        self.current_file = None
        self._fill_parts(0)
        self.changed()

    def open_label(self):
        f, _ = QFileDialog.getOpenFileName(self, "Open label", str(self._label_dir()), "Labels (*.label)")
        if f:
            self._load(Label.from_dict(json.loads(Path(f).read_text())))
            self.current_file = Path(f)

    def save_label(self):
        start = str(self.current_file or self._label_dir() / "label.label")
        f, _ = QFileDialog.getSaveFileName(self, "Save label", start, "Labels (*.label)")
        if f:
            if not f.endswith(".label"):
                f += ".label"
            Path(f).write_text(json.dumps(self.label.to_dict(), indent=1))
            self.current_file = Path(f)

    def _label_dir(self) -> Path:
        d = Path.home() / "Documents" / "Labels"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _load(self, label: Label):
        self.label = label
        self.tape.setCurrentIndex(render.TAPE_SIZES.index(label.tape_mm) if label.tape_mm in render.TAPE_SIZES else 2)
        self.min_len.setValue(label.min_length_mm)
        self.end_space.setValue(label.end_space_mm)
        self._fill_parts(0)
        self.changed()

    def _remember(self):
        rec = json.loads(self.settings.value("recent", "[]"))
        cur = self.label.to_dict()
        rec = [r for r in rec if r != cur]
        rec.insert(0, cur)
        self.settings.setValue("recent", json.dumps(rec[:15]))

    def _fill_recent(self):
        self.recent_menu.clear()
        rec = json.loads(self.settings.value("recent", "[]"))
        if not rec:
            a = self.recent_menu.addAction("Labels you print will show up here"); a.setEnabled(False)
        for d in rec:
            lab = Label.from_dict(d)
            names = ", ".join(b.title().split(": ", 1)[-1] for b in lab.blocks)
            a = self.recent_menu.addAction(f"{names[:50]}  ({lab.tape_mm} mm)")
            a.triggered.connect(lambda _, d=d: self._load(Label.from_dict(d)))

    # ── printer ──
    def _on_status(self, s: Status):
        self._last_status = s
        self.status.show_status(s)
        self._update_print_button()

    def _update_print_button(self):
        ready = self._last_status.state == State.READY and self._render_ok and self.job is None
        self.print_btn.setEnabled(ready)
        n = self.copies.value()
        self.print_btn.setText("Printing…" if self.job else (f"Print {n} copies" if n > 1 else "Print"))

    def start_print(self):
        if not self.print_btn.isEnabled():
            return
        try:
            total = self.copies.value()
            strip = self._strip_copies()
            bitmap = render.print_bitmap(self.label, strip)
        except Exception as e:     # noqa: BLE001
            QMessageBox.warning(self, APP, f"This label can't be printed:\n{e}")
            return
        self._remember()
        jobs = 1 if strip > 1 else total
        self.job = {"bitmap": bitmap, "tape": self.label.tape_mm, "total": jobs}
        self._update_print_button()
        self.printer.print_copy(bitmap, self.label.tape_mm, 1, jobs)

    def _on_printed(self, done: int, total: int):
        if not self.job:
            return
        if done < total:
            dlg = CutDialog(self, done, total)
            if dlg.exec() == QDialog.DialogCode.Accepted:
                self.printer.print_copy(self.job["bitmap"], self.job["tape"], done + 1, total)
                return
        self.job = None
        self._update_print_button()

    def _on_failed(self, s: Status):
        job = self.job
        self.job = None
        self.status.show_status(s)
        self._update_print_button()
        if s.fix in ("permissions", "modeswitch"):
            if QMessageBox.question(self, APP, f"{s.title}.\n\n{s.detail}\n\nFix it now and print again?") \
                    == QMessageBox.StandardButton.Yes and self.fix(s.fix) and job:
                self.job = job
                QTimer.singleShot(2500, lambda: self.printer.print_copy(job["bitmap"], job["tape"], 1, job["total"]))
        else:
            QMessageBox.warning(self, APP, f"{s.title}.\n\n{s.detail}")

    def fix(self, kind: str) -> bool:
        if kind == "replug":
            self.printer.refresh()
            return True
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            ok, msg = fixer.run_fix()
        finally:
            QApplication.restoreOverrideCursor()
        if ok:
            self.printer.refresh()
            self.statusBar().showMessage(msg, 8000)
        else:
            QMessageBox.warning(self, APP, msg)
        return ok

    def closeEvent(self, e):
        self.settings.setValue("size", self.size())
        self.settings.setValue("colour", self.colour.currentText())
        self.settings.setValue("current", json.dumps(self.label.to_dict()))
        self.printer.shutdown()
        super().closeEvent(e)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP)
    app.setDesktopFileName("labeldesk")
    w = MainWindow()
    w.show()
    sys.exit(app.exec())
