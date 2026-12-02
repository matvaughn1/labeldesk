#!/bin/bash
# Install LabelDesk for the current user: app menu entry, icon and a
# `labeldesk` command. Needs the labelle package (python-labelle / AUR
# labelle), which brings PyQt6, pyusb, Pillow, barcode and QR support.
set -e
here=$(cd "$(dirname "$0")" && pwd)
python3 -c "import labelle, PyQt6, usb" 2>/dev/null || {
    echo "LabelDesk needs labelle first. On Arch/CachyOS:  sudo pacman -S labelle   (or: yay -S labelle)"; exit 1; }
dest=${XDG_DATA_HOME:-$HOME/.local/share}/labeldesk
mkdir -p "$dest" "$HOME/.local/bin" "${XDG_DATA_HOME:-$HOME/.local/share}/applications" \
         "${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps"
rm -rf "$dest/labeldesk"
cp -r "$here/labeldesk" "$dest/"
chmod +x "$dest/labeldesk/resources/labeldesk-fix"
cat > "$HOME/.local/bin/labeldesk" <<LAUNCH
#!/bin/sh
cd "$dest" && exec python3 -m labeldesk "\$@"
LAUNCH
chmod +x "$HOME/.local/bin/labeldesk"
cp "$here/labeldesk/resources/labeldesk.svg" "${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps/labeldesk.svg"
cat > "${XDG_DATA_HOME:-$HOME/.local/share}/applications/labeldesk.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=LabelDesk
GenericName=Label Maker
Comment=Design and print labels on a DYMO label maker
Exec=$HOME/.local/bin/labeldesk
Icon=$dest/labeldesk/resources/labeldesk.svg
Categories=Office;Utility;
Keywords=label;dymo;labelmanager;labelle;printer;tape;
StartupWMClass=labeldesk
DESK
update-desktop-database "${XDG_DATA_HOME:-$HOME/.local/share}/applications" 2>/dev/null || true
# refresh the menu so the new entry and icon show up straight away (KDE / GNOME)
command -v kbuildsycoca6 >/dev/null && kbuildsycoca6 >/dev/null 2>&1 || true
gtk-update-icon-cache -q -t "${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor" 2>/dev/null || true
echo "LabelDesk installed. Find it in your app menu, or run: labeldesk"
