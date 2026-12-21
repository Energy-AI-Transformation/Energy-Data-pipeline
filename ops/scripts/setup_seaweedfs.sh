#!/bin/bash
# Run as the deployment user. Never replace existing credentials.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../systemd"
root=/mnt/iscsi/pv-images
test "$(realpath "$root")" = "$root"
test "$(lsblk -ndro TRAN "$(findmnt -nrt ext4 -M /mnt/iscsi -o SOURCE)")" = iscsi
test "$(stat -c %d "$root")" = "$(stat -c %d /mnt/iscsi)"
test "$(realpath -m "$root/.seaweedfs/tmp")" = "$root/.seaweedfs/tmp"
mkdir -p "$root/.seaweedfs/tmp" "$HOME/.local/bin" "$HOME/.config/systemd/user" "$HOME/.config/energy-seaweedfs"
# Mini already runs the plugin maintenance jobs.
if ! test -e "$root/.seaweedfs/admin.toml"; then
    printf '[maintenance]\nenabled = false\n' > "$root/.seaweedfs/admin.toml"
fi
bin="$HOME/.local/bin/weed-4.58"
if ! test -e "$bin"; then
    work=$(mktemp -d)
    trap 'rm -rf "$work"' EXIT
    curl -fsSL https://github.com/seaweedfs/seaweedfs/releases/download/4.58/linux_amd64.tar.gz -o "$work/weed.tar.gz"
    echo "3cb3b788cd8fee3405599af32ac06a47f19d9087b4beed57239befe765f2b7d7  $work/weed.tar.gz" | sha256sum -c -
    tar -xzf "$work/weed.tar.gz" -C "$work" weed
    install -m 700 "$work/weed" "$bin"
fi
echo "86dbbb843c4eeed7238a3112aa5bc9c2b36f29d717b282b79c2a78db4c440767  $bin" | sha256sum -c -
python3 - <<'PY'
import json, secrets
from pathlib import Path
path = Path.home() / ".config/energy-seaweedfs/s3.json"
roles = {"ingest": ["Read", "List", "Write"], "reader": ["Read", "List"]}
if not path.exists():
    with path.open("x") as out:
        json.dump({"identities": [
            {"name": name, "credentials": [{"accessKey": secrets.token_hex(10), "secretKey": secrets.token_hex(20)}],
             "actions": [action + ":pv-images" for action in actions]}
            for name, actions in roles.items()]}, out)
data = json.loads(path.read_text())
expected = {name: [a + ":pv-images" for a in actions] for name, actions in roles.items()}
if (path.stat().st_mode & 0o077 or len(data["identities"]) != len(roles)
        or {i["name"]: i["actions"] for i in data["identities"]} != expected):
    raise SystemExit("Check permissions and identities in s3.json")
PY
install -m 600 energy-seaweedfs.service energy-images.{socket,service} "$HOME/.config/systemd/user/"
systemctl --user daemon-reload
systemctl --user enable --now energy-seaweedfs.service energy-images.socket
# The filer can take longer than mini's bucket creation timeout on busy iSCSI.
runtime="$XDG_RUNTIME_DIR/energy-seaweedfs"
for i in {1..180}; do
    if test -S "$runtime/s3.sock" && test -S "$runtime/filer.sock"; then
        break
    fi
    sleep 1
done
export NO_PROXY=localhost,127.0.0.1 no_proxy=localhost,127.0.0.1
url=http://localhost/buckets/pv-images/
status=$(curl -sS --unix-socket "$runtime/filer.sock" -I -o /dev/null -w '%{http_code}' "$url")
case "$status" in
    404) curl -fsS --unix-socket "$runtime/filer.sock" -X POST "$url" ;;
    200) ;;
    *) echo "Unexpected filer response $status" >&2; exit 1 ;;
esac
test "$(curl -sS -o /dev/null -w '%{http_code}' http://127.0.0.1:9000/pv-images/)" = 403
