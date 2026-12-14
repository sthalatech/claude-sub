---
name: vm-fleet-setup
description: Use when the user wants to add a new model (Claude or other) or model provider, tool, package, secret, or any other setup step to all their exe.dev VMs (new and existing), or asks how the VM startup/boot script works (claude-sub, Infisical, setup-infisical.sh).
---

# VM fleet setup (sthalatech/claude-sub)

Every exe.dev VM is configured by one script, so a change made there reaches
all VMs. Edit the repo; never hand-configure a single VM and call it done.

## Adding a model: pick the case first

| You want | Mechanism | Reaches existing VMs by |
| --- | --- | --- |
| Non-Claude provider (OpenRouter, Groq, DeepSeek, ...) | exe.dev LLM integration, `--attach auto:all` | itself (no rollout) |
| Newer Opus on the same subscription | nothing to change: `register` picks the newest Opus | re-running setup (rollout below) |
| Another Claude model (Sonnet, Haiku, pinned Opus) on the same subscription | extra `claude-sub register` line in `setup-infisical.sh` | push + rollout |
| Another Claude subscription (other account) | new claude-sub instance in `setup-infisical.sh` + one sign-in | push + rollout |

Pushing to `main` covers new VMs. Existing VMs need the rollout loop in
"Test, deploy, roll out" unless the change is an `auto:all` integration.

## How it works

- Account-wide setup script (registered once) = `bootstrap.sh`: a stub that
  downloads `setup-infisical.sh` from `main` of https://github.com/sthalatech/claude-sub
  and runs it. So **pushing to `main` is the whole deploy** for new VMs; nothing
  to re-register.
- `setup-infisical.sh` installs, in order: `/etc/claude-sub/infisical.env`,
  `vm-secret` + `vm-git-credential` + `yopass-share`, claude-sub org instance (port 8788,
  secret `/claude-sub/v2/state_json`), personal instance (8789,
  `state_json_personal`), cleanup of legacy per-VM Ollama models, VM-to-VM ssh
  (`exe-ssh-agent.service` exposes the `exe` integration's ssh-agent;
  `~/.ssh/config` uses it for `exe.dev` and `*.exe.xyz`), GitHub PAT, Shelley
  skills (`skills/*`), then `roborev/install.sh` (link worker; on
  roborev-sthala also the central hub).
