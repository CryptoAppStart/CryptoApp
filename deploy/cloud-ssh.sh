#!/usr/bin/env bash
# Run from the Codex Cloud outer executor with LIGHTSAIL_KEY configured.
set -euo pipefail
: "${LIGHTSAIL_KEY:?Configure LIGHTSAIL_KEY in the Cloud environment}"
umask 077
ssh_dir=$(mktemp -d /tmp/cryptoapp-ssh.XXXXXXXX)
trap 'rm -rf -- "$ssh_dir"' EXIT

python3 - "$ssh_dir/key" <<'PY'
import os
import sys
from pathlib import Path

key = os.environ["LIGHTSAIL_KEY"].strip().replace("\\n", "\n").replace("\r", "")
Path(sys.argv[1]).write_text(key + "\n")
PY
unset LIGHTSAIL_KEY LIGHTSAIL_SSH_KEY

cat > "$ssh_dir/connect" <<'PROXY'
#!/usr/bin/env bash
set -eu
exec 3<>/dev/tcp/proxy/8088
printf 'CONNECT %s:%s HTTP/1.1\r\nHost: %s:%s\r\n\r\n' "$1" "$2" "$1" "$2" >&3
IFS= read -r status <&3
if [[ "$status" != HTTP/*" 200 "* ]]; then
  printf 'Cloud TCP proxy: %s\n' "${status%$'\r'}" >&2
  exit 1
fi
while IFS= read -r header <&3; do
  if [[ "$header" == $'\r' ]]; then
    break
  fi
done
cat <&0 >&3 &
exec cat <&3
PROXY
chmod 700 "$ssh_dir/connect"

known_hosts=${CRYPTOAPP_KNOWN_HOSTS:-"$ssh_dir/known_hosts"}
host_key_check=accept-new
if [[ -n ${CRYPTOAPP_KNOWN_HOSTS:-} ]]; then
  host_key_check=yes
fi
ssh -F /dev/null -o BatchMode=yes -o ConnectTimeout=15 \
  -o IdentitiesOnly=yes -o IdentityAgent=none \
  -o "StrictHostKeyChecking=$host_key_check" -o "UserKnownHostsFile=$known_hosts" \
  -o "ProxyCommand=$ssh_dir/connect %h %p" -i "$ssh_dir/key" \
  -p 22 ec2-user@100.94.140.2 "$@"
