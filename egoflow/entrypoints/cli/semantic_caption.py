"""Production caption CLI talks to the owning Web server, never creates a second GPU manager."""

import argparse
import json
from pathlib import Path
from typing import get_args
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from egoflow.core.captioning import CaptionLanguage


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", default="http://127.0.0.1:8765")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("capacity")
    commands.add_parser("input-options")
    commands.add_parser("list")
    create = commands.add_parser("create")
    create.add_argument("--request", type=Path, required=True)
    create.add_argument(
        "--language",
        choices=get_args(CaptionLanguage),
        help="override the request output language (default: request value, or en)",
    )
    for name in ("show", "results", "pause", "resume", "terminate"):
        command = commands.add_parser(name)
        command.add_argument("task_id")
    args = parser.parse_args()
    server = urlsplit(args.server)
    if (
        server.scheme != "http"
        or server.hostname not in ("localhost", "127.0.0.1", "::1")
        or server.username
        or server.password
        or server.query
        or server.fragment
        or server.path not in ("", "/")
    ):
        parser.error("server must be a local HTTP origin")
    route = args.server.rstrip("/") + "/api/semantic-caption-tasks"
    body = None
    if args.command in ("capacity", "input-options"):
        route += "/" + args.command
    elif args.command == "create":
        payload = json.loads(args.request.read_text())
        if not isinstance(payload, dict):
            parser.error("request must be a JSON object")
        if args.language is not None:
            payload["language"] = args.language
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    elif args.command not in ("list",):
        if not all(c.isalnum() or c in "_-" for c in args.task_id):
            parser.error("invalid task ID")
        route += "/" + args.task_id
        if args.command != "show":
            route += "/" + args.command
        if args.command in ("pause", "resume", "terminate"):
            body = b"{}"
    request = Request(
        route,
        data=body,
        headers={"Content-Type": "application/json", "Origin": args.server.rstrip("/")},
    )
    with build_opener(ProxyHandler({})).open(request, timeout=30) as response:
        print(json.dumps(json.load(response), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
