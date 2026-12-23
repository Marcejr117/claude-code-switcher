#!/usr/bin/env bash
# csw installer for Linux. Running it again updates csw.
#   Without cloning:  curl -fsSL https://raw.githubusercontent.com/Marcejr117/claude-code-switcher/main/install.sh | bash
#   With the proxy:   curl -fsSL https://raw.githubusercontent.com/Marcejr117/claude-code-switcher/main/install.sh | bash -s -- --with-proxy
#   From a clone:     ./install.sh [--with-proxy]
# --with-proxy also installs the official claude-code-proxy build (needed for Codex and Cursor accounts).
set -euo pipefail

ref="${CSW_REF:-main}"
bin_dir="${HOME}/.local/bin"
data_dir="${HOME}/.local/share/csw"
with_proxy=0
[ "${1:-}" = "--with-proxy" ] && with_proxy=1

python="$(python3 -c 'import sys, tomllib; print(sys.executable)' 2>/dev/null)" || {
    echo "csw necesita python3 3.11 o posterior" >&2; exit 1
}
command -v claude >/dev/null || echo "aviso: no encuentro Claude Code; instálalo antes de usar csw: https://claude.com/claude-code" >&2

temp="$(mktemp -d)"
trap 'rm -rf "$temp"' EXIT
here="$(cd "$(dirname "${BASH_SOURCE[0]:-.}")" && pwd)"
if [ ! -f "$here/csw" ]; then
    # Run through curl | bash: fetch the repository instead of a clone.
    curl -fsSL "https://github.com/Marcejr117/claude-code-switcher/archive/refs/heads/${ref}.tar.gz" | tar -xz -C "$temp"
    here="$(find "$temp" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
fi

# The modules first: csw loads them as it runs, and sessions already open may call it right now.
install -d "$data_dir"
install -m 644 "$here/modules"/*.py "$data_dir/"
# csw and its service run on the Python just checked, which may not be the system's.
sed "1s|.*|#!/usr/bin/env -S \"$python\"|" "$here/csw" > "$temp/csw"
sed "s|^ExecStart=.*python3|ExecStart=\"$python\"|" "$here/contrib/systemd/csw-router.service" > "$temp/csw-router.service"
install -Dm 755 "$temp/csw" "$bin_dir/csw"
rm -f "$data_dir"/{hot,shared,deepseek_compat}.py  # left by earlier versions
install -Dm 644 "$temp/csw-router.service" "${HOME}/.config/systemd/user/csw-router.service"
command -v systemctl >/dev/null && systemctl --user daemon-reload || true
# Skills that ship with csw (e.g. /delegar); other skills in that folder are left alone.
mkdir -p "${HOME}/.claude/skills" && cp -R "$here/contrib/skills/." "${HOME}/.claude/skills/"
echo "csw instalado en $bin_dir"
case ":$PATH:" in *":$bin_dir:"*) ;; *) echo "Añade $bin_dir a tu PATH (por ejemplo en ~/.bashrc)";; esac

if [ "$with_proxy" = 1 ]; then
    case "$(uname -m)" in aarch64|arm64) arch=arm64;; *) arch=amd64;; esac
    base="https://github.com/raine/claude-code-proxy/releases/latest/download"
    asset="claude-code-proxy-linux-${arch}.tar.gz"
    curl -fsSL "$base/$asset" -o "$temp/$asset"
    expected="$(curl -fsSL "$base/claude-code-proxy-linux-${arch}.sha256" | awk '{print $1}')"
    if [ "$(sha256sum "$temp/$asset" | awk '{print $1}')" != "$expected" ]; then
        echo "El hash de $asset no coincide con el publicado; no se instala el proxy" >&2; exit 1
    fi
    mkdir "$temp/proxy" && tar -xzf "$temp/$asset" -C "$temp/proxy"
    install -Dm 755 "$(find "$temp/proxy" -type f -name claude-code-proxy | head -n 1)" "$bin_dir/claude-code-proxy"
    install -Dm 644 "$here/contrib/systemd/claude-code-proxy.service" "${HOME}/.config/systemd/user/claude-code-proxy.service"
    install -Dm 644 "$here/contrib/systemd/claude-code-proxy@.service" "${HOME}/.config/systemd/user/claude-code-proxy@.service"
    systemctl --user daemon-reload
    echo "claude-code-proxy instalado ($("$bin_dir/claude-code-proxy" --version))"
fi

"$bin_dir/csw" init

echo
echo "Listo. Abre Claude Code como siempre (claude); con /model eliges el modelo de cualquiera de tus cuentas."
echo "  csw add <proveedor> <nombre>  añadir una cuenta: claude, codex, deepseek, glm, orcarouter o cursor"
echo "  csw                           tus cuentas y un menú"
echo "  csw help                      todas las órdenes"
