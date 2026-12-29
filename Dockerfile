ARG DOCKER_LIBRARY=docker.io/library

FROM ${DOCKER_LIBRARY}/node:24-bookworm-slim AS web
WORKDIR /web
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY apps/web/tsconfig.json apps/web/clean.mjs apps/web/build-assets.mjs ./
COPY apps/web/src ./src
RUN npm run build

FROM ${DOCKER_LIBRARY}/debian:bookworm-slim AS base

FROM base AS python
COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /usr/local/bin/uv
WORKDIR /build
ENV UV_PYTHON_INSTALL_DIR=/opt/python \
    UV_HTTP_TIMEOUT=300 \
    UV_LINK_MODE=copy
# Use the project's Python distribution for its patched SQLite WAL support.
COPY .python-version deploy/python-downloads.json ./
RUN uv python install --no-bin --python-downloads-json-url file:///build/python-downloads.json \
    "$(cat .python-version)"
COPY pyproject.toml uv.lock ./

# Each lock contains the full dependency set, including its own CUDA libraries.
# Keep these layers independent of changes to the workbench and worker sources.
FROM python AS hand
COPY workers/egohand/requirements.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv venv /opt/egohand \
    && uv export --locked --no-dev --no-emit-project --no-hashes --extra models > models.txt \
    && uv pip install --python /opt/egohand/bin/python --no-deps -r requirements.lock -r models.txt
# Keep the CUDA dependency layer cached if the GitHub archive download fails.
COPY workers/egohand/requirements-dinov3.txt ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv pip install --python /opt/egohand/bin/python --no-deps --require-hashes -r requirements-dinov3.txt
COPY README.md LICENSE ./
COPY egoflow ./egoflow
COPY workers/egohand ./workers/egohand
RUN --mount=type=cache,target=/root/.cache/uv \
    uv pip install --python /opt/egohand/bin/python --no-deps . ./workers/egohand

FROM python AS caption
COPY workers/egocaptioner/requirements.lock ./
# Use the PyTorch wheel index only for the three CUDA builds in the lock.
RUN --mount=type=cache,target=/root/.cache/uv \
    uv venv /opt/egocaptioner \
    && grep -E '^(--extra-index-url |.*\+cu128$)' requirements.lock > torch.txt \
    && grep -Ev '^(--extra-index-url |.*\+cu128$)' requirements.lock > caption.txt \
    && uv pip install --python /opt/egocaptioner/bin/python --no-deps -r torch.txt \
    && uv pip install --python /opt/egocaptioner/bin/python --no-deps -r caption.txt
COPY README.md LICENSE ./
COPY egoflow ./egoflow
COPY workers/egocaptioner ./workers/egocaptioner
RUN --mount=type=cache,target=/root/.cache/uv \
    uv pip install --python /opt/egocaptioner/bin/python --no-deps . ./workers/egocaptioner

FROM python AS backend
ENV UV_PROJECT_ENVIRONMENT=/opt/venv
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-install-project \
    --extra video --extra trajectory --extra analytics --extra web --extra models
# Explicit local installs rebuild the package even when only Python sources changed.
COPY README.md LICENSE ./
COPY egoflow ./egoflow
RUN --mount=type=cache,target=/root/.cache/uv \
    uv pip install --python /opt/venv/bin/python --no-deps .

FROM base
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg libgl1 libglib2.0-0 libgomp1 g++ \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --user-group --uid 1000 egoflow \
    && mkdir -p /opt/nvidia && ln -s libcuda.so.1 /opt/nvidia/libcuda.so \
    && install -d -o egoflow -g egoflow /workspace/.egoflow
COPY --from=hand /opt/egohand /opt/egohand
# Check the detector's shared libraries at build time. Only the NVIDIA driver
# comes from the host at runtime. No GPU or model weights are needed here.
RUN set -eu; \
    cd /opt/egohand/lib/python*/site-packages; \
    deps="$(LD_LIBRARY_PATH="$PWD/nvidia/cu13/lib:$PWD/nvidia/cudnn/lib" \
        ldd onnxruntime/capi/libonnxruntime_providers_cuda.so)"; \
    printf '%s\n' "$deps" | awk '/=> not found/ && $1 != "libcuda.so.1" { print; missing=1 } END { exit missing }'
COPY --from=caption /opt/egocaptioner /opt/egocaptioner
COPY --from=backend /opt/ /opt/
# Reject a stale server or worker package before shipping a mismatched RPC protocol.
RUN --mount=type=bind,source=egoflow,target=/src/egoflow \
    set -eu; \
    for env in /opt/venv /opt/egohand /opt/egocaptioner; do \
        diff -qr --exclude=__pycache__ /src/egoflow "$env"/lib/python*/site-packages/egoflow; \
    done
COPY --from=web /web/dist /opt/egoflow/dist
COPY deploy/egohand/*.json /opt/egoflow/egohand/
COPY deploy/egocaptioner/*.json /opt/egoflow/egocaptioner/
COPY deploy/docker/serve.py /opt/egoflow/serve.py
ENV PATH="/opt/venv/bin:${PATH}" PYTHONDONTWRITEBYTECODE=1 \
    NVIDIA_DRIVER_CAPABILITIES=compute,utility
WORKDIR /workspace
USER egoflow
EXPOSE 8765
CMD ["python", "/opt/egoflow/serve.py"]
