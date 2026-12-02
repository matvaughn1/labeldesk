"""Finding the label maker, working out what's wrong with it, and printing.

Everything USB happens on one worker thread so the window never freezes.
The window gets a Status (what to show, and whether there's a one-click fix)
every time something changes.
"""
from __future__ import annotations

import errno
import logging
import time
from dataclasses import dataclass
from enum import Enum

import usb.core
import usb.util
from PIL import Image
from PyQt6.QtCore import QObject, QThread, QTimer, pyqtSignal, pyqtSlot

from labelle.lib.constants import DEV_VENDOR, HID_INTERFACE_CLASS, PRINTER_INTERFACE_CLASS, SUPPORTED_PRODUCTS
from labelle.lib.devices.dymo_labeler import DymoLabeler
from labelle.lib.devices.usb_device import UsbDevice

LOG = logging.getLogger(__name__)


class State(Enum):
    NO_USB = "no_usb"                 # libusb missing: can't talk USB at all
    NOT_FOUND = "not_found"
    NEEDS_SWITCH = "needs_switch"     # printer is pretending to be a USB stick
    NO_PERMISSION = "no_permission"
    BUSY = "busy"
    READY = "ready"
    PRINTING = "printing"
    ERROR = "error"


@dataclass
class Status:
    state: State
    title: str
    detail: str = ""
    fix: str = ""                     # "" | "permissions" | "modeswitch" | "replug"
    name: str = ""


def _friendly_name(dev) -> str:
    name = SUPPORTED_PRODUCTS.get(dev.idProduct, "DYMO label maker")
    return name.split(" (")[0].split(" WARNING")[0]


def _interface_classes(dev) -> set[int]:
    try:
        return {intf.bInterfaceClass for cfg in dev for intf in cfg}
    except usb.core.USBError:
        return set()


def _is_permission(e: BaseException) -> bool:
    if isinstance(e, ValueError):     # pyusb: "The device has no langid" = can't open it
        return True
    no = getattr(e, "errno", None) or getattr(e, "backend_error_code", None)
    return no in (errno.EACCES, errno.EPERM, -3)


def _is_busy(e: BaseException) -> bool:
    return getattr(e, "errno", None) == errno.EBUSY or getattr(e, "backend_error_code", None) == -6


def find_devices():
    return list(usb.core.find(find_all=True, idVendor=DEV_VENDOR))


def diagnose(cache: dict) -> tuple[Status, object | None]:
    """Look at the USB bus and say how the label maker is doing."""
    try:
        devs = find_devices()
    except usb.core.NoBackendError:
        return Status(State.NO_USB, "Can't use USB",
                      "The libusb library is missing. Install the 'libusb' package, then restart LabelDesk."), None
    if not devs:
        cache.clear()
        return Status(State.NOT_FOUND, "Label maker not found",
                      "Plug it into a USB port and switch it on."), None
    # prefer one that's already a printer
    devs.sort(key=lambda d: not (_interface_classes(d) & {PRINTER_INTERFACE_CLASS, HID_INTERFACE_CLASS}))
    dev = devs[0]
    name = _friendly_name(dev)
    if not (_interface_classes(dev) & {PRINTER_INTERFACE_CLASS, HID_INTERFACE_CLASS}):
        return Status(State.NEEDS_SWITCH, f"{name} is in storage mode",
                      "It's acting like a USB stick instead of a printer. LabelDesk can switch it over.",
                      fix="modeswitch", name=name), dev
    key = (dev.bus, dev.address)
    if cache.get("ready") == key:
        return Status(State.READY, f"{name} is ready", name=name), dev
    try:
        _ = dev.manufacturer          # actually opens the device
    except (ValueError, usb.core.USBError) as e:
        if _is_permission(e):
            return Status(State.NO_PERMISSION, f"{name} found, but it's locked",
                          "Your account isn't allowed to use it yet. LabelDesk can fix that (it will ask for "
                          "your password once).", fix="permissions", name=name), dev
        if _is_busy(e):
            return Status(State.BUSY, f"{name} is busy",
                          "Another program is using it. Close other label programs and it will come back.",
                          name=name), dev
        return Status(State.ERROR, f"{name} isn't answering",
                      f"Unplug it, wait two seconds and plug it back in. ({e})", fix="replug", name=name), dev
    finally:
        try:
            usb.util.dispose_resources(dev)
        except Exception:
            pass
    cache["ready"] = key
    return Status(State.READY, f"{name} is ready", name=name), dev


