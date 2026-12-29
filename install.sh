#!/usr/bin/env bash
# Installs WYL and WYL AI: creates .venv next to this script and links both commands
# into /usr/local/bin.
# Usage: bash install.sh    (as your normal user; sudo is requested when needed)
set -euo pipefail

root="$(cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")" && pwd)"
bin_dir="/usr/local/bin"
commands=(wyl wyl-ai)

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

for name in "${commands[@]}"; do
    target="$bin_dir/$name"
    # A link left behind by another copy of WYL may be replaced; anything else may not.
    if [[ -e "$target" || -L "$target" ]] \
        && ! [[ -L "$target" && "$(readlink -- "$target")" == */bin/"$name" ]]; then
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

info "Linking the commands into $bin_dir..."
as_root mkdir -p "$bin_dir"
for name in "${commands[@]}"; do
    chmod +x "$root/bin/$name"
    as_root ln -sfn -- "$root/bin/$name" "$bin_dir/$name"
done

menu="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$menu"
cat >"$menu/wyl-ai.desktop" <<ENTRY
[Desktop Entry]
Type=Application
Name=WYL AI
Comment=AI assistant for authorized security testing
Exec=$bin_dir/wyl-ai
Icon=utilities-terminal
Terminal=true
Categories=System;Security;
ENTRY

info "Done. Start 'wyl-ai' (the assistant) or 'wyl' (the classic shell)."
