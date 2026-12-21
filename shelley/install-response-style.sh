#!/bin/sh
# Make Shelley's reply format (concise + lettered/numbered + carried-forward
# numbering) apply to every conversation on this VM, with no skill lookup needed.
#
# Two pieces, both idempotent:
#   1. ~/.config/shelley/AGENTS.md - read into every system prompt, so the rules
#      load unconditionally (skills only load when their description matches).
#   2. ~/.config/agents/skills/response-style/ - the same rules as a skill, for
#      the long form with examples.
#
# Run as root or with sudo available: setup-infisical.sh does, and rollout uses
# `ssh <vm> 'sudo sh -c ...'`. Safe to re-run; replaces only its own block.
set -eu

DIR=$(cd "$(dirname "$0")" && pwd)
REPO=${CLAUDE_SUB_REPO:-sthalatech/claude-sub}
TAG=${CLAUDE_SUB_TAG:-main}
BLOCK_SRC="$DIR/response-style-block.md"
SKILL_SRC="$DIR/../skills/response-style/SKILL.md"

LOGIN_USER=${SUDO_USER:-$(id -un)}
[ "$LOGIN_USER" = root ] && LOGIN_USER=$(awk -F: '$3>=1000 && $3<65534 {print $1; exit}' /etc/passwd)
LOGIN_GROUP=$(id -gn "$LOGIN_USER")
LOGIN_HOME=$(getent passwd "$LOGIN_USER" | cut -d: -f6)
SUDO=""
[ "$(id -u)" -eq 0 ] || SUDO="sudo"

# Fetch from a pinned ref if the repo checkout is not present (rollout path).
if [ ! -f "$BLOCK_SRC" ]; then
	WORK=$(mktemp -d); trap 'rm -rf "$WORK"' EXIT
	curl -fsSL "https://github.com/$REPO/archive/$TAG.tar.gz" | tar -xz -C "$WORK"
	ROOT=$(find "$WORK" -maxdepth 1 -mindepth 1 -type d | head -n1)
	BLOCK_SRC="$ROOT/shelley/response-style-block.md"
	SKILL_SRC="$ROOT/skills/response-style/SKILL.md"
fi

AGENTS="$LOGIN_HOME/.config/shelley/AGENTS.md"
MARK_BEGIN='<!-- claude-sub:response-style begin -->'
MARK_END='<!-- claude-sub:response-style end -->'

$SUDO mkdir -p "$LOGIN_HOME/.config/shelley"
# Write the block once, wrapped in markers, replacing any previous version.
# Write the block once, marker-wrapped, replacing any previous version. The
# block file ships with a leading blank line, so concatenation stays readable.
{
	printf '\n%s\n' "$MARK_BEGIN"
	cat "$BLOCK_SRC"
	printf '%s\n' "$MARK_END"
} > /tmp/response-style.block

if [ -f "$AGENTS" ]; then
	tmp=$(mktemp)
	# Drop our previous block, then a legacy hand-written duplicate of rule B.
	awk -v b="$MARK_BEGIN" -v e="$MARK_END" '
		index($0,b){skip=1;next} index($0,e){skip=0;next} !skip{print}' "$AGENTS" \
	| grep -v 'Replies to the user: letter the headings' > "$tmp"
	# Drop a now-empty legacy '## User preferences' heading at the end.
	[ "$(grep -v '^[[:space:]]*$' "$tmp" | tail -n1)" = "## User preferences" ] \
		&& sed -i '/^## User preferences$/d' "$tmp"
	# Trim trailing blank lines before appending.
	while [ -s "$tmp" ] && [ -z "$(tail -c 200 "$tmp" | tr -d '[:space:]')" ]; do
		sed -i '$ { /^\s*$/d }' "$tmp"
	done
	cat /tmp/response-style.block >> "$tmp"
	$SUDO install -m 0644 -o "$LOGIN_USER" -g "$LOGIN_GROUP" "$tmp" "$AGENTS"
	rm -f "$tmp"
	echo "    AGENTS.md: response-style block installed"
else
	# Strip the leading newline for a fresh file.
	tail -n +2 /tmp/response-style.block | $SUDO tee "$AGENTS" >/dev/null
	$SUDO chown "$LOGIN_USER:$LOGIN_GROUP" "$AGENTS"
	echo "    AGENTS.md: created with response-style block"
fi

# Skill copy (long form), same destination the skills loop uses.
if [ -f "$SKILL_SRC" ]; then
	$SUDO mkdir -p "$LOGIN_HOME/.config/agents/skills/response-style"
	$SUDO install -m 0644 -o "$LOGIN_USER" -g "$LOGIN_GROUP" "$SKILL_SRC" \
		"$LOGIN_HOME/.config/agents/skills/response-style/SKILL.md"
	echo "    skill: response-style"
fi
