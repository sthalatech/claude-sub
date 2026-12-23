---
name: yopass-share
description: Use whenever a secret (API key, token, password, private key, connection string, env file, credential) needs to be shared, sent, or handed to someone via a link, or the user says "paste this somewhere safe", "one-time link", "share this securely", or asks how to move a secret between VMs or people safely. Also use to open a share.yopass.se link. Prints the link and the decryption key separately, for two-channel delivery.
---

# Sharing secrets with Yopass

Never paste a secret into chat, a gist, a paste site, an issue, or an email body.
Use the instance the owner specified: **https://share.yopass.se**. The secret is
encrypted in your shell with OpenPGP before upload; the server stores only
ciphertext and cannot read it.

## Finding the secret: never let it hit tool output

Every command you run and its output are shown in the chat and stored in
Shelley's database, so a secret that appears in tool output has already leaked,
even if your reply only contains the Yopass link. This happened: `cat README |
grep -i pass` printed an admin password into chat right before the secret was
shared correctly through Yopass.

- **Locate without content.** Use `grep -l` (file names), `grep -n ... | cut -d: -f1`
  (line numbers only), or `grep -c`. Never `cat`, `less`, `head`, `sed -n Np`,
  `grep` (without `-l`/`-c`), `env`, `printenv`, or `jq .` on anything that
  may hold credentials: READMEs, handoff notes, `.env`, `*.conf` (`db_password`,
  `admin_passwd`), `~/.pgpass`, `~/.netrc`, kube/cloud configs, shell history.
- **Inspect structure with the value masked**, e.g.
  `sed -E 's/((pass|pwd|secret|token|key)[^=:]*[=:][[:space:]]*).*/\1<redacted>/I' file`,
  or `awk -F= '{print $1}' file` for keys only.
- **Extract straight into the pipe or a variable**, never to stdout:
  ```sh
  grep -oP '^admin_passwd\s*=\s*\K.*' ~/etc/odoo.conf | yopass-share
  P=$(awk -F: '$4=="odoo"{print $5}' ~/.pgpass); printf '%s' "$P" | yopass-share
  ```
  To test a credential, pass the variable to the client (`PGPASSWORD="$P" psql ...`)
  and print only success/failure.
- **Prefer files and secret stores.** If the secret lives in a 0600 file, use
  `yopass-share -f <file>`. For Infisical: `vm-secret NAME | yopass-share`.
- **If you see a secret in plaintext docs**, don't repeat it; tell the user it is
  stored in the clear and offer to move it to a 0600 file or Infisical.
- **If a secret did reach tool output**, say so plainly in your reply (which
  secret, which message) and recommend rotating it. Do not hide it.

## Do it in one command

`yopass-share` (installed to `/usr/local/bin` by `setup-infisical.sh`) encrypts,
uploads as **one-time with a 1-day expiry** - the owner's standing defaults - and
prints the link and the decryption key as two separate pieces:

```sh
printf '%s' "$TOKEN" | yopass-share          # secret on stdin (preferred)
yopass-share -f ~/.ssh/id_ed25519            # secret from a file
yopass-share -f env.prod --label "staging"   # label enables a read receipt
yopass-share --expire 3600                   # 1 hour instead of 1 day
yopass-share --no-onetime                    # survive a mistyped key
yopass-share --combined                      # also emit one click-through URL
yopass-share --revoke <uuid>                 # kill an unspent link
yopass-share --check                         # probe the backend
```

Output is `key=value` lines. **The link and the key are printed as two separate
pieces, on purpose** - the script does not emit a combined URL unless you pass
`--combined`:

```
link=https://share.yopass.se/#/s/<uuid>    <- open this
key=<24-hex-decryption-key>                <- paste it when asked
uuid=<id>
expires=<unix time>
one_time=true
```

## Report both parts back, separately

Always give the user the **link** and the **decryption key** as two distinct,
copy-pasteable items, never merged into one URL, and tell them to send the two
over **different channels** (link by chat, key by email or a separate DM). Say
the link self-destructs on first view and expires in 1 day:

> Link: `https://share.yopass.se/#/s/3SEEEGltBIpEDsi6xTXPfS`
> Key: `e2fe866ba262e13b9e030c91`
> Send these separately - neither works without the other. One-time: the first
> successful view consumes it. Expires in 1 day.

Put the key in a code span or block so it can be copied rather than retyped;
dictating a 24-hex string is how a one-time secret gets burned on a typo.

The recipient opens the bare link, clicks **Reveal Secure Message**, gets an
*"Enter decryption key"* field, pastes the key, clicks **DECRYPT SECRET**.
Verified in the UI.

Use `--combined` only when the user explicitly wants a single click-through URL
(such as sharing with themselves), and say so in your reply.

## Rules that matter

- **One-time means one view.** The link is dead after the first successful read
  (`GET /secret/<uuid>` then returns 404), and there is no way to un-spend it.
  If the recipient might not be ready, say so before sharing, or use
  `--no-onetime` (still capped at the expiry) - and be explicit that you did.
