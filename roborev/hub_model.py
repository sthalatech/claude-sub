#!/usr/bin/env python3
"""Show, list, or change the model the central RoboRev hub reviews with.

Run on the hub VM (roborev-sthala). The choice lives in
/etc/claude-sub/roborev-hub.env, which the review daemon reads at start, so no
unit file changes and no reinstall is needed to switch models.
"""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import urllib.request

ENV_FILE = Path(os.environ.get("ROBOREV_HUB_ENV") or "/etc/claude-sub/roborev-hub.env")
DEFAULTS = {"ROBOREV_HUB_GATEWAY": "https://llm.int.exe.xyz/v1/chat/completions",
            "ROBOREV_HUB_MODEL": "gpt-4.1-mini"}
MODEL_ID = re.compile(r"[\w.:/@+-]{1,200}\Z")
UNIT = "claude-sub-roborev-daemon.service"


def current():
    values = dict(DEFAULTS)
    try:
        for line in ENV_FILE.read_text().splitlines():
            name, _, value = line.partition("=")
            if name.strip() in values:
                values[name.strip()] = value.strip()
    except OSError:
        pass
    return values


def opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def gateway_base(chat_url):
    return chat_url.rstrip("/").removesuffix("/chat/completions")


def opencode_gateway():
    """This VM's own OpenCode Go integration, if it has one.

    setup-infisical.sh creates one per VM named opencode-go-<vm>, attached to
    that VM only, so its URL is reachable without any key on disk.
    """
    try:
        name = fetch("https://reflection.int.exe.xyz/")["name"]
    except (OSError, ValueError, KeyError) as exc:
        fail(f"cannot read the VM name from reflection: {brief(exc)}")
    if not re.fullmatch(r"[a-z0-9-]{1,63}\Z", str(name)):
        fail(f"unexpected VM name {name!r}")
    return f"https://opencode-go-{name}.int.exe.xyz/v1/chat/completions"


def fetch(url, payload=None, timeout=20):
    request = urllib.request.Request(url, data=None if payload is None else json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"},
                                     method="POST" if payload is not None else "GET")
    with opener().open(request, timeout=timeout) as response:
        return json.loads(response.read(4 * 1024 * 1024))


def list_models(chat_url):
    data = fetch(gateway_base(chat_url) + "/models")
    ids = [m["id"] for m in data.get("data", []) if isinstance(m, dict) and m.get("id")]
    return sorted(ids)


def probe(chat_url, model):
    """Ask the gateway for a tiny review-shaped answer before switching to it."""
    prompt = ('Return only a JSON object with keys schema_version (3), summary, '
              'verdict ("pass"), findings (empty list).')
    try:
        data = fetch(chat_url, {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "response_format": {"type": "json_object"},
            "max_completion_tokens": 200,
        }, timeout=60)
    except (OSError, ValueError) as exc:
        fail(f"model {model!r} did not answer at {chat_url}: {brief(exc)}")
    try:
        choice = data["choices"][0]
        text = choice["message"]["content"]
    except (KeyError, IndexError, TypeError):
        fail(f"model {model!r} returned an unexpected shape: {brief(data)}")
    if choice.get("finish_reason") != "stop":
        fail(f"model {model!r} stopped with {choice.get('finish_reason')}; it must complete a JSON review")
    try:
        if not isinstance(json.loads(text), dict):
            raise ValueError("not an object")
    except ValueError:
        fail(f"model {model!r} did not return JSON, so it cannot review patches")
    return text.strip()


def brief(value, limit=200):
    return " ".join(str(value).split())[:limit]


def fail(message):
    print(f"roborev-hub-model: {message}", file=sys.stderr)
    sys.exit(1)


def write_env(values):
    body = "".join(f"{name}={values[name]}\n" for name in ("ROBOREV_HUB_GATEWAY", "ROBOREV_HUB_MODEL"))
    tmp = ENV_FILE.with_suffix(".tmp")
    try:
        tmp.write_text(body)
        os.chmod(tmp, 0o644)
        os.replace(tmp, ENV_FILE)
    except OSError as exc:
        tmp.unlink(missing_ok=True)
        fail(f"cannot write {ENV_FILE} (run with sudo on the hub VM): {brief(exc)}")


