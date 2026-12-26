#!/usr/bin/env python3
"""Connect an agent session to PineSpeak's authenticated draft inbox.

The commands only register, retrieve and acknowledge text. They never execute
transcribed words or send them to an agent automatically. Supply a dedicated
PineSpeak client token through PINESPEAK_TOKEN_FILE.
"""
import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler


class UnavailableError(ValueError):
    pass


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, newurl):
        return None


class Client:
    def __init__(self):
        self.url = os.environ.get("PINESPEAK_URL", "http://127.0.0.1:8179").rstrip("/")
        parts = urlsplit(self.url)
        if (parts.scheme not in ("http", "https") or not parts.hostname or parts.username
                or parts.password or parts.query or parts.fragment or parts.path):
            raise ValueError("Set PINESPEAK_URL to the PineSpeak service address.")
        token_path = os.environ.get("PINESPEAK_TOKEN_FILE", "")
        if not token_path:
            raise ValueError("Set PINESPEAK_TOKEN_FILE to this client's dedicated token file.")
        try:
            self.token = Path(token_path).read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError):
            raise ValueError("The PineSpeak token file could not be read.") from None
        if not self.token or any(c.isspace() for c in self.token):
            raise ValueError("The PineSpeak token file is invalid.")
        self.opener = build_opener(ProxyHandler({}), NoRedirects())

    def request(self, method, path, body=None):
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = Request(self.url + "/api/v1/pinespeak" + path, data=data, method=method,
                      headers={"Authorization": "Bearer " + self.token,
                               "Content-Type": "application/json", "Accept": "application/json"})
        try:
            with self.opener.open(req, timeout=15) as response:
                return json.load(response)
        except HTTPError as error:
            if error.code >= 500 or error.code == 429:
                raise UnavailableError("PineSpeak is currently unavailable.") from None
            raise ValueError("PineSpeak refused the request (HTTP %d)." % error.code) from None
        except (URLError, TimeoutError, OSError):
            raise UnavailableError("PineSpeak is unavailable. No message was acknowledged.") from None


def identifier(value):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", value):
        raise argparse.ArgumentTypeError("Use 1-80 letters, digits, underscores or hyphens.")
    return value


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    register = sub.add_parser("register", help="Register or heartbeat this agent session.")
    register.add_argument("--id", required=True, type=identifier)
    register.add_argument("--name", required=True)
    watch = sub.add_parser("watch", help="Keep the session online and print new pending drafts as JSON.")
    watch.add_argument("--id", required=True, type=identifier)
    watch.add_argument("--name", required=True)
    pending = sub.add_parser("pending", help="Read pending and claimed drafts; does not acknowledge them.")
    pending.add_argument("--id", required=True, type=identifier)
    pending.add_argument("--limit", type=int, default=100)
    pending.add_argument("--offset", type=int, default=0)
    for command in ("claim", "acknowledge"):
        item = sub.add_parser(command, help=("Claim a draft for review." if command == "claim"
                                            else "Explicitly mark a reviewed draft received."))
        item.add_argument("delivery_id", type=identifier)
    args = parser.parse_args(argv)
    if getattr(args, "name", None) is not None:
        args.name = args.name.strip()
        if not 1 <= len(args.name) <= 160:
            parser.error("Choose a session name of 1-160 characters.")
    if args.command == "pending" and not (1 <= args.limit <= 200 and args.offset >= 0):
        parser.error("limit must be 1-200 and offset must be nonnegative.")
    try:
        client = Client()
        if args.command == "register":
            result = client.request("POST", "/destinations",
                                    {"id": args.id, "name": args.name, "kind": "agent"})
        elif args.command == "pending":
            result = client.request("GET", "/destinations/" + args.id + "/deliveries?"
                                    + urlencode({"limit": args.limit, "offset": args.offset}))
        elif args.command in ("claim", "acknowledge"):
            result = client.request("POST", "/deliveries/" + args.delivery_id + "/" + args.command)
        else:
            emitted = set()
            heartbeat = 0
            backoff = 2
            while True:
                try:
                    now = time.monotonic()
                    if now >= heartbeat:
                        client.request("POST", "/destinations",
                                       {"id": args.id, "name": args.name, "kind": "agent"})
                        heartbeat = now + 60
                    offset = 0
                    current = set()
                    while True:
                        result = client.request("GET", "/destinations/" + args.id + "/deliveries?"
                                                + urlencode({"limit": 200, "offset": offset}))
                        items = result.get("items", [])
                        for delivery in items:
                            current.add(delivery["id"])
                            if delivery["id"] not in emitted:
                                # JSON escaping keeps terminal control characters inert.
                                print(json.dumps(delivery, ensure_ascii=True), flush=True)
                                emitted.add(delivery["id"])
                        offset += len(items)
                        if not items or offset >= result.get("total", offset) or len(items) < 200:
                            break
                    # Acknowledged deliveries leave this inbox, so the watcher's
                    # duplicate suppression stays bounded to current drafts.
                    emitted.intersection_update(current)
                    backoff = 2
                    time.sleep(5)
                except UnavailableError:
                    print("PineSpeak is unavailable; reconnecting in %d seconds." % backoff,
                          file=sys.stderr, flush=True)
                    heartbeat = 0
                    time.sleep(backoff)
                    backoff = min(60, backoff * 2)
        print(json.dumps(result, ensure_ascii=True, indent=2))
        return 0
    except KeyboardInterrupt:
        return 0
    except (ValueError, KeyError) as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
