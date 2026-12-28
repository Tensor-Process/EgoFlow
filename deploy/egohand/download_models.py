"""Download the pinned official EgoHand inference assets, with resume and hashes."""

import argparse
import hashlib
import json
import subprocess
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


def download(root, entry, check_only):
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
    subprocess.run(
        [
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
        ],
        check=True,
    )
    if not verify(partial, entry):
        raise RuntimeError(f"Downloaded file failed size/hash verification: {partial}")
    partial.replace(target)
    print(f"Verified: {target}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).resolve().parents[2] / "models" / "egohand",
    )
    parser.add_argument("--check", action="store_true", help="Verify without downloading")
    args = parser.parse_args()
    manifest = json.loads(Path(__file__).with_name("models.lock.json").read_text())
    with ThreadPoolExecutor(max_workers=3) as executor:
        list(
            executor.map(lambda entry: download(args.output, entry, args.check), manifest["files"])
        )
    print(f"All {len(manifest['files'])} files verified.", flush=True)


if __name__ == "__main__":
    main()
