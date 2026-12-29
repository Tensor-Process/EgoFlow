"""Deploy a CI-approved release without checking it out over the development tree."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
VERSION = re.compile(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
SERVICE = "egoflow"
DOCKER = ["docker"]


def run(*args: str, capture: bool = False, stdin: str | None = None) -> str:
    result = subprocess.run(
        args,
        cwd=ROOT,
        input=stdin,
        text=True,
        stdout=subprocess.PIPE if capture else None,
        check=True,
    )
    return (result.stdout or "").strip()


def version(tag: str) -> tuple[int, ...]:
    match = VERSION.fullmatch(tag)
    if not match:
        raise ValueError(f"版本号应为 v1.2.3 格式，实际为 {tag!r}")
    return tuple(map(int, match.groups()))


def latest(refs: str) -> tuple[str, str] | None:
    """Match a lightweight CI marker against the (possibly annotated) release tag."""
    remote = {ref: sha for sha, ref in (line.split() for line in refs.splitlines())}
    prefix = "refs/tags/deploy/"
    tags = [ref[len(prefix) :] for ref in remote if ref.startswith(prefix)]
    tag = max((t for t in tags if VERSION.fullmatch(t)), key=version, default=None)
    if tag is None:
        return None
    commit = remote[prefix + tag]
    ref = "refs/tags/" + tag
    if (
        not re.fullmatch("[0-9a-f]{40}", commit)
        or remote.get(ref + "^{}", remote.get(ref)) != commit
    ):
        raise ValueError(f"{tag} 与 CI 记录的提交不一致，已停止部署")
    return tag, commit


def compose(config: dict[str, Any], *args: str, capture: bool = False) -> str:
    # Preserve the trusted local project's absolute mounts, port, GPU overrides and volume.
    return run(
        *DOCKER,
        "compose",
        "-p",
        config["name"],
        "-f",
        "-",
        *args,
        stdin=json.dumps(config).replace("$", "$$"),
        capture=capture,
    )


def build(config: dict[str, Any], folder: Path, tag: str, commit: str) -> str:
    source = folder / "source"
    url = run("git", "remote", "get-url", "origin", capture=True)
    # Do not rely on a remote tag alone to decide which code may run locally.
    run(
        "git",
        "clone",
        "--no-checkout",
        "--filter=blob:none",
        "--single-branch",
        "--branch",
        "main",
        "--no-tags",
        "--",
        url,
        str(source),
    )
    run("git", "-C", str(source), "merge-base", "--is-ancestor", commit, "origin/main")
    run("git", "-C", str(source), "checkout", "--detach", commit)
    for name in ("Dockerfile", ".dockerignore", "deploy/docker/serve.py"):
        if not (source / name).is_file():
            raise ValueError(f"{tag} 缺少 {name}")
    image = f"{config['name']}-release:{commit}"
    service = config["services"][SERVICE]
    service["image"] = image
    service["build"]["context"] = str(source)
    compose(config, "build", SERVICE)
    # Even the first launch must be able to initialize the schema and import the web server.
    run(
        *DOCKER,
        "run",
        "--rm",
        "--network",
        "none",
        "--entrypoint",
        "python",
        image,
        "-c",
        "from pathlib import Path; from egoflow.entrypoints.http.server import serve; "
        "from egoflow.core.storage_config import LocalStorageConfig; "
        "from egoflow.persistence.sqlite import initialize_storage; "
        "initialize_storage(LocalStorageConfig(project_root=Path.cwd())); "
        "assert Path('/opt/egoflow/dist/index.html').is_file()",
    )
    return image


def copy_state(image: str, source: str, dest: str, *, restore: bool = False) -> None:
    # The image initializes /workspace/.egoflow with the application's UID. Keep failed
    # migrations for inspection instead of overwriting or deleting any user files.
    script = """
set -eu
cd /workspace/.egoflow
if [ "$1" = restore ]; then
    failed=$(mktemp -d .failed-XXXXXXXX)
    find . -mindepth 1 -maxdepth 1 ! -name "$failed" -exec mv -t "$failed" -- {} +
