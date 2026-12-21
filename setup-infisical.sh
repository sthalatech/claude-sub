#!/bin/sh
# exe.dev first-boot entry point: install claude-sub backed by Infisical, and
# give the VM git access through the GitHub PAT stored in Infisical.
#
#   curl -fsSL https://raw.githubusercontent.com/sthalatech/claude-sub/main/bootstrap.sh \
#     | ssh exe.dev defaults write dev.exe new.setup-script
# (bootstrap.sh just fetches this script, so later fixes apply without re-registering.
#  Output is logged to /var/log/vm-setup.log. Note: a VAR=x prefix on the ssh command
#  does not reach the script; the project id default below is baked in.)
#
# Prerequisite (once): an exe.dev integration that fronts Infisical privately,
# attached to your VMs (auto:all or a tag), e.g.
#   printf '%s' "$INFISICAL_TOKEN" | ssh exe.dev integrations add http-proxy \
#     --name infisical --target https://<infisical-vm>.exe.xyz:8090/ \
#     --peer --bearer=- --attach auto:all
# Secrets (Infisical, env $INFISICAL_ENVIRONMENT):
#   /claude-sub/v2/state_json   Claude login (written/refreshed by claude-sub)
#   /claude-sub/v2/state_json_personal  personal Claude login (sign in once on any VM at :8789)
#   /vm-defaults/GH_TOKEN    GitHub PAT
#   /vm-defaults/OLLAMA_API_KEY  Ollama Cloud key, used once to create the exe.dev 'ollama'
#                                LLM integration (not read by this script)
set -eu

