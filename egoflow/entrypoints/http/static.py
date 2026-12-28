"""Serve only the workbench build assets explicitly registered here."""

from pathlib import Path

from fastapi import APIRouter, Request
from starlette.responses import Response

STATIC_FILES = {
    "/timeline.css": ("timeline.css", "text/css; charset=utf-8"),
    **{
        f"/features/timeline/{module}.js": (
            f"features/timeline/{module}.js",
            "text/javascript; charset=utf-8",
        )
        for module in ("model", "axis", "playback", "split", "editor", "page", "view")
    },
    "/export.css": ("export.css", "text/css; charset=utf-8"),
    "/versioning.css": ("versioning.css", "text/css; charset=utf-8"),
    **{
        f"/features/versioning/{module}.js": (
            f"features/versioning/{module}.js",
            "text/javascript; charset=utf-8",
        )
        for module in (
            "actions",
            "exports",
            "export-view",
            "history",
            "merge",
            "model",
            "samples",
            "page",
            "task-target",
            "commands",
        )
    },
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/features/cleaning/page.js": ("features/cleaning/page.js", "text/javascript; charset=utf-8"),
    "/features/cleaning/state.js": ("features/cleaning/state.js", "text/javascript; charset=utf-8"),
    "/features/cleaning/templates.js": (
        "features/cleaning/templates.js",
        "text/javascript; charset=utf-8",
    ),
    "/features/datasets/annotations.js": (
        "features/datasets/annotations.js",
        "text/javascript; charset=utf-8",
    ),
    "/features/datasets/player.js": (
        "features/datasets/player.js",
        "text/javascript; charset=utf-8",
    ),
    "/features/datasets/preview.js": (
        "features/datasets/preview.js",
        "text/javascript; charset=utf-8",
    ),
    "/features/datasets/hand-overlay.js": (
        "features/datasets/hand-overlay.js",
        "text/javascript; charset=utf-8",
    ),
    "/features/datasets/page.js": ("features/datasets/page.js", "text/javascript; charset=utf-8"),
    "/features/datasets/state.js": ("features/datasets/state.js", "text/javascript; charset=utf-8"),
    "/features/datasets/templates.js": (
        "features/datasets/templates.js",
        "text/javascript; charset=utf-8",
    ),
    "/features/hand-annotation/page.js": (
        "features/hand-annotation/page.js",
        "text/javascript; charset=utf-8",
    ),
    "/features/hand-annotation/state.js": (
        "features/hand-annotation/state.js",
        "text/javascript; charset=utf-8",
    ),
    "/features/hand-annotation/summary.js": (
        "features/hand-annotation/summary.js",
        "text/javascript; charset=utf-8",
    ),
    "/features/hand-annotation/templates.js": (
        "features/hand-annotation/templates.js",
        "text/javascript; charset=utf-8",
    ),
    "/features/semantic-caption/page.js": (
        "features/semantic-caption/page.js",
        "text/javascript; charset=utf-8",
    ),
    "/features/semantic-caption/state.js": (
        "features/semantic-caption/state.js",
        "text/javascript; charset=utf-8",
    ),
    "/features/semantic-caption/templates.js": (
        "features/semantic-caption/templates.js",
        "text/javascript; charset=utf-8",
    ),
    "/shared/components.js": ("shared/components.js", "text/javascript; charset=utf-8"),
    "/shared/dom.js": ("shared/dom.js", "text/javascript; charset=utf-8"),
    "/shared/lifecycle.js": ("shared/lifecycle.js", "text/javascript; charset=utf-8"),
    "/shared/tasks.js": ("shared/tasks.js", "text/javascript; charset=utf-8"),
    "/router.js": ("router.js", "text/javascript; charset=utf-8"),
    "/shared/api.js": ("shared/api.js", "text/javascript; charset=utf-8"),
    "/shared/episode-stats.js": ("shared/episode-stats.js", "text/javascript; charset=utf-8"),
    "/shared/format.js": ("shared/format.js", "text/javascript; charset=utf-8"),
    "/cleaning-tasks.js": ("cleaning-tasks.js", "text/javascript; charset=utf-8"),
    "/cleaning-tasks.css": ("cleaning-tasks.css", "text/css; charset=utf-8"),
    "/hand-annotation-tasks.js": ("hand-annotation-tasks.js", "text/javascript; charset=utf-8"),
    "/semantic-caption-tasks.js": ("semantic-caption-tasks.js", "text/javascript; charset=utf-8"),
    "/semantic-caption-tasks.css": ("semantic-caption-tasks.css", "text/css; charset=utf-8"),
    "/hand-annotation-tasks.css": ("hand-annotation-tasks.css", "text/css; charset=utf-8"),
    "/gallery.js": ("gallery.js", "text/javascript; charset=utf-8"),
    "/model-runtime.js": ("model-runtime.js", "text/javascript; charset=utf-8"),
    "/model-runtime.css": ("model-runtime.css", "text/css; charset=utf-8"),
    "/directory-picker.js": ("directory-picker.js", "text/javascript; charset=utf-8"),
    "/sample-preview.css": ("sample-preview.css", "text/css; charset=utf-8"),
    "/player-icons.svg": ("player-icons.svg", "image/svg+xml"),
    "/gallery.css": ("gallery.css", "text/css; charset=utf-8"),
    "/egoflow-logo.svg": ("egoflow-logo.svg", "image/svg+xml"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}


def create_static_router(static_root: Path) -> APIRouter:
    router = APIRouter()

    def asset(request: Request) -> Response:
        name, content_type = STATIC_FILES[request.url.path]
        return Response((static_root / name).read_bytes(), media_type=content_type)

    for path in STATIC_FILES:
        router.add_api_route(path, asset, methods=["GET"], include_in_schema=False)
    return router
