PYTHON ?= .venv/bin/python
UV ?= uv
EXTRAS ?=
PROJECT_ROOT ?= $(CURDIR)
PYTHON_VERSION := $(strip $(shell cat .python-version))
export UV_CACHE_DIR ?= $(CURDIR)/.cache/uv
export UV_PYTHON_INSTALL_DIR ?= $(CURDIR)/.cache/python

.DEFAULT_GOAL := help
.PHONY: help install-dev sync lock lock-check format format-check lint typecheck boundaries check build package-check environment-check db-init db-upgrade db-status python-install package-check-metadata

help:
	@echo "install-dev   Sync the locked editable package and development tools into .venv"
	@echo "sync          Sync locked dependencies; EXTRAS='video trajectory' adds features"
	@echo "lock          Update uv.lock after intentional dependency changes"
	@echo "lock-check    Check pyproject.toml and uv.lock consistency (offline)"
	@echo "format        Format Python files (modifies files)"
	@echo "check         Run format, lint, type, dependency-boundary and schema checks"
	@echo "build         Build wheel and source distribution into dist/"
	@echo "package-check Build and verify isolated wheel/source installation"
	@echo "package-check-web Verify the installed HTTP server with the web extra"
	@echo "environment-check Rebuild a temporary locked environment and run checks"
	@echo "deploy-check  Show the local Compose project and latest CI-approved release"
	@echo "deploy        Build and deploy that release locally (DOCKER_SUDO=1 for sudo docker)"
	@echo "deploy-enable/deploy-disable Start or stop automatic deployment via systemd --user"
	@echo "db-init/db-upgrade/db-status Manage local metadata for PROJECT_ROOT (absolute path)"
	@echo "Use PYTHON=/path/to/python to select an interpreter."

install-dev: sync

python-install:
	$(UV) python install --no-bin --python-downloads-json-url 'file://$(CURDIR)/deploy/python-downloads.json' $(PYTHON_VERSION)

sync: python-install
	$(UV) sync --locked --extra dev $(foreach extra,$(EXTRAS),--extra $(extra))

lock:
	$(UV) lock

lock-check:
	$(UV) lock --check --offline

format:
	$(PYTHON) -m ruff format .

format-check:
	$(PYTHON) -m ruff format --check .

lint:
	$(PYTHON) -m ruff check .

typecheck:
	$(PYTHON) -m mypy

boundaries:
	$(PYTHON) scripts/check_imports.py

check: lock-check format-check lint typecheck boundaries

build:
	$(PYTHON) -m build --no-isolation

package-check:
	$(PYTHON) scripts/check_package.py

package-check-metadata:
	$(PYTHON) scripts/check_package.py --metadata

.PHONY: package-check-web
package-check-web:
	$(PYTHON) scripts/check_package.py --web

environment-check:
	$(PYTHON) scripts/check_environment.py --uv '$(UV)' $(foreach extra,$(EXTRAS),--extra $(extra))

db-init:
	$(PYTHON) -m egoflow.persistence init --project-root '$(PROJECT_ROOT)'

db-upgrade:
	$(PYTHON) -m egoflow.persistence upgrade --project-root '$(PROJECT_ROOT)'

db-status:
	$(PYTHON) -m egoflow.persistence status --project-root '$(PROJECT_ROOT)'

.PHONY: schemas schema-check

schemas:
	$(PYTHON) scripts/generate_contract_schemas.py --write

schema-check:
	$(PYTHON) scripts/generate_contract_schemas.py --check

check: schema-check

.PHONY: deploy deploy-check deploy-enable deploy-disable

deploy-check:
	python3 deploy/local/release.py --check

deploy:
	python3 deploy/local/release.py $(if $(filter 1,$(DOCKER_SUDO)),--sudo)

deploy-enable: deploy-check
	docker info --format '{{.ServerVersion}}'
	systemctl --user link "$(CURDIR)/deploy/local/egoflow-release@.service" "$(CURDIR)/deploy/local/egoflow-release@.timer"
	systemctl --user daemon-reload
	systemctl --user enable --now "$$(systemd-escape --path --template=egoflow-release@.timer "$(CURDIR)")"

deploy-disable:
	systemctl --user disable --now "$$(systemd-escape --path --template=egoflow-release@.timer "$(CURDIR)")"
