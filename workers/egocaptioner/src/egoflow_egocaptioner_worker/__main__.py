"""Explicit standalone development inference; production tasks use the server API."""

import argparse
import json
import os
from pathlib import Path
from uuid import uuid4

from .config import read_config
from .managed_adapter import EgoCaptionerAdapter


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--standalone", action="store_true", required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--request", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    config = read_config(args.config)
    adapter = EgoCaptionerAdapter()
    adapter.load(config.model_dump(mode="json"), args.output)
    path = adapter.infer(str(uuid4()), json.loads(args.request.read_text()))
    print(path)


if __name__ == "__main__":
    main()
