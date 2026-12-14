# Central RoboRev + local Shelley

`setup-infisical.sh` installs `roborev-link` and its persistent worker on all
VMs. Only the `roborev-sthala` VM installs and runs the central RoboRev daemon
and authenticated API. The native daemon only listens on a private Unix socket.

## Fleet rollout

Create the peer integration once, from a machine with your exe.dev SSH access:

```sh
ssh exe.dev integrations add http-proxy --name roborev \
  --target https://roborev-sthala.exe.xyz/ --peer --attach auto:all
```

Do not make the VM or ports public. exe.dev authenticates the calling VM and
adds its verified `X-Exedev-Source-Vm` header. The API namespaces review IDs by
caller. The hub VM itself uses a local token generated at installation.

New VMs get the client through the existing `claude-sub/bootstrap.sh` default.
Existing VMs need a one-time retrofit. From your laptop, this applies it to
reachable VMs without reinstalling Claude or changing model credentials:

```sh
ssh exe.dev ls --json | jq -r '.vms[].ssh_dest' |
while IFS= read -r vm; do
  echo "=== $vm"
  ssh -n -o BatchMode=yes -o ConnectTimeout=15 "$vm" '
    set -eu
    work=$(mktemp -d)
    trap '\''rm -rf "$work"'\'' EXIT
    curl -fsSLo "$work/claude-sub.tgz" https://codeload.github.com/sthalatech/claude-sub/tar.gz/main
    tar -xzf "$work/claude-sub.tgz" -C "$work"
    sudo sh "$work/claude-sub-main/roborev/install.sh" "$(id -un)"
  ' || echo "Install failed on $vm" >&2
done
```

Resume any paused VM before running the retrofit, or install there later.

## Per repository

```sh
cd /path/to/repository
roborev-link          # enroll and check access to the hub
roborev-link status   # see queued reviews, findings, and fix-branch references
roborev-link unlink   # stop automatic reviews for this checkout
```

Opt in only for trusted repositories whose committed patches can be sent to
this review VM and the exe.dev model gateway. The hub receives the committed
text patch, not a Git credential or clonal access. The local model can inspect
source from an isolated checkout. Do not put credentials in commits or patches.

`git commit` spools a job locally; review happens asynchronously. The post-commit
hook also records the Shelley session that made the commit, so findings are
fixed by a **subagent of that session** rather than a detached conversation:
the fix thread stays with the work that caused the review, and a new subagent
inherits its model and provider (falling back to the worker default only when
that model is no longer offered). The fixer runs under the managed
`roborev-fix` profile, which leaves it `read_code` and nothing else; commits
made by a subagent are attributed to its top-level task. Findings are sent to
the fix workflow. It proposes a patch, and the worker validates and commits it in
isolation before asking RoboRev to review the combined changes. It stops when
RoboRev reports no findings, or on a failure, lack of progress, or the iteration
limit. Neither service pushes or updates the developer's working branch. If a
reviewed fix branch is reported and your branch is still at the reviewed commit,
bring it in with `git merge --ff-only <fix-branch>`. If your branch has advanced,
inspect the fix commits and integrate them as appropriate. A model passing a
review is not a substitute for running your tests before merging.

Text patches larger than 256 KiB and patches with binary changes are reported
as unsupported, not passed. The worker permits up to four reviews per commit,
including the initial review. It removes its disposable checkout on a pass and
retains it on other terminal outcomes for inspection.

## Operations

- [RoboRev dashboard](https://roborev-sthala.exe.xyz:7374/) (exe.dev login
  required). Keep port 7374 private; RoboRev delegates browser authentication
  to the exe.dev proxy. The fleet API remains on port 8000. New review titles
  show `VM - repository - commit subject`. Older clients omit the subject, so
  the hub uses changed paths and/or the revision instead.
- Client logs: `journalctl -u claude-sub-roborev-worker -f`
- Which session and model a fix ran on: `roborev-link status`
- Central logs: `journalctl -u claude-sub-roborev-hub -u claude-sub-roborev-daemon`
- Central native queue: `sudo -u roborev-hub env ROBOREV_DATA_DIR=/var/lib/roborev-hub/daemon /usr/local/bin/roborev --server unix:///var/lib/roborev-hub/roborev.sock status`
- The install pins and verifies the upstream release checksum. Upgrade the
  version and both architecture digests together and rerun the installer.