class PrintError(Exception):
    def __init__(self, status: Status):
        super().__init__(status.title)
        self.status = status


def print_once(bitmap: Image.Image, tape_mm: int, attempts: int = 3) -> None:
    """Send one label, healing the usual USB hiccups on the way."""
    last: BaseException | None = None
    for attempt in range(attempts):
        status, dev = diagnose({})
        if status.state != State.READY:
            raise PrintError(status)
        try:
            ud = UsbDevice(dev)
            ud.setup()
            labeler = DymoLabeler(tape_size_mm=tape_mm)
            labeler._device = ud      # the public setter swallows setup errors
            labeler.print(bitmap)
            return
        except Exception as e:        # noqa: BLE001 - any USB failure gets the same cure
            last = e
            LOG.warning("print attempt %d failed: %r", attempt + 1, e)
            if _is_permission(e):
                raise PrintError(Status(State.NO_PERMISSION, "The label maker is locked",
                                        "LabelDesk can fix that (it will ask for your password once).",
                                        fix="permissions")) from e
            # a stuck interface usually clears with a USB reset
            try:
                dev.reset()
            except Exception:
                pass
            try:
                usb.util.dispose_resources(dev)
            except Exception:
                pass
            time.sleep(1.5)
    raise PrintError(Status(State.ERROR, "Printing didn't work",
                            f"Check there's tape in it, then unplug it and plug it back in. ({last})",
                            fix="replug"))


class _Worker(QObject):
    status = pyqtSignal(object)
    printed = pyqtSignal(int, int)        # copy number just finished, total
    failed = pyqtSignal(object)           # Status
    finished = pyqtSignal()

    def __init__(self):
        super().__init__()
        self._cache: dict = {}
        self._last: Status | None = None
        self.printing = False

    @pyqtSlot()
    def poll(self):
        if self.printing:
            return
        s, _ = diagnose(self._cache)
        if self._last is None or (s.state, s.title, s.detail) != (self._last.state, self._last.title, self._last.detail):
            self._last = s
            self.status.emit(s)

    @pyqtSlot(object, int, int, int)
    def print_job(self, bitmap, tape_mm, copy_no, total):
        self.printing = True
        self.status.emit(Status(State.PRINTING, f"Printing {copy_no} of {total}…" if total > 1 else "Printing…"))
        try:
            print_once(bitmap, tape_mm)
            self.printed.emit(copy_no, total)
        except PrintError as e:
            self._cache.clear()
            self.failed.emit(e.status)
        finally:
            self.printing = False
            self._last = None
            self.poll()


class PrinterService(QObject):
    """Owned by the window. Emits status changes; prints on request."""
    status = pyqtSignal(object)
    printed = pyqtSignal(int, int)
    failed = pyqtSignal(object)
    _poll = pyqtSignal()
    _print = pyqtSignal(object, int, int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._thread = QThread(self)
        self._worker = _Worker()
        self._worker.moveToThread(self._thread)
        self._poll.connect(self._worker.poll)
        self._print.connect(self._worker.print_job)
        self._worker.status.connect(self.status)
        self._worker.printed.connect(self.printed)
        self._worker.failed.connect(self.failed)
        self._thread.start()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._poll.emit)
        self._timer.start(2000)
        QTimer.singleShot(0, self._poll.emit)

    def refresh(self):
        self._worker._cache.clear()
        self._worker._last = None
        self._poll.emit()

    def print_copy(self, bitmap: Image.Image, tape_mm: int, copy_no: int, total: int):
        self._print.emit(bitmap, tape_mm, copy_no, total)

    def shutdown(self):
        self._timer.stop()
        self._thread.quit()
        self._thread.wait(3000)
