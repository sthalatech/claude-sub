#!/bin/sh
# Invoked as root by claude-sub's first-boot setup, or manually for a retrofit.
set -eu
[ "$(id -u)" = 0 ] || { echo 'roborev install: run with sudo' >&2; exit 1; }
user=${1:-${SUDO_USER:-exedev}}
home=$(getent passwd "$user" | cut -d: -f6)
group=$(id -gn "$user")
[ -n "$home" ] && [ "$user" != root ] || { echo 'roborev install: specify the Shelley login user' >&2; exit 1; }
dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
lib=/usr/local/lib/claude-sub/roborev
conf=/etc/claude-sub
is_hub=no
if [ "$(hostname -s)" = roborev-sthala ]; then is_hub=yes; fi
for cmd in python3 git curl openssl systemctl shelley; do
    command -v "$cmd" >/dev/null || { echo "roborev install: missing $cmd" >&2; exit 1; }
done
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
install -d -m 0755 "$lib" "$conf"
cat >"$work/claude-sub-roborev-worker.service" <<UNIT
[Unit]
Description=RoboRev review and Shelley fix worker
Wants=network-online.target shelley.socket
After=network-online.target shelley.socket

[Service]
Type=simple
User=$user
Environment="HOME=$home"
Environment="PATH=/usr/local/bin:/usr/bin:/bin"
# Optional fleet-wide fallback for fix conversations; normally the fixer inherits
# the model of the session that committed. See /etc/claude-sub/roborev-worker.env.
EnvironmentFile=-$conf/roborev-worker.env
UMask=0077
ExecStart=/usr/local/bin/roborev-link worker
Restart=on-failure
RestartSec=5s

[Install]
WantedBy=multi-user.target
UNIT

install_changed() {
    if [ ! -f "$3" ] || ! cmp -s "$2" "$3"; then
        install -m "$1" "$2" "$3.new"
        mv -fT "$3.new" "$3"
        changed=yes
    fi
}

if [ "$is_hub" = yes ]; then
    version=0.76.0
    case $(uname -m) in
        x86_64) arch=amd64; digest=572c1dfb6fb4a440960d21f4c968635a495b0e651c0046ee999074195737d4b6 ;;
        aarch64) arch=arm64; digest=5bf2fc55fa4150fd2690db9f95688bc13764f53b5e9b44e1a9987ae21b39bb23 ;;
        *) echo 'roborev install: unsupported hub architecture' >&2; exit 1 ;;
    esac
    if ! id roborev-hub >/dev/null 2>&1; then
        useradd --system --user-group --home-dir /var/lib/roborev-hub --shell /usr/sbin/nologin roborev-hub
    fi
    install -d -m 0700 -o roborev-hub -g roborev-hub /var/lib/roborev-hub /var/lib/roborev-hub/daemon
    changed=no
    if [ ! -x /usr/local/bin/roborev ] || [ "$(/usr/local/bin/roborev version)" != "roborev v$version" ]; then
        asset=roborev_${version}_linux_${arch}.tar.gz
        curl --proto '=https' -fsSL --retry 3 --max-time 120 \
            "https://github.com/kenn-io/roborev/releases/download/v$version/$asset" -o "$work/$asset"
        printf '%s  %s\n' "$digest" "$work/$asset" | sha256sum -c -
        tar -xzf "$work/$asset" -C "$work" roborev
        install_changed 0755 "$work/roborev" /usr/local/bin/roborev
    fi
    if [ ! -s "$conf/roborev-local-token" ]; then
        (umask 077; openssl rand -hex 32 >"$conf/roborev-local-token")
    fi
    chown root:"$group" "$conf/roborev-local-token"
    chmod 0640 "$conf/roborev-local-token"
    install_changed 0640 "$conf/roborev-local-token" "$conf/roborev-hub-token"
    chown root:roborev-hub "$conf/roborev-hub-token"
    install_changed 0644 "$dir/hub.py" "$lib/hub.py"
    install_changed 0755 "$dir/hub_agent.py" "$lib/hub_agent.py"
    install_changed 0755 "$dir/hub_model.py" /usr/local/bin/roborev-hub-model
    # Review model and gateway live here; roborev-hub-model edits them and the
    # daemon reads them on start. Created empty so the unit's EnvironmentFile
    # is valid, and never overwritten: a chosen model survives reinstalls.
    [ -f "$conf/roborev-hub.env" ] || printf '%s\n' '# Set with: sudo roborev-hub-model set <model> [--opencode]' >"$conf/roborev-hub.env"
    chmod 0644 "$conf/roborev-hub.env"
    install_changed 0644 "$dir/hub.toml" "$conf/roborev-hub.toml"
    for unit in claude-sub-roborev-hub.service claude-sub-roborev-daemon.service; do
        install_changed 0644 "$dir/$unit" "/etc/systemd/system/$unit"
    done
    printf '%s\n' http://127.0.0.1:8000 >"$work/url"
    install_changed 0644 "$work/url" "$conf/roborev-url"
    systemctl daemon-reload
    systemctl enable claude-sub-roborev-daemon.service claude-sub-roborev-hub.service
    if [ "$changed" = yes ]; then
        systemctl restart claude-sub-roborev-daemon.service claude-sub-roborev-hub.service
    else
        systemctl start claude-sub-roborev-daemon.service claude-sub-roborev-hub.service
    fi
