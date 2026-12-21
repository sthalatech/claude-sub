#!/bin/sh
# Make Shelley's reply format (concise, lettered headings + numbered items,
# numbering carried forward across turns) apply to every conversation on a VM.
#
# Skills load on demand - a matching description is not a guarantee. So the rules
# also go into ~/.config/shelley/AGENTS.md, which Shelley includes in every
# system prompt. The skill stays as the long form with a worked example.
#
# Idempotent: re-running replaces only its own marker-wrapped block, and verifies
# exactly one block remains. Run as root, via sudo, or from setup-infisical.sh.
#
# Env: CLAUDE_SUB_REPO / CLAUDE_SUB_TAG - where to fetch when no checkout exists.
#      TARGET_HOME - install into another user's home instead of the login user's.
set -eu

DIR=$(cd "$(dirname "$0")" && pwd)
REPO=${CLAUDE_SUB_REPO:-sthalatech/claude-sub}
TAG=${CLAUDE_SUB_TAG:-main}
BLOCK_SRC="$DIR/response-style-block.md"
SKILL_SRC="$DIR/../skills/response-style/SKILL.md"

SUDO=""
[ "$(id -u)" -eq 0 ] || SUDO="sudo"
LOGIN_USER=${SUDO_USER:-$(id -un)}
[ "$LOGIN_USER" = root ] && LOGIN_USER=$(awk -F: '$3>=1000 && $3<65534 {print $1; exit}' /etc/passwd)
LOGIN_GROUP=$(id -gn "$LOGIN_USER")
LOGIN_HOME=${TARGET_HOME:-$(getent passwd "$LOGIN_USER" | cut -d: -f6)}

WORK=""
BLOCK=""
cleanup() { [ -n "$WORK" ] && rm -rf "$WORK"; [ -n "$BLOCK" ] && rm -f "$BLOCK"; }
trap cleanup EXIT INT TERM

# Rollout path: no repo checkout, so fetch one (pinned ref is immutable, no cache
# race with raw.githubusercontent.com).
if [ ! -f "$BLOCK_SRC" ]; then
	WORK=$(mktemp -d)
	curl -fsSL "https://github.com/$REPO/archive/$TAG.tar.gz" | tar -xz -C "$WORK"
	ROOT=$(find "$WORK" -maxdepth 1 -mindepth 1 -type d | head -n1)
	BLOCK_SRC="$ROOT/shelley/response-style-block.md"
	SKILL_SRC="$ROOT/skills/response-style/SKILL.md"
fi

AGENTS="$LOGIN_HOME/.config/shelley/AGENTS.md"
MARK_BEGIN='<!-- claude-sub:response-style begin -->'
MARK_END='<!-- claude-sub:response-style end -->'

# Collapse trailing blank lines so appended content sits flush.
strip_trailing_blanks() {
	awk '{lines[NR] = $0}
	     END {while (NR > 0 && lines[NR] ~ /^[ \t]*$/) NR--;
	          for (i = 1; i <= NR; i++) print lines[i]}' "$1" > "$1.rs" && mv "$1.rs" "$1"
}

BLOCK=$(mktemp)
{
	printf '%s\n' "$MARK_BEGIN"
	cat "$BLOCK_SRC"
	printf '%s\n' "$MARK_END"
} > "$BLOCK"

TMP=$(mktemp)
if [ -f "$AGENTS" ]; then
	# Keep everything except our previous block, and drop the older hand-written
	# one-liner that this block supersedes.
	awk -v b="$MARK_BEGIN" -v e="$MARK_END" '
		index($0, b) {skip = 1; next}
		index($0, e) {skip = 0; next}
		!skip {print}
	' "$AGENTS" | grep -v 'Replies to the user: letter the headings' > "$TMP" || true
	strip_trailing_blanks "$TMP"
	# Its "## User preferences" heading is left dangling when that was the only
	# preference on the VM: remove it too.
	if [ "$(tail -n 1 "$TMP" 2>/dev/null || true)" = "## User preferences" ]; then
		sed -i '$d' "$TMP"
		strip_trailing_blanks "$TMP"
	fi
	printf '\n' >> "$TMP"
	cat "$BLOCK" >> "$TMP"
	printf '\n' >> "$TMP"
	$SUDO install -m 0644 -o "$LOGIN_USER" -g "$LOGIN_GROUP" "$TMP" "$AGENTS"
	echo "    AGENTS.md: response-style block installed"
else
	$SUDO mkdir -p "$LOGIN_HOME/.config/shelley"
	$SUDO install -m 0644 -o "$LOGIN_USER" -g "$LOGIN_GROUP" "$BLOCK" "$AGENTS"
	echo "    AGENTS.md: created with response-style block"
fi

# Long form as a skill. Shelley reads both skill roots on these VMs, so install
# to each: ~/.config/agents/skills (what setup-infisical.sh's skills loop fills)
# and ~/.config/shelley (which `shelley skill ls` also reads).
if [ -f "$SKILL_SRC" ]; then
	for skill_root in "$LOGIN_HOME/.config/agents/skills" "$LOGIN_HOME/.config/shelley"; do
		skill_dir="$skill_root/response-style"
		$SUDO mkdir -p "$skill_dir"
		$SUDO install -m 0644 -o "$LOGIN_USER" -g "$LOGIN_GROUP" "$SKILL_SRC" "$skill_dir/SKILL.md"
		echo "    skill: $skill_dir"
	done
fi

count=$($SUDO grep -c -- "$MARK_BEGIN" "$AGENTS")
[ "$count" = "1" ] || { echo "    expected 1 block, found $count" >&2; exit 1; }
echo "    verified: $AGENTS"
