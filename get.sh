#!/usr/bin/env bash
# One-line installer for Kali, handed out by share.py:
#   curl -fsSL http://<windows-ip>:8765/kur | bash
# Run it again to update WYL; settings and own tools are kept.
set -euo pipefail

base="@BASE@"
target="${XDG_DATA_HOME:-${HOME:?}/.local/share}/wyl"

# Everything is in a function, so that a broken download never runs half a script.
main() {
    if [[ $EUID -eq 0 && -n "${SUDO_USER:-}" ]]; then
        echo "Run this without sudo; it asks for your password when needed." >&2
        exit 1
    fi
    download="$(mktemp -d)"
    trap 'rm -rf -- "${download:?}"' EXIT
    echo "Downloading WYL from $base ..."
    curl -fsSL "$base/wyl.tar.gz" -o "$download/wyl.tar.gz"
    mkdir "$download/new"
    tar -xzf "$download/wyl.tar.gz" -C "$download/new"
    [[ -f "$download/new/install.sh" ]] || { echo "The download is not complete." >&2; exit 1; }

    mkdir -p "$target"
    # Old program files must not linger. ":?" stops the script if the variable were ever empty.
    rm -rf -- "${target:?}/core" "${target:?}/locales" "${target:?}/bin"
    rm -f -- "${target:?}/wyl_ai.py"
    if [[ -f "$target/config.json" ]]; then
        rm -f -- "$download/new/config.json"
    fi
    cp -R "$download/new/." "$target/"
    # stdin is the pipe from curl; sudo asks on the terminal itself.
    bash "$target/install.sh" </dev/null
}

main "$@"
