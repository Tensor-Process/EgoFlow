"""Reconstruct a clean locked environment without modifying the working .venv."""

import argparse
import os
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FEATURE_IMPORTS = {
    "trajectory": ["numpy", "scipy", "h5py"],
    "video": ["av"],
    "analytics": ["pandas", "pyarrow", "duckdb"],
    "metadata": ["sqlalchemy", "alembic"],
    "web": ["fastapi", "uvicorn", "sqlalchemy", "alembic"],
    "cli": ["typer"],
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--uv", default="uv")
    parser.add_argument("--extra", action="append", default=[])
    arguments = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="egoflow-environment-") as directory:
        environment = Path(directory) / "venv"
        variables = {**os.environ, "UV_PROJECT_ENVIRONMENT": str(environment)}
        command = [arguments.uv, "sync", "--locked", "--extra", "dev"]
        for extra in arguments.extra:
            command.extend(["--extra", extra])
        subprocess.run(command, cwd=ROOT, env=variables, check=True)
        python = environment / "bin" / "python"
        configuration = (environment / "pyvenv.cfg").read_text()
        if "include-system-site-packages = false" not in configuration:
            raise RuntimeError("Rebuilt environment must not inherit global packages")
        subprocess.run(
            [
                str(python),
                "-c",
                "import platform; print('Rebuilt Python:', platform.python_version())",
            ],
            cwd=ROOT,
            env=variables,
            check=True,
        )
        subprocess.run(
            [arguments.uv, "pip", "check", "--python", str(python)],
            cwd=ROOT,
            env=variables,
            check=True,
        )
        features = set(arguments.extra)
        if "m0" in features:
            features.update(("trajectory", "video", "analytics", "metadata", "cli"))
        imports = [
            name for feature in sorted(features) for name in FEATURE_IMPORTS.get(feature, [])
        ]
        if imports:
            subprocess.run(
                [
                    str(python),
                    "-u",
                    "-c",
                    "import importlib, sys\n"
                    "for name in sys.argv[1:]:\n"
                    "    print('Importing', name, flush=True)\n"
                    "    print(name, importlib.import_module(name).__version__, flush=True)\n",
                    *imports,
                ],
                cwd=ROOT,
                env=variables,
                check=True,
                timeout=300,
            )
        subprocess.run(["make", "check", f"PYTHON={python}"], cwd=ROOT, env=variables, check=True)
    print("Clean locked environment reconstruction passed.")


if __name__ == "__main__":
    main()