- **A mistyped key destroys the secret.** The server deletes it as soon as it
  hands over the ciphertext, which happens *before* the browser tries the key, so
  the UI's "Invalid Password. Please try again" is misleading: retrying cannot
  work (`/secret/<uuid>/status` already says `Secret not found`). Because separate
  delivery means pasting by hand, always send the key in a copyable code block,
  never as prose the recipient retypes. If a typo is plausible (phone, dictation),
  prefer `--no-onetime` so a failed attempt leaves the link usable until expiry,
  and say why you chose it.
- **You can revoke an unspent link.** `yopass-share --revoke <uuid>` issues
  `DELETE /secret/<uuid>`, which works with no auth on this instance: HTTP 204
  means it was live and is now gone, 404 means already read, expired, or wrong
  uuid. So "the link is out there and unopened" is recoverable - burn it instead
  of leaving it to expire. Use it for your own test shares, and offer it if the
  user changes their mind after you hand over a link.
- **Do not merge the two pieces back together.** The key lives in the URL
  fragment, which is never sent to the server - that is what makes it safe. But a
  combined URL is one artifact holding both, so pasting it into chat, a ticket, a
  screenshot, or a clipboard-sync log defeats the split. Deliver the key over a
  channel the link did not travel on.
- **Do not re-open the link yourself to verify it.** That consumes it. The script
  already proves decryptability locally before uploading, and `--check` verifies
  the backend. Use the browser only when the user asks you to confirm a link they
  received (and warn them it will burn it).
- **Expiry is a preset, not arbitrary.** `share.yopass.se` runs with
  `ALLOW_CUSTOM_EXPIRATION=false`, so only `3600`, `86400`, `604800` are accepted.
  The script asks `/config` and rejects anything else locally, before any upload.
  If you need a different lifetime, self-host Yopass instead of guessing values.
- **The key is secret material either way.** In a combined URL it rides in the
  fragment (after `#`), which browsers never send to the server - that is why
  Yopass can put it there at all. Split across two channels it is still a secret:
  it ends up in the user's clipboard, shell history, and this session's logs.
  Never put it in a commit, an issue, or a hub message.
- **Never echo the plaintext secret** to stdout (including while searching for
  it; see "Finding the secret"), into a commit, or into the hub
  chat. Pipe it straight into `yopass-share`. If you must stage it in a variable,
  avoid `set -x` and never write it to a persistent file; the script shreds its
  own temp dir on exit.
- Long or multiline secrets, binary files, quotes, backslashes, tabs and non-ASCII
  all roundtrip correctly - the script JSON-encodes the armored block and
  byte-compares the local decrypt against the input file.

## Reading a link someone sent you

The key is in the URL fragment, so it never reaches the server; `curl` gets
ciphertext only. Either path consumes the one-time secret, so warn the user first.

```sh
# decrypt locally from the bare link + key
printf '%s' "$CIPHERTEXT" > m.asc   # from: curl -s $BACKEND/secret/<uuid> | jq -r .message
gpg --batch --quiet --pinentry-mode loopback --passphrase '<key>' --decrypt m.asc
shred -u m.asc
```

Or navigate the browser tool to the full `#/s/<uuid>/<key>` URL and click *Reveal*
- the key is auto-filled, which avoids the paste-a-mistake risk entirely.

## Backend facts (verified against share.yopass.se)

| Item | Value |
| --- | --- |
| API base | `https://api2.yopass.se` (the `api.yopass.se` host returns 403) |
| Create | `POST /create/secret`, JSON `{message, expiration, one_time}` |
| Read | `GET /secret/<uuid>` (one-shot), `GET /secret/<uuid>/status` |
| Config | `GET /config`: `MIN_EXPIRATION` 60, `MAX_EXPIRATION` 7776000, presets 1h/1d/7d |
| Link | `https://share.yopass.se/#/s/<uuid>` + separate key; appending `/<key>` embeds it |
| Crypto | OpenPGP symmetric, AES-256, SHA-512 S2K, count 65011712 |
| Deletion | on ciphertext handover, **not** on successful decrypt (wrong key burns it) |
| Revoke | `DELETE /secret/<uuid>` - 204 if live, 404 if already spent; no auth needed |

The frontend is OpenPGP.js 6.3.3; GnuPG 2.4 output decrypts in it cleanly, which
is why no Node/openpgp dependency is needed. Ciphertext limit is 512 KB
(`MAX_FILE_SIZE`) for files; keep secrets well under it.

## If it fails

- `missing dependency: gpg|curl|openssl` - `sudo apt-get install -y gnupg`
  (deps installed by `setup-infisical.sh`; older VMs may predate that).
- `backend returned HTTP 403` from `api.yopass.se` - you used the wrong host; the
  default here is correct, do not switch it.
- `not a preset on this backend` - pick 3600/86400/604800.
- `local decrypt check failed` / `roundtrip mismatch` - do not upload; the secret
  never left the machine. Re-run, and check for a FIPS/pinentry restriction.
- Network/Cloudflare error - retry once; the one-time upload has no partial state
  to clean up, but a retried call creates a *separate* secret, so report only the
  link and key from the successful attempt and discard the others.
