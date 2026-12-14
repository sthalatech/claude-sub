---
name: roborev-model
description: Use when asked which model reviews or fixes RoboRev findings, to change that model, when RoboRev reviews fail or stall (hub review error, credits exhausted, 402), or when asked which VM runs the central RoboRev hub.
---

# RoboRev models and the hub VM

**The hub VM is `roborev-sthala`.** It alone runs `claude-sub-roborev-daemon.service`
(the reviewer) and `claude-sub-roborev-hub.service` (fleet API on 8000, dashboard on
7374). Every other VM is a client: it only runs `claude-sub-roborev-worker.service`,
which spools commits, receives findings, and fixes them locally. `roborev-hub-model`
exists only on the hub VM; from another VM use
`ssh roborev-sthala.exe.xyz '<command>'` (VM-to-VM ssh works fleet-wide).

Two separate model choices, often confused:

| What | Which model | Where set |
| --- | --- | --- |
| Reviewing patches (central) | hub default `gpt-4.1-mini` | `/etc/claude-sub/roborev-hub.env`, roborev-sthala only |
| Fixing findings (local) | the committing session's model | inherited automatically; override in `/etc/claude-sub/roborev-worker.env` |

## Change the review model (on roborev-sthala)

```sh
sudo roborev-hub-model show                    # current gateway and model
sudo roborev-hub-model list --opencode         # 37 models this VM's opencode-go integration offers
sudo roborev-hub-model set qwen3.8-flash --opencode
sudo roborev-hub-model set <name> --gateway https://<integration>.int.exe.xyz/v1/chat/completions
```

`set` refuses unless the name appears in that gateway's model list **and** the model
answers a small JSON review probe; only then does it write the env file and restart
the daemon. So a bad choice fails at the command instead of stalling every queued
review. `--use-listed-id` stores the gateway's own (provider-prefixed) id. The installer
never overwrites `roborev-hub.env`, so a chosen model survives reinstalls.

Prefer `--opencode`: it points at the VM's own `opencode-go-roborev-sthala` integration,
so no key lands on disk and it does not consume exe.dev managed LLM credits.

## Change the fix model (any client VM)

By design a fix runs as a subagent of the conversation that made the commit, on that
same model. To force one model fleet-wide on a VM:

```sh
echo 'ROBOREV_MODEL=<model id>' | sudo tee /etc/claude-sub/roborev-worker.env
sudo systemctl restart claude-sub-roborev-worker.service
```

Only set this deliberately: it overrides per-session inheritance on every repo.

## When reviews fail

```sh
sudo journalctl -u claude-sub-roborev-daemon -n 40 -o cat    # hub side
journalctl -u claude-sub-roborev-worker -n 40 -o cat         # client side
roborev-link status                                          # per-repo jobs
```

- Client detail `hub review error: RoboRev did not complete this review` → the hub's
  model call failed. Check the daemon log for `hub model request failed`, then test the
  gateway directly. `status 402 ... LLM credits exhausted` means the managed gateway
  (`llm.int.exe.xyz`) has no credits: `curl -s -X POST https://llm.int.exe.xyz/v1/chat/completions`
  with a tiny body confirms it. Fix by switching to `--opencode`.
- Client detail `Shelley fix turn ended with an error and no report` → the fix session's
  model failed, usually 402 on a managed model. The committing session's provider is out
  of credits; that is an account/top-up matter (`https://exe.dev/credits/buy`) or needs a
  commit made from a BYOK session.
- Reviews never arriving at all: check `cat /etc/claude-sub/roborev-url` (must be
  `https://roborev-api.int.exe.xyz` on clients) and that the `roborev-api` peer integration
  carries `auto:all`. `https://roborev.int.exe.xyz` is a **different, dead** integration
  (port 443) that returns 502 - do not use it.

## Verifying a switch end to end

On the hub VM, submit a throwaway review with its local token:

```sh
t=$(sudo cat /etc/claude-sub/roborev-local-token)
k=$(python3 -c "import hashlib,time;print(hashlib.sha256(str(time.time()).encode()).hexdigest())")
p='diff --git a/a.py b/a.py
--- a/a.py
+++ b/a.py
@@ -1,2 +1,2 @@
 def divide(a, b):
-    return a / b
+    return a // b'
body=$(python3 -c 'import json,sys;print(json.dumps({"key":sys.argv[1],"repo":"smoke","revision":"0"*40,"patch":sys.stdin.read(),"description":"smoke"}))' "$k" <<<"$p")
curl -s -X POST -H "X-Roborev-Local-Token: $t" -H "Content-Type: application/json" \
  -d "$body" http://127.0.0.1:8000/v1/reviews
curl -s -H "X-Roborev-Local-Token: $t" "http://127.0.0.1:8000/v1/reviews/$k"
```

Expect `queued`, then `fail` with a real finding about floor division. Never paste the
token's value into chat, logs, or commits.
