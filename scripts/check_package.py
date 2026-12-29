"""Build a wheel from the sdist and smoke-test it outside the source checkout."""

import argparse
import os
import subprocess
import sys
import tempfile
import venv
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--metadata", action="store_true")
    parser.add_argument("--web", action="store_true")
    arguments = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="egoflow-package-") as directory:
        workspace = Path(directory)
        artifacts = workspace / "dist"
        subprocess.run(
            [sys.executable, "-m", "build", "--no-isolation", "--outdir", str(artifacts)],
            cwd=ROOT,
            check=True,
        )
        (wheel,) = artifacts.glob("*.whl")
        with ZipFile(wheel) as archive:
            names = archive.namelist()
            unexpected = [
                name for name in names if not (name.startswith("egoflow/") or ".dist-info/" in name)
            ]
            if unexpected:
                raise RuntimeError(f"Unexpected wheel contents: {unexpected}")
            if "egoflow/py.typed" not in names:
                raise RuntimeError("Wheel is missing the typing marker")

        environment = workspace / "venv"
        venv.EnvBuilder(with_pip=True).create(environment)
        python = environment / "bin" / "python"
        # Ignore a checkout on PYTHONPATH so pip cannot mistake it for the installed wheel.
        subprocess.run(
            [
                str(python),
                "-I",
                "-m",
                "pip",
                "install",
                "--no-index",
                "--no-deps",
                str(wheel),
            ],
            cwd=workspace,
            check=True,
        )
        # No optional dependencies or source-checkout paths exist in this environment.
        subprocess.run(
            [
                str(python),
                "-I",
                "-c",
                """
import importlib
import importlib.metadata
import pathlib
import pkgutil
import sys
import egoflow

assert egoflow.__version__ == importlib.metadata.version("egoflow")
assert pathlib.Path(egoflow.__file__).is_relative_to(sys.prefix)
for module in pkgutil.walk_packages(egoflow.__path__, egoflow.__name__ + "."):
    if module.ispkg:
        importlib.import_module(module.name)
assert not {"av", "numpy", "sqlalchemy", "duckdb", "typer"}.intersection(sys.modules)
print("Installed wheel: public namespaces import without optional dependencies.")
""",
            ],
            cwd=workspace,
            check=True,
        )
        if arguments.metadata or arguments.web:
            variables = {**os.environ, "UV_PROJECT_ENVIRONMENT": str(environment)}
            subprocess.run(
                [
                    "uv",
                    "sync",
                    "--locked",
                    "--extra",
                    "web" if arguments.web else "metadata",
                    "--no-install-project",
                ],
                cwd=ROOT,
                env=variables,
                check=True,
            )
            subprocess.run(
                ["uv", "pip", "install", "--python", str(python), "--no-deps", str(wheel)],
                cwd=workspace,
                env=variables,
                check=True,
            )
            subprocess.run(
                [
                    str(python),
                    "-I",
                    "-c",
                    """
from pathlib import Path
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.persistence.sqlite import initialize_storage, database_status
from egoflow.datasets.catalog import SourceCatalog
import subprocess
import sys
settings = LocalStorageConfig(project_root=Path.cwd() / 'installed-project')
status = initialize_storage(settings)
assert status.schema_revision == '0026_training_exports'
assert database_status(settings) == status
catalog = SourceCatalog(settings)
try:
    assert catalog.list_revisions() == []
finally:
    catalog.close()
print('Installed wheel: packaged Alembic migrations initialize and reopen SQLite.')
subprocess.run([sys.executable, '-I', '-m', 'egoflow.entrypoints.workers.gallery',
                '--project-root', str(settings.project_root)], check=True, timeout=15)
assert settings.database_file.with_suffix('.gallery.lock').exists()
print('Installed wheel: independent gallery worker completed a polling cycle.')
""",
                ],
                cwd=workspace,
                env=variables,
                check=True,
            )
            for module in (
                "egoflow.entrypoints.cli.cleaning_batches",
                "egoflow.entrypoints.cli.cleaning_tasks",
                "egoflow.entrypoints.workers.cleaning_task",
                "egoflow.entrypoints.workers.gallery",
                "egoflow.entrypoints.cli.quality",
                "egoflow.entrypoints.cli.hand_pose",
                "egoflow.entrypoints.cli.semantic_caption",
            ):
                subprocess.run(
                    [str(python), "-I", "-m", module, "--help"],
                    cwd=workspace,
                    check=True,
                    stdout=subprocess.DEVNULL,
                )
            if arguments.web:
                subprocess.run(
                    [
                        str(python),
                        "-I",
                        "-c",
                        """
import json
import select
import subprocess
import sys
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

import pynvml
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.entrypoints.http.app import create_app

root = Path.cwd() / 'installed-project'
static = root / 'static'
static.mkdir()
(static / 'index.html').write_text('installed workbench')
app = create_app(LocalStorageConfig(project_root=root), static)
assert '/api/cleaning-tasks' in app.openapi()['paths']
assert not hasattr(app.state, 'services')
launcher = '''
import sys
from pathlib import Path
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.entrypoints.http.server import serve
serve(LocalStorageConfig(project_root=Path(sys.argv[1])), 0, static_root=Path(sys.argv[2]))
'''
process = subprocess.Popen([sys.executable, '-I', '-u', '-c', launcher, str(root), str(static)],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
try:
    assert select.select([process.stdout], [], [], 10)[0], 'installed server did not start'
    base = process.stdout.readline().decode().strip().removeprefix('EgoFlow: ')
    assert base.startswith('http://127.0.0.1:'), process.stderr.read().decode()
    opener = build_opener(ProxyHandler({}))
    with opener.open(base + '/', timeout=10) as response:
        assert response.read() == b'installed workbench'
    with opener.open(base + '/api/datasets', timeout=10) as response:
        assert json.load(response) == {'datasets': []}
    with opener.open(base + '/api/model-status', timeout=10) as response:
        status = json.load(response)
        assert 'gpus' in status and 'telemetry_error' in status
finally:
    process.terminate()
    process.communicate(timeout=15)
print('Installed wheel: FastAPI routes, lifespan and Uvicorn work without the source checkout.')
""",
                    ],
                    cwd=workspace,
                    env=variables,
                    check=True,
                )
    print("Package verification passed (sdist -> wheel -> isolated installation).")


if __name__ == "__main__":
    main()