def restart_daemon():
    for args in (["systemctl", "daemon-reload"], ["systemctl", "restart", UNIT]):
        proc = subprocess.run(args, capture_output=True, timeout=120, check=False)
        if proc.returncode:
            fail(f"{' '.join(args)} failed: {brief(proc.stderr.decode(errors='replace'))}"
                 " (run with sudo on the hub VM)")


def show(_args):
    values = current()
    for name in ("ROBOREV_HUB_GATEWAY", "ROBOREV_HUB_MODEL"):
        source = "" if values[name] == DEFAULTS[name] else "  (set in " + str(ENV_FILE) + ")"
        print(f"{name.lower().removeprefix('roborev_hub_')} = {values[name]}{source}")
    print(f"file: {ENV_FILE}" if ENV_FILE.is_file() else f"file: {ENV_FILE} (absent; defaults in use)")


def chat_url_for(args, values):
    if args.gateway and args.opencode:
        fail("choose either --gateway or --opencode")
    if args.gateway:
        return args.gateway
    if args.opencode:
        return opencode_gateway()
    return values["ROBOREV_HUB_GATEWAY"]


def do_list(args):
    chat_url = chat_url_for(args, current())
    try:
        ids = list_models(chat_url)
    except (OSError, ValueError) as exc:
        fail(f"cannot list models at {gateway_base(chat_url)}/models: {brief(exc)}")
    print(f"{len(ids)} models at {gateway_base(chat_url)}")
    for name in ids:
        print(" ", name)
    print("Set one with: sudo roborev-hub-model set <model> [--gateway CHAT_URL | --opencode]")


def do_set(args):
    model = args.model
    if not MODEL_ID.fullmatch(model):
        fail(f"unexpected model name {model!r}")
    values = current()
    chat_url = chat_url_for(args, values)
    stored = model
    try:
        ids = list_models(chat_url)
    except (OSError, ValueError) as exc:
        ids = []
        print(f"  (model list unavailable here: {brief(exc)}; probing directly)")
    if ids:
        matches = [i for i in ids if i == model or i.rsplit("/", 1)[-1] == model]
        if not matches:
            hint = ", ".join(i.rsplit("/", 1)[-1] for i in ids[:12])
            fail(f"model {model!r} is not offered by {gateway_base(chat_url)}; e.g. {hint}")
        if args.use_listed_id:
            stored = matches[0]  # The gateway's own id, e.g. provider-prefixed.
    # Probe with the exact string that will be stored, so a name this gateway
    # would reject fails here rather than on the next review.
    reply = probe(chat_url, stored)
    write_env({"ROBOREV_HUB_GATEWAY": chat_url, "ROBOREV_HUB_MODEL": stored})
    restart_daemon()
    print(f"reviews now use {stored} at {chat_url}")
    print(f"probe reply: {brief(reply, 120)}")
    print(f"queued reviews pick this up after the restart; watch: journalctl -u {UNIT} -f")


def add_gateway(parser):
    parser.add_argument("--gateway", help="chat-completions URL to use")
    parser.add_argument("--opencode", action="store_true",
                        help="use this VM's opencode-go-<vm> integration instead")


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("show", help="print the gateway and model in use").set_defaults(func=show)
    listing = commands.add_parser("list", help="list models a gateway offers")
    add_gateway(listing)
    listing.set_defaults(func=do_list)
    setter = commands.add_parser("set", help="switch the review model (verifies it works first)")
    setter.add_argument("model")
    add_gateway(setter)
    setter.add_argument("--use-listed-id", action="store_true",
                        help="store the gateway's own id (e.g. provider-prefixed) instead of the name given")
    setter.set_defaults(func=do_set)
    args = parser.parse_args()
    args.func(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
