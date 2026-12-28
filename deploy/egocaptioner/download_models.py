"""Download the pinned official EgoCaptioner inference assets, with resume and hashes."""

import argparse
import hashlib
import json
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


def verify(path, entry):
    if not path.is_file() or path.stat().st_size != entry["size"]:
        return False
    digest = hashlib.sha256() if "sha256" in entry else hashlib.sha1()
    if "sha256" not in entry:
        digest.update(f"blob {entry['size']}\0".encode())
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest() == entry.get("sha256", entry.get("git_blob"))


def download(root, entry, check_only, downloader):
    target = root / entry["path"]
    if verify(target, entry):
        print(f"Verified: {target}", flush=True)
        return
    if check_only:
        raise RuntimeError(f"Missing or corrupt model file: {target}")
    if target.exists():
        raise RuntimeError(f"Existing file failed verification; preserve and inspect: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".part")
    print(f"Downloading: {target} ({entry['size']:,} bytes)", flush=True)
    if downloader == "aria2":
        command = [
            "aria2c",
            "--continue=true",
            "--auto-file-renaming=false",
            "--allow-overwrite=false",
            "--file-allocation=none",
            "--max-connection-per-server=8",
            "--split=8",
            "--min-split-size=16M",
            "--max-tries=6",
            "--retry-wait=3",
            "--connect-timeout=30",
            "--timeout=120",
            "--summary-interval=30",
            "--console-log-level=warn",
            "--download-result=hide",
            "--dir",
            str(partial.parent),
            "--out",
            partial.name,
        ]
        if "sha256" in entry:
            command.append(f"--checksum=sha-256={entry['sha256']}")
        command.append(entry["url"])
    else:
        if partial.with_name(partial.name + ".aria2").exists():
            raise RuntimeError(f"Resume this segmented download with --downloader aria2: {partial}")
        command = [
            "curl",
            "--fail",
            "--location",
            "--silent",
            "--show-error",
            "--retry",
            "5",
            "--retry-all-errors",
            "--retry-delay",
            "3",
            "--connect-timeout",
            "30",
            "--speed-limit",
            "1024",
            "--speed-time",
            "120",
            "--continue-at",
            "-",
            "--output",
            str(partial),
            entry["url"],
        ]
    for attempt in range(6):
        try:
            subprocess.run(command, check=True)
            break
        except subprocess.CalledProcessError:
            if downloader != "aria2" or attempt == 5:
                raise
            print(f"Retrying transfer ({attempt + 1}/5): {target}", flush=True)
            time.sleep(3)
    if not verify(partial, entry):
        raise RuntimeError(f"Downloaded file failed size/hash verification: {partial}")
    partial.replace(target)
    print(f"Verified: {target}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).resolve().parents[2] / "models" / "egocaptioner",
    )
    parser.add_argument("--check", action="store_true", help="Verify without downloading")
    parser.add_argument("--downloader", choices=("curl", "aria2"), default="curl")
    args = parser.parse_args()
    manifest = json.loads(Path(__file__).with_name("models.lock.json").read_text())
    with ThreadPoolExecutor(max_workers=4) as executor:
        list(
            executor.map(
                lambda entry: download(args.output, entry, args.check, args.downloader),
                manifest["files"],
            )
        )
    print(f"All {len(manifest['files'])} files verified.", flush=True)


if __name__ == "__main__":
    main()
