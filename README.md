# LabelDesk

A friendly app for DYMO LabelManager label makers on Linux, built on
[labelle](https://github.com/labelle-org/labelle)'s printer driver.

- Type a label and see exactly how it will print, on the right tape colour.
- Text (any font, several lines, bold/italic/underline, box, white-on-black),
  QR codes, barcodes and pictures, side by side.
- Copies: stops after each one so you can press the cutter (the LabelManager's
  cutter is mechanical and can't be seen over USB), or prints them all on one
  strip with dotted cut marks.
- Fixes itself: notices when the label maker is unplugged, locked (USB
  permissions), stuck in "USB stick" mode, or busy, and offers a one-click fix.
  Fixes that need admin rights use the desktop's normal password prompt
  (pkexec) once; failed prints are retried after a USB reset.
- Remembers your last label, keeps recent labels, and saves/opens `.label` files.

## Install

Needs `labelle` (`sudo pacman -S labelle` on Arch/CachyOS), then:

    ./install.sh

It appears in the app menu as **LabelDesk** (or run `labeldesk`).
