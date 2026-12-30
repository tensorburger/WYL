#!/usr/bin/env bash
# Installs WYL: creates .venv next to this script and links the command, so that
# wyl, WYL, /wyl and /WYL all open it.
# Usage: bash install.sh    (as your normal user; sudo is requested when needed)
set -euo pipefail

root="$(cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")" && pwd)"
# WYL_LINK_ROOT is only set by tests.
link_root="${WYL_LINK_ROOT:-}"
bin_dir="$link_root/usr/local/bin"
links=("$bin_dir/wyl" "$bin_dir/WYL" "$link_root/wyl" "$link_root/WYL")

info() { printf '\033[1;36m[WYL]\033[0m %s\n' "$*"; }
fail() { printf '\033[1;31m[WYL]\033[0m %s\n' "$*" >&2; exit 1; }

as_root() {
    if [[ $EUID -eq 0 ]]; then
        "$@"
    elif command -v sudo >/dev/null; then
        sudo "$@"
    else
        fail "Root access is needed for: $* (sudo was not found)"
    fi
}

[[ "$(uname -s)" == "Linux" ]] || fail "WYL runs on Linux (Kali)."
command -v python3 >/dev/null || fail "python3 was not found. Run: sudo apt install python3"
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' \
    || fail "Python 3.11 or newer is required (found: $(python3 -V))."

# A link left behind by another copy of WYL may be replaced; anything else may not.
is_ours() { [[ -L "$1" && "$(readlink -- "$1")" == */bin/"$2" ]]; }
for target in "${links[@]}"; do
    if [[ -e "$target" || -L "$target" ]] && ! is_ours "$target" wyl; then
        fail "$target already exists and does not belong to WYL. Move it away first."
    fi
done

# Virtual environments need symbolic links, which VM shared folders do not support.
probe="$root/.symlink-test.$$"
if ! ln -s "$root" "$probe" 2>/dev/null; then
    fail "This folder does not support symbolic links (shared folder?). Copy WYL to your home first: cp -r '$root' ~/wyl && bash ~/wyl/install.sh"
fi
rm -f -- "$probe"

if ! python3 -c 'import ensurepip, venv' 2>/dev/null; then
    info "Installing python3-venv..."
    as_root apt-get update
    as_root apt-get install -y python3-venv
fi

info "Creating the virtual environment..."
python3 -m venv "$root/.venv"
info "Installing Python packages..."
"$root/.venv/bin/python" -m pip install --quiet --disable-pip-version-check -r "$root/requirements.txt"

info "Linking the command..."
chmod +x "$root/bin/wyl"
as_root mkdir -p "$bin_dir"
for target in "${links[@]}"; do
    as_root ln -sfn -- "$root/bin/wyl" "$target"
done

menu="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$menu"
cat >"$menu/wyl.desktop" <<ENTRY
[Desktop Entry]
Type=Application
Name=WYL
Comment=Security tools that set themselves up
Exec=$bin_dir/wyl
Icon=utilities-terminal
Terminal=true
Categories=System;Security;
ENTRY

# Earlier versions had a second program called WYL AI.
if is_ours "$bin_dir/wyl-ai" wyl-ai; then
    as_root rm -f -- "$bin_dir/wyl-ai"
fi
rm -f -- "$menu/wyl-ai.desktop"

info "Done. Type  /WYL  (or wyl) to start."
