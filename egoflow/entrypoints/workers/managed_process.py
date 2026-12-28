"""Guard a child process group until its server closes the ownership pipe."""

import argparse
import os
import signal
import subprocess
import sys
import threading


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner-fd", type=int, required=True)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("child command is required")

    def owner_watch() -> None:
        try:
            while os.read(args.owner_fd, 1):
                pass
        finally:
            os.killpg(os.getpgrp(), signal.SIGKILL)

    threading.Thread(target=owner_watch, daemon=True).start()
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL)
    code = process.wait()
    if code:
        print(f"Managed worker exited with status {code}", file=sys.stderr, flush=True)
    # Include the guardian: it must not leave helpers without a live owner watchdog.
    os.killpg(os.getpgrp(), signal.SIGKILL)


if __name__ == "__main__":
    main()
