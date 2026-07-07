#!/usr/bin/env python3
"""
Watch router callback logs and notify when a bundle is included.

This process is intentionally read-only: it tails existing logs, keeps a small
dedupe state file, and never touches the live trading process.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


INCLUDED_RE = re.compile(
    r"(?P<ts>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3}).*"
    r"Bundle INCLUDED.*block (?P<block>\d+).*txHash=(?P<tx>0x[a-fA-F0-9]{64})"
)


def load_env(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


def load_seen(path: Path) -> set[str]:
    if not path.exists():
        return set()
    try:
        return set(json.loads(path.read_text()))
    except Exception:
        return set()


def save_seen(path: Path, seen: set[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(sorted(seen), indent=2))


def scan_included(log_glob: str) -> list[dict[str, str]]:
    events: list[dict[str, str]] = []
    for path in sorted(Path(".").glob(log_glob)):
        try:
            lines = path.read_text(errors="ignore").splitlines()
        except OSError:
            continue
        for line in lines:
            match = INCLUDED_RE.search(line)
            if not match:
                continue
            event = match.groupdict()
            event["log"] = str(path)
            events.append(event)
    return events


def post_json(url: str, payload: dict[str, str], headers: dict[str, str] | None = None) -> None:
    data = json.dumps(payload).encode()
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json", **(headers or {})},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=8) as resp:
        resp.read()


def post_form(url: str, payload: dict[str, str]) -> None:
    data = urllib.parse.urlencode(payload).encode()
    req = urllib.request.Request(url, data=data, method="POST")
    with urllib.request.urlopen(req, timeout=8) as resp:
        resp.read()


def notify_mac(title: str, body: str) -> None:
    script = (
        'display notification '
        + json.dumps(body)
        + ' with title '
        + json.dumps(title)
        + ' sound name "Glass"'
    )
    subprocess.run(["osascript", "-e", script], check=False)


def notify_phone(title: str, body: str) -> list[str]:
    sent: list[str] = []

    bark_url = os.environ.get("BARK_PUSH_URL", "").strip()
    if bark_url:
        url = bark_url.rstrip("/") + "/" + urllib.parse.quote(title) + "/" + urllib.parse.quote(body)
        urllib.request.urlopen(url, timeout=8).read()
        sent.append("bark")

    ntfy_url = os.environ.get("NTFY_TOPIC_URL", "").strip()
    if ntfy_url:
        req = urllib.request.Request(
            ntfy_url,
            data=body.encode(),
            headers={"Title": title, "Priority": "high", "Tags": "moneybag"},
            method="POST",
        )
        urllib.request.urlopen(req, timeout=8).read()
        sent.append("ntfy")

    tg_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    tg_chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if tg_token and tg_chat:
        url = f"https://api.telegram.org/bot{tg_token}/sendMessage"
        post_form(url, {"chat_id": tg_chat, "text": f"{title}\n{body}"})
        sent.append("telegram")

    webhook = os.environ.get("INCLUDED_NOTIFY_WEBHOOK_URL", "").strip()
    if webhook:
        post_json(webhook, {"title": title, "body": body})
        sent.append("webhook")

    return sent


def handle_event(event: dict[str, str]) -> None:
    title = "Router callback INCLUDED"
    body = f"block {event['block']} tx {event['tx']}"
    print(f"[INCLUDED NOTIFIER] {event['ts']} {body}", flush=True)
    notify_mac(title, body)
    try:
        sent = notify_phone(title, body)
        if sent:
            print(f"[INCLUDED NOTIFIER] phone sent via {','.join(sent)}", flush=True)
        else:
            print("[INCLUDED NOTIFIER] no phone endpoint configured; Mac notification only", flush=True)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        print(f"[INCLUDED NOTIFIER] phone notify error: {exc}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Notify when router callback bundle is included")
    parser.add_argument("--interval", type=float, default=5.0)
    parser.add_argument("--log-glob", default="logs/callback_router_live*_screen450k_prio3_*.log")
    parser.add_argument("--state", default=".codex/router_included_notifier_seen.json")
    parser.add_argument("--env", default=".env")
    args = parser.parse_args()

    load_env(Path(args.env))
    state_path = Path(args.state)
    seen = load_seen(state_path)
    print(
        f"[INCLUDED NOTIFIER] watching {args.log_glob}; seen={len(seen)} interval={args.interval}s",
        flush=True,
    )

    while True:
        for event in scan_included(args.log_glob):
            key = event["tx"]
            if key in seen:
                continue
            seen.add(key)
            save_seen(state_path, seen)
            handle_event(event)
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