fi
cp -a /snapshot/. .
"""
    run(
        *DOCKER,
        "run",
        "--rm",
        "--network",
        "none",
        "--entrypoint",
        "sh",
        "--mount",
        f"type=volume,src={source},dst=/snapshot,readonly,volume-nocopy",
        "--mount",
        f"type=volume,src={dest},dst=/workspace/.egoflow",
        image,
        "-ec",
        script,
        "snapshot",
        "restore" if restore else "backup",
    )


def start(config: dict[str, Any], image: str) -> None:
    config["services"][SERVICE]["image"] = image
    compose(
        config, "up", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "180", SERVICE
    )


def switch(config: dict[str, Any], image: str) -> None:
    service = config["services"][SERVICE]
    service.pop("build", None)
    service["restart"] = "unless-stopped"
    volume = config["volumes"]["state"]["name"]
    old = compose(config, "ps", "-aq", SERVICE, capture=True)
    previous = ""
    running = False
    if old:
        info = json.loads(run(*DOCKER, "inspect", old, capture=True))[0]
        if not any(
            m.get("Name") == volume and m["Destination"] == "/workspace/.egoflow"
            for m in info["Mounts"]
        ):
            raise ValueError("已有容器的数据卷与本机配置不同，取消升级")
        previous = f"{config['name']}-release:previous"
        run(*DOCKER, "image", "tag", info["Image"], previous)
        running = info["State"]["Running"]
    volumes = run(*DOCKER, "volume", "ls", "-q", capture=True).splitlines()
    backup = ""
    if volume in volumes:
        backup = f"{volume}_backup_{time.time_ns()}"
        run(*DOCKER, "volume", "create", backup)
        if running:
            compose(config, "stop", SERVICE)
        try:
            copy_state(previous or image, volume, backup)
        except (subprocess.CalledProcessError, KeyboardInterrupt):
            if running:
                run(*DOCKER, "start", old)
            raise
        print(f"已备份数据卷 {volume} 到 {backup}", flush=True)
    elif old:
        raise ValueError(f"找不到已有容器的数据卷 {volume}")
    try:
        start(config, image)
    except (subprocess.CalledProcessError, KeyboardInterrupt):
        print("新版本未通过健康检查，正在停止并恢复升级前的状态。", file=sys.stderr)
        compose(config, "stop", SERVICE)
        if backup:
            copy_state(previous or image, backup, volume, restore=True)
        if running:
            start(config, previous)
            print("已恢复旧镜像及数据卷。", file=sys.stderr)
        raise


def deploy(*, check: bool, auto: bool) -> None:
    config = json.loads(run(*DOCKER, "compose", "config", "--format", "json", capture=True))
    project = config["name"]
    volume = config["volumes"]["state"]["name"]
    port = config["services"][SERVICE]["environment"]["EGOFLOW_PORT"]
    print(f"Compose 项目 {project}，数据卷 {volume}，端口 {port}", flush=True)
    state = (
        Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "egoflow" / project
    )
    current, pending = state / "current", state / "pending"
    refs = run("git", "ls-remote", "origin", "refs/tags/v*", "refs/tags/deploy/v*", capture=True)
    release = latest(refs)
    if current.exists():
        print(f"上次成功部署 {current.read_text().strip()}")
    if pending.exists():
        print(f"正在部署或尚未完成 {pending.read_text().strip()}")
    if not release:
        print("尚无通过 CI 的正式版本。")
        return
    tag, commit = release
    print(f"可部署版本 {tag} {commit}", flush=True)
    if check:
        return
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (state / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if current.exists():
            old_tag, old_sha = current.read_text().split()
            if version(tag) < version(old_tag) or (tag == old_tag and commit != old_sha):
                raise ValueError("拒绝降级或覆盖已部署的同名版本")
            if tag == old_tag:
                print("当前版本已部署。")
                return
        if auto and pending.exists():
            raise ValueError("上次部署未完成，请检查日志后手动执行 make deploy 重试")
        run(*DOCKER, "info", "--format", "{{.ServerVersion}}")
        pending.write_text(f"{tag} {commit}\n")
        with tempfile.TemporaryDirectory(prefix="egoflow-release-") as folder:
            image = build(config, Path(folder), tag, commit)
            switch(config, image)
        pending.replace(current)
        print(f"已部署 {tag}，访问 http://127.0.0.1:{port}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="只查看本机配置和远端正式版本")
    mode.add_argument("--auto", action="store_true", help="定时检查，失败后等待手动重试")
    parser.add_argument("--sudo", action="store_true", help="只为 Docker 命令使用 sudo")
    args = parser.parse_args()
    if args.sudo:
        DOCKER.insert(0, "sudo")
    os.environ["GIT_TERMINAL_PROMPT"] = "0"
    os.environ.setdefault("GIT_SSH_COMMAND", "ssh -o BatchMode=yes -o ConnectTimeout=15")
    try:
        deploy(check=args.check, auto=args.auto)
    except BlockingIOError:
        sys.exit("已有部署正在进行。")
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f"部署检查或执行失败：{exc}")


if __name__ == "__main__":
    main()