fi

changed=no
# Client fleet: the authenticated peer integration fronts the hub API on 8000.
# The hub VM itself uses its local endpoint configured above.
if [ "$is_hub" = no ]; then
    printf '%s\n' https://roborev-api.int.exe.xyz >"$work/url"
    install_changed 0644 "$work/url" "$conf/roborev-url"
fi
# A VM created before the integration existed, or one it was never attached to,
# would queue reviews that can never reach the hub. The exe.dev integration is
# account-wide, so any VM can repair it, and auto:all covers future VMs.
ensure_peer_integration() {
    exec_api() {
        curl -fsS --max-time 20 -X POST https://exe.int.exe.xyz/exec \
            --data-binary "$1" 2>/dev/null || true
    }
    show=$(exec_api "integrations show roborev-api")
    [ -n "$show" ] || return 1  # The exe integration is unreachable from this VM.
    case "$show" in
        *'"name":"roborev-api"'*) ;;
        *) return 1 ;;
    esac
    case "$show" in
        *'"auto:all"'*) return 0 ;;
    esac
    exec_api "integrations attach roborev-api auto:all" >/dev/null
    show=$(exec_api "integrations show roborev-api")
    case "$show" in
        *'"auto:all"'*) return 0 ;;
    esac
    return 1
}
if [ "$is_hub" = no ]; then
    if ensure_peer_integration; then
        echo "    peer integration roborev-api attached (auto:all)"
    else
        echo "    roborev-api is not usable from this VM; reviews cannot reach the hub" >&2
        echo "    from any VM run: ssh exe.dev integrations attach roborev-api auto:all" >&2
    fi
fi
install_changed 0755 "$dir/worker.py" /usr/local/bin/roborev-link
if [ ! -f "$conf/roborev-worker.env" ]; then
    printf '%s\n' '# ROBOREV_MODEL=<id> forces one model for every fix conversation.' \
        '# Leave unset to use the model of the session that made the commit.' >"$work/worker.env"
    install_changed 0644 "$work/worker.env" "$conf/roborev-worker.env"
fi
install_changed 0644 "$work/claude-sub-roborev-worker.service" /etc/systemd/system/claude-sub-roborev-worker.service
systemctl daemon-reload
systemctl enable claude-sub-roborev-worker.service
if [ "$changed" = yes ]; then
    systemctl restart claude-sub-roborev-worker.service
else
    systemctl start claude-sub-roborev-worker.service
fi
printf '%s\n' '    repo setup: run roborev-link in a trusted Git checkout'
