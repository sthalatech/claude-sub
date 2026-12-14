---
name: yopass-share
description: Use whenever the user asks to share, send, hand over, or get a link for a secret (API key, token, password, private key, connection string, env file, OTP, credential) - to them or anyone - or says "paste this somewhere safe", "one-time link", "share this securely", or asks how to move a secret between VMs/people safely. Also use to retrieve a secret from a share.yopass.se link.
---

# Sharing secrets with Yopass

Never paste a secret into chat, a gist, a paste site, an issue, or an email body.
Use the instance the owner specified: **https://share.yopass.se**. The secret is
encrypted in your shell with OpenPGP before upload; the server stores only
ciphertext and cannot read it.

## Do it in one command

`yopass-share` (installed to `/usr/local/bin` by `setup-infisical.sh`) encrypts,
uploads as **one-time with a 1-day expiry** - the owner's standing defaults - and
prints the URL and the decryption key:

```sh
printf '%s' "$TOKEN" | yopass-share          # secret on stdin (preferred)
yopass-share -f ~/.ssh/id_ed25519            # secret from a file
yopass-share -f env.prod --label "staging"   # label enables a read receipt
yopass-share --expire 3600                    # 1 hour instead of 1 day
yopass-share --check                          # probe the backend
```

Output is `key=value` lines you can parse or relay:

```
url=https://share.yopass.se/#/s/<uuid>/<key>   <- full one-time link, includes key
link=https://share.yopass.se/#/s/<uuid>        <- link without the key
key=<24-hex-decryption-key>
uuid=<id>
expires=<unix time>
one_time=true
```

## Report both parts back

Always tell the user the **URL** and the **decryption key**, as two separate
things, and say the link self-destructs on first view and expires in 1 day:

> Link: `https://share.yopass.se/#/s/3SEEGlt.../e2fe866b...`
> Key: `e2fe866ba262e13b9e030c91` (also in the URL above)
> Single use - opening it consumes the secret; expires in 1 day.

Prefer sending the link and key over different channels if the user is handing
them to a third party. If they only want it for themselves, the combined URL is
fine.

## Rules that matter

- **One-time means one view.** The link is dead after the first successful read
  (`GET /secret/<uuid>` then returns 404), and there is no way to un-spend it.
  If the recipient might not be ready, say so before sharing, or use
  `--no-onetime` (still capped at the expiry) - and be explicit that you did.
- **Do not re-open the link yourself to verify it.** That consumes it. The script
  already proves decryptability locally before uploading, and `--check` verifies
  the backend. Use the browser only when the user asks you to confirm a link they
  received (and warn them it will burn it).
- **Expiry is a preset, not arbitrary.** `share.yopass.se` runs with
  `ALLOW_CUSTOM_EXPIRATION=false`, so only `3600`, `86400`, `604800` are accepted.
  The script asks `/config` and rejects anything else locally, before any upload.
  If you need a different lifetime, self-host Yopass instead of guessing values.
- **The key lives in the URL fragment** (after `#`), so it never reaches the
  server; that is what makes the combined URL usable. Still treat it as a secret:
  it is in the user's clipboard, shell history, and any logs of this session.
- **Never echo the plaintext secret** to stdout, into a commit, or into the hub
  chat. Pipe it straight into `yopass-share`. If you must stage it in a variable,
  avoid `set -x` and never write it to a persistent file; the script shreds its
  own temp dir on exit.
- Long or multiline secrets, binary files, quotes, backslashes, tabs and non-ASCII
  all roundtrip correctly - the script JSON-encodes the armored block and
  byte-compares the local decrypt against the input file.

## Reading a link someone sent you

The fragment is not sent to the server, so curl cannot decrypt. Open it in the
browser tool (navigate to the full `#/s/<uuid>/<key>` URL, click *Reveal Secure
Message*, read the text) - or decrypt locally if you have the ciphertext and key:

```sh
curl -s https://api2.yopass.se/secret/<uuid> | jq -r .message > m.asc  # spends it
gpg --batch --quiet --pinentry-mode loopback --passphrase '<key>' --decrypt m.asc
```

## Backend facts (verified against share.yopass.se)

| Item | Value |
| --- | --- |
| API base | `https://api2.yopass.se` (the `api.yopass.se` host returns 403) |
| Create | `POST /create/secret`, JSON `{message, expiration, one_time}` |
| Read | `GET /secret/<uuid>` (one-shot), `GET /secret/<uuid>/status` |
| Config | `GET /config`: `MIN_EXPIRATION` 60, `MAX_EXPIRATION` 7776000, presets 1h/1d/7d |
| Link | `https://share.yopass.se/#/s/<uuid>/<key>` |
| Crypto | OpenPGP symmetric, AES-256, SHA-512 S2K, count 65011712 |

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
  URL from the successful attempt.