- Non-Claude model providers are **exe.dev LLM integrations**, not script
  steps: `ollama` (Ollama Cloud, attached to `auto:all`) and
  `opencode-go-<vm>` (OpenCode Go, one per VM, attached to `vm:<vm>`, created
  or refreshed by `setup-infisical.sh`). Keys live in the integration, never on the VM.
  Shelley discovers them through reflection (`POST /api/models/refresh` on
  `127.0.0.1:9999` with `X-Exedev-Userid: claude-sub`, or "Add / Remove
  Models..." then Refresh). Only Claude subscriptions still need claude-sub:
  the LLM integration has no Claude Pro/Max source.
- Read the registered setup script: `curl -s -X POST https://exe.int.exe.xyz/exec -d 'defaults read dev.exe new.setup-script'`.
- Secrets live in self-hosted Infisical (project `27479f9b-14ec-4fe5-bbe7-98416cf4554a`,
  env `prod`), reached at `https://infisical.int.exe.xyz` through an exe.dev
  peer integration that injects auth. No credential on the VM.
  Read one: `vm-secret NAME [/path]` (default path `/vm-defaults`).
- The repo is checked out on coder-darkstore at `~/claude-sub`. Git pushes work
  on any VM via the PAT helper.

## Add a model provider (OpenRouter, Groq, DeepSeek, ...)

Use an exe.dev LLM integration, not `setup-infisical.sh`. It reaches every
VM at once, existing ones included, and the key never lands on a VM.
Docs: https://exe.dev/docs/integrations-llm.md

1. Keep the key in Infisical at `/vm-defaults/<NAME>_API_KEY` (prod) as the
   record. Never commit keys.
2. Create the integration through the exe integration (no ssh needed). The
   key is read from Infisical and never echoed:
   ```sh
   K=$(/usr/local/bin/vm-secret OPENROUTER_API_KEY)
   curl -s -X POST https://exe.int.exe.xyz/exec --data-binary \
     "integrations add llm --name openrouter --custom-provider=openrouter=https://openrouter.ai/api/v1 --custom-provider-api=openai_chat --bearer=$K --anthropic=disabled --openai=disabled --fireworks=disabled --xai=disabled --google=disabled --deepgram=disabled --attach auto:all" | sed "s/$K/***/g"
   ```
   APIs: `openai_chat`, `openai_responses`, `anthropic_messages`,
   `openai_embeddings` (repeat the flag). Use `--header=Name:value` for extra
   or non-bearer auth. **Disable every managed provider**, or the
   integration also serves exe.dev's managed models and Shelley lists them twice.
3. Check: `curl -s https://openrouter.int.exe.xyz/v1/models`, then refresh
   Shelley's models.

OpenCode Go is **one integration per VM**, `opencode-go-<vm>`, attached to
`vm:<vm>`. OpenCode requires `x-opencode-session` (without it: 400
MissingSessionID), and integration headers are static (no per-VM
placeholder), so each VM gets its own with `x-opencode-session:<vm>` plus
`User-Agent:shelley-exe-dev`. `setup-infisical.sh` creates it, or refreshes
key and headers with `integrations edit` (edit needs the full
`--custom-provider ...` spec again). Key: `/vm-defaults/OPENCODE_GO_API_KEY`.
Integrations for deleted VMs are left behind; remove them by hand.
`--custom-provider-discover-models` takes include globs only (comma list, no
`!` exclusion), so OpenCode's embedding/decision models stay listed.

## Add another Claude model on an existing subscription

One claude-sub proxy serves any model the subscription allows; Shelley just
needs one more custom-model entry pointing at the same endpoint. `register`
only replaces entries with the **same display name** or the same
endpoint+model, so a distinct `-display` keeps the Opus entry. Add this to
`setup-infisical.sh` after the instance install, before `echo "setup: done"`
(get the exact id from `https://<vm>.exe.xyz:8788/` or Anthropic's model list):
```sh
runuser -u "$LOGIN_USER" -- env CLAUDE_SUB_STATE=/var/lib/claude-sub \
  /usr/local/bin/claude-sub register -display "Claude Sonnet (subscription)" \
  -model-name <model-id> -endpoint http://127.0.0.1:8788/v1/messages \
  || echo "    Sonnet register failed (continuing)" >&2
```
For the personal instance use `/var/lib/claude-sub-personal` and port 8789.
A newer Opus needs no edit: re-running setup restarts `claude-sub-register`,
which picks the newest Opus and replaces the old entry.

## Add another Claude subscription

Another Claude subscription = another claude-sub instance:
`$SUDO env CLAUDE_SUB_INSTANCE=<x> CLAUDE_SUB_PORT=<port> CLAUDE_SUB_DISPLAY="Claude Opus (<x>)" sh "$DIR/install.sh" --infisical`,
then the user signs in once at `https://<vm>.exe.xyz:<port>/`; the login syncs to
`/claude-sub/v2/state_json_<x>` and other VMs restore it.

## Add anything else

Add a section to `setup-infisical.sh` before `echo "setup: done"`.
Add a skill: create `skills/<name>/SKILL.md` in the repo; setup copies every
`skills/*` dir to `~/.config/agents/skills/`.

## Account-wide integrations: attach once, `auto:all`

An http-proxy or LLM integration attached to `auto:all` reaches every current
and future VM, so a new VM needs no rollout for it. Per-VM attachments
(`vm:<name>`) are the trap: a VM created later silently lacks the service.
`roborev` was hit by this twice - `roborev-api` was attached to VMs one by one,
so new VMs could never reach the review hub.

- Check attachments: `curl -s -X POST https://exe.int.exe.xyz/exec --data-binary
  'integrations show NAME'` and read `attachments`.
- Repair: `... --data-binary 'integrations attach NAME auto:all'`. Any VM with
  the exe integration can run this; it is account-wide.
- Make setup self-healing: `roborev/install.sh` calls `ensure_peer_integration`,
  which shows the integration and attaches `auto:all` when missing. Do the same
  for any new service integration instead of attaching by hand.
- Two `roborev` integrations exist. Only `roborev-api` (target port **8000**) works;
  `roborev` targets 443, where nothing listens, and returns 502. The dead one
  also carries `auto:all`, so it looks healthy at a glance.

## RoboRev (commits reviewed, fixes as subagents)

`roborev/install.sh` is the whole per-VM piece: it installs
`/usr/local/bin/roborev-link` (git `post-commit` hook + systemd worker), writes
`/etc/claude-sub/roborev-url` (`http://127.0.0.1:8000` on the hub VM,
`https://roborev-api.int.exe.xyz` elsewhere), and makes sure `roborev-api`
carries `auto:all`. Only `roborev-sthala` runs the hub and daemon units.

Reviews happen centrally; the fix runs **locally, as a subagent of the Shelley
conversation that made the commit**, on that same model, under the managed
`roborev-fix` profile (read_code only). The hook records the session from
`SHELLEY_CONVERSATION_ID`/`SHELLEY_MODEL` in its own environment, so no per-repo
config is needed. The worker runs with a bare environment, so `ROBOREV_MODEL` is
a fleet-wide fallback, not the normal path.

Logs: `journalctl -u claude-sub-roborev-worker`. Which session and model a fix
used: `roborev-link status`. Full design: `roborev/README.md`.

## Rules (non-negotiable)

- **Idempotent**: existing VMs re-run the whole script. Check before
  installing; tolerate "already exists".
- **Never `set -x`** or echo secrets: output goes to `/var/log/vm-setup.log`
  and to chat. This leaked a PAT once.
- **Don't break the rest**: end optional steps with `|| echo "... failed" >&2`.
- Secrets only via Infisical + `vm-secret`; never in the repo.
- Claude logins sync by freshness (newer token expiry wins; stale VMs adopt,
  never overwrite). Pre-v2 binaries still push to `/claude-sub/*`; ignore it.

## Test, deploy, roll out

```sh
cd ~/claude-sub && sh -n setup-infisical.sh && go test ./...
git add <files> && git commit -m "..." && git push origin main
# test on this VM:
curl -fsSL https://raw.githubusercontent.com/sthalatech/claude-sub/main/bootstrap.sh | sh 2>&1 | tail -5
```
raw.githubusercontent.com caches for ~5 min; bootstrap adds a cache-buster for
setup-infisical.sh, but files fetched via the tarball can lag briefly.

Existing VMs: every VM can `ssh <vm>.exe.xyz` / `ssh exe.dev` (exe-ssh-agent).
Without that service, use the HTTPS form of the `exe` integration:
```sh
X(){ curl -s -m 600 -X POST https://exe.int.exe.xyz/exec --data-raw "$1"; }
for vm in $(X ls | grep -oE '[a-z0-9-]+\.exe\.xyz' | sed 's/\.exe\.xyz//' | sort -u); do echo "=== $vm"; X "ssh $vm 'curl -fsSL https://raw.githubusercontent.com/sthalatech/claude-sub/main/bootstrap.sh | sh 2>&1 | tail -3; sudo rm -f /var/log/vm-setup.log'"; done
```
`ls` may list deleted VMs (`vm_not_found`); ignore those. github.com archive
URLs can serve the previous commit for ~1 min after a push; re-run if a VM
shows an old error.
Success per VM: `setup: done` and `=== exit 0 ===`.

### Lighter rollout for a files-only change

A full bootstrap re-run restarts `claude-sub@*`, the register units and the
roborev worker, which can interrupt a live session on that VM. When a change only
**adds** files (a skill, a helper under `/usr/local/bin`), prefer a targeted
install over ssh: fetch from a **pinned commit SHA** (immutable, so no cache
race), `sudo install`, then verify by hash and behaviour.

```sh
BASE=https://raw.githubusercontent.com/sthalatech/claude-sub/<sha>
curl -fsSL "$BASE/skills/<name>/<file>?cb=$RANDOM" -o /tmp/f
sudo install -m 0755 /tmp/f /usr/local/bin/<name>
sha256sum /usr/local/bin/<name>        # must match on every VM
```

Gotchas found doing this for `yopass-share`:
- `~/.config/agents/skills` is root-owned, so `mkdir`/`install`/`chown` there all
  need `sudo` (as `setup-infisical.sh` does); get `$LOGIN_GROUP` from `id -gn`.
- Run VMs in parallel (`ssh ... &` + `wait`): sequential 15 VMs takes minutes,
  parallel takes seconds.
- If the probe creates a one-time secret, consume it in the same script so
  nothing live is left behind.
- `ls` listed two deleted VMs (`shelley`, `xterm`); confirm with
  `X ssh <vm> 'echo ALIVE'` before treating a failure as real.

The next full bootstrap re-installs the same files from `main`, so a targeted
install is not a fork - it only runs ahead of the routine path.