INFISICAL_URL=${INFISICAL_URL:-https://infisical.int.exe.xyz}
INFISICAL_PROJECT_ID=${INFISICAL_PROJECT_ID:-27479f9b-14ec-4fe5-bbe7-98416cf4554a}
INFISICAL_ENVIRONMENT=${INFISICAL_ENVIRONMENT:-prod}
REPO=${CLAUDE_SUB_REPO:-sthalatech/claude-sub}
TAG=${CLAUDE_SUB_TAG:-main}
SRC=${CLAUDE_SUB_SRC:-https://github.com/$REPO/archive/$TAG.tar.gz}

SUDO=""
[ "$(id -u)" -eq 0 ] || SUDO="sudo"
LOGIN_USER=${SUDO_USER:-$(id -un)}
[ "$LOGIN_USER" = root ] && LOGIN_USER=$(awk -F: '$3>=1000 && $3<65534 {print $1; exit}' /etc/passwd)
LOGIN_GROUP=$(id -gn "$LOGIN_USER")

WORK=$(mktemp -d); trap 'rm -rf "$WORK"' EXIT
echo "setup: fetching $REPO@$TAG"
curl -fsSL "$SRC" | tar -xz -C "$WORK"
DIR=$(find "$WORK" -maxdepth 1 -mindepth 1 -type d | head -n1)

echo "setup: writing /etc/claude-sub/infisical.env"
$SUDO install -d -m 0755 /etc/claude-sub
{
	echo "INFISICAL_URL=$INFISICAL_URL"
	echo "INFISICAL_PROJECT_ID=$INFISICAL_PROJECT_ID"
	echo "INFISICAL_ENVIRONMENT=$INFISICAL_ENVIRONMENT"
	# Optional credentials; omit when an integration injects auth at the edge.
	[ -n "${INFISICAL_TOKEN:-}" ] && echo "INFISICAL_TOKEN=$INFISICAL_TOKEN"
	[ -n "${INFISICAL_CLIENT_ID:-}" ] && echo "INFISICAL_CLIENT_ID=$INFISICAL_CLIENT_ID"
	[ -n "${INFISICAL_CLIENT_SECRET:-}" ] && echo "INFISICAL_CLIENT_SECRET=$INFISICAL_CLIENT_SECRET"
	true
} | $SUDO tee /etc/claude-sub/infisical.env >/dev/null
$SUDO chown root:"$LOGIN_GROUP" /etc/claude-sub/infisical.env
$SUDO chmod 0640 /etc/claude-sub/infisical.env

$SUDO install -m 0755 "$DIR/vm-secret" /usr/local/bin/vm-secret
$SUDO install -m 0755 "$DIR/vm-git-credential" /usr/local/bin/vm-git-credential
# Secret sharing (see skills/yopass-share): encrypts locally, uploads a one-time
# secret to share.yopass.se, prints the URL and the decryption key.
$SUDO install -m 0755 "$DIR/skills/yopass-share/yopass-share" /usr/local/bin/yopass-share

echo "setup: claude-sub"
$SUDO sh "$DIR/install.sh" --infisical

echo "setup: personal Claude account (second instance, port 8789)"
# Separate login, port, state and Infisical secret (state_json_personal). Sign in
# once at the printed URL; every other VM then restores it automatically.
$SUDO env CLAUDE_SUB_INSTANCE=personal CLAUDE_SUB_PORT=8789 CLAUDE_SUB_DISPLAY="Claude Opus (personal)" \
	sh "$DIR/install.sh" --infisical || echo "    personal instance failed (continuing)" >&2

echo "setup: Ollama models (now via the exe.dev 'ollama' LLM integration)"
# Ollama Cloud is the exe.dev LLM integration 'ollama' attached to auto:all
# (OpenCode Go is per VM, below); Shelley discovers them through
# reflection, and no key reaches the VM. Remove the per-VM custom models older
# versions of this script registered, so they don't show up twice.
SHELLEY_API=${CLAUDE_SUB_SHELLEY:-http://127.0.0.1:9999}
if curl -fsS -o "$WORK/custom-models.json" -H "X-Exedev-Userid: claude-sub" "$SHELLEY_API/api/custom-models" 2>/dev/null; then
	for id in $(python3 -c 'import json,sys
for m in json.load(open(sys.argv[1])):
    if m.get("endpoint") == "https://ollama.com/v1": print(m["model_id"])' "$WORK/custom-models.json" 2>/dev/null); do
		curl -fsS -o /dev/null -X DELETE -H "X-Exedev-Userid: claude-sub" "$SHELLEY_API/api/custom-models/$id" \
			&& echo "    removed legacy model $id" || echo "    could not remove $id (continuing)" >&2
	done
	curl -fsS -o /dev/null -X POST -H "X-Exedev-Userid: claude-sub" "$SHELLEY_API/api/models/refresh" 2>/dev/null || true
else
	echo "    Shelley not reachable; skipped legacy Ollama cleanup" >&2
fi

echo "setup: OpenCode Go (per-VM exe.dev LLM integration)"
# One integration per VM, attached only to it, so each VM sends its own
# x-opencode-session (OpenCode routes and caches by session; it 400s without
# one). Integration headers are static, hence one integration per VM. Created
# or refreshed through the exe integration; the key never lands on disk.
if OC_KEY=$(/usr/local/bin/vm-secret OPENCODE_GO_API_KEY) && [ -n "$OC_KEY" ]; then
	VM_NAME=$(curl -fsS https://reflection.int.exe.xyz/ | python3 -c 'import json,sys; print(json.load(sys.stdin)["name"])' 2>/dev/null || true)
	if [ -n "$VM_NAME" ]; then
		OC_NAME="opencode-go-$VM_NAME"
		OC_SPEC="--custom-provider=opencode-go=https://opencode.ai/inference/go/openai/v1 --custom-provider-api=openai_chat --custom-provider-discover-models=* --bearer=$OC_KEY --header=x-opencode-session:$VM_NAME --header=User-Agent:shelley-exe-dev"
		if curl -fsS -X POST https://exe.int.exe.xyz/exec --data-binary "integrations show $OC_NAME" 2>/dev/null | grep -q '"type":"llm"'; then
			OC_CMD="integrations edit $OC_NAME $OC_SPEC"
		else
			OC_CMD="integrations add llm --name $OC_NAME $OC_SPEC --anthropic=disabled --openai=disabled --fireworks=disabled --xai=disabled --google=disabled --deepgram=disabled --attach vm:$VM_NAME --comment=OpenCode-Go-session-$VM_NAME"
		fi
		OC_OUT=$(curl -fsS -X POST https://exe.int.exe.xyz/exec --data-binary "$OC_CMD" 2>&1 || echo '{"error":"exe integration unreachable"}')
		case "$OC_OUT" in
			*'"error"'*) echo "    $OC_NAME failed: $(printf '%s' "$OC_OUT" | sed "s|$OC_KEY|***|g" | head -c 200)" >&2 ;;
			*) echo "    $OC_NAME ready (session: $VM_NAME)" ;;
		esac
		curl -fsS -o /dev/null -X POST -H "X-Exedev-Userid: claude-sub" "$SHELLEY_API/api/models/refresh" 2>/dev/null || true
	else
		echo "    could not read the VM name from reflection; skipped OpenCode Go" >&2
	fi
	unset OC_KEY OC_SPEC OC_CMD OC_OUT
else
	echo "    could not read /vm-defaults/OPENCODE_GO_API_KEY; skipped OpenCode Go" >&2
fi

echo "setup: GitHub PAT"
if GH_TOKEN_VALUE=$(/usr/local/bin/vm-secret GH_TOKEN) && [ -n "$GH_TOKEN_VALUE" ]; then
	# Fetched on demand by git; never stored on disk.
	$SUDO git config --system credential.https://github.com.helper '!/usr/local/bin/vm-git-credential'
	if command -v gh >/dev/null 2>&1; then
		printf '%s' "$GH_TOKEN_VALUE" | $SUDO runuser -u "$LOGIN_USER" -- gh auth login --with-token >/dev/null 2>&1 || true
	fi
	echo "    git (and gh) now use the PAT from Infisical"
else
	echo "    could not read /vm-defaults/GH_TOKEN (is the Infisical integration attached?)" >&2
fi
echo "setup: Shelley skills"
LOGIN_HOME=$(getent passwd "$LOGIN_USER" | cut -d: -f6)
for d in "$DIR"/skills/*/; do
	[ -f "$d/SKILL.md" ] || continue
	n=$(basename "$d")
	$SUDO mkdir -p "$LOGIN_HOME/.config/agents/skills/$n"
	$SUDO cp -r "$d". "$LOGIN_HOME/.config/agents/skills/$n/"
	$SUDO chown -R "$LOGIN_USER:$LOGIN_GROUP" "$LOGIN_HOME/.config/agents/skills/$n"
	echo "    skill: $n"
done
echo "setup: response style in AGENTS.md (loads every conversation)"
$SUDO sh "$DIR/shelley/install-response-style.sh" || echo "    response-style install failed (continuing)" >&2
echo "setup: VM-to-VM ssh (exe integration agent)"
# The account's "exe" integration (auto:all) serves an ssh-agent whose key is
# registered to the account; expose it as a socket so plain
# `ssh <vm>.exe.xyz` and `ssh exe.dev` work from every VM.
{
	command -v socat >/dev/null 2>&1 || { $SUDO apt-get install -y -qq socat >/dev/null 2>&1 || true; }
	$SUDO tee /etc/systemd/system/exe-ssh-agent.service >/dev/null <<UNIT
[Unit]
Description=ssh-agent socket backed by the exe.dev integration
After=network-online.target

[Service]
User=$LOGIN_USER
RuntimeDirectory=exe-ssh-agent
RuntimeDirectoryMode=0700
ExecStartPre=/bin/rm -f /run/exe-ssh-agent/agent.sock
ExecStart=/usr/bin/socat UNIX-LISTEN:/run/exe-ssh-agent/agent.sock,fork,mode=600 "EXEC:'openssl s_client -quiet -verify_quiet -verify_return_error -verify_hostname exe.int.exe.xyz -alpn ssh-agent -connect exe.int.exe.xyz:443'"
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
UNIT
	$SUDO systemctl daemon-reload
	$SUDO systemctl enable exe-ssh-agent.service >/dev/null 2>&1
	$SUDO systemctl restart exe-ssh-agent.service
	SSHDIR="$LOGIN_HOME/.ssh"
	$SUDO install -d -m 0700 -o "$LOGIN_USER" -g "$LOGIN_GROUP" "$SSHDIR"
	if ! $SUDO grep -q 'exe-ssh-agent' "$SSHDIR/config" 2>/dev/null; then
		printf '\n# exe-ssh-agent (claude-sub setup): VM-to-VM ssh via the exe integration\nHost exe.dev *.exe.xyz\n\tIdentityAgent /run/exe-ssh-agent/agent.sock\n\tStrictHostKeyChecking accept-new\n' | $SUDO tee -a "$SSHDIR/config" >/dev/null
		$SUDO chown "$LOGIN_USER:$LOGIN_GROUP" "$SSHDIR/config"
		$SUDO chmod 0600 "$SSHDIR/config"
	fi
	echo "    ssh <vm>.exe.xyz now works from this VM"
} || echo "    VM-to-VM ssh setup failed (continuing)" >&2
echo "setup: RoboRev + Shelley"
$SUDO sh "$DIR/roborev/install.sh" "$LOGIN_USER" || echo "    RoboRev setup failed (continuing)" >&2
echo "setup: done"
