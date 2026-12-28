"""SemanticCaptionTaskRepository queries operations; transaction boundaries are owned here."""

import json
from typing import Any, cast

from sqlalchemy import Connection, Engine, text

from egoflow.core.errors import JobError
from egoflow.datasets.contracts import Asset
from egoflow.datasets.task_views import (
    CaptionClip,
    CaptionResults,
    CaptionTaskResult,
    CaptionVersionOption,
    CaptionWindowResult,
    ItemPage,
)
from egoflow.persistence import caption_versions
from egoflow.persistence.annotations.storage import resolve_scope
from egoflow.persistence.cleaning_tasks.queries import options as cleaning_options


def input_members(engine: Engine, version_id: str, *, scoped: bool) -> list[dict[str, Any]]:
    with engine.connect() as connection:
        members = caption_versions.version_inputs(connection, version_id)
        if scoped:
            for member in members:
                member["scope"] = resolve_scope(connection, member["id"]).model_dump(mode="json")
        return members


def version_options(engine: Engine) -> list[CaptionVersionOption]:
    versions = cleaning_options(engine)
    # options() already returns all versions from one read snapshot.
    next_version: dict[str, int] = {}
    for version in versions:
        dataset = version["dataset_id"]
        next_version[dataset] = max(next_version.get(dataset, 0), version["version_no"] + 1)
    return [
        {**version, "next_version_no": next_version[version["dataset_id"]]} for version in versions
    ]


def get(engine: Engine, identifier: str) -> CaptionTaskResult:
    with engine.connect() as c:
        return _get(c, identifier)


def _get(c: Connection, identifier: str) -> CaptionTaskResult:
    row = (
        c.execute(text("SELECT * FROM semantic_caption_tasks WHERE id=:id"), {"id": identifier})
        .mappings()
        .first()
    )
    if row is None:
        raise JobError("JOB_NOT_FOUND", "caption task not found")
    result = dict(row)
    result["definition"] = json.loads(result.pop("definition_json"))
    counts = {s: 0 for s in ("pending", "running", "succeeded", "failed")}
    counts.update(
        {
            str(s): int(str(n))
            for s, n in c.execute(
                text("""SELECT status,count(*) FROM semantic_caption_windows
                        WHERE task_id=:id GROUP BY status"""),
                {"id": identifier},
            )
        }
    )
    result["counts"] = counts
    result["progress"] = counts["succeeded"] / result["total"]
    result["result_kind"] = "semantic_candidates"
    caption_versions.decorate(c, result)
    return cast(CaptionTaskResult, result)


def page(engine: Engine, page: int, page_size: int) -> ItemPage[CaptionTaskResult]:
    if page < 1 or not 1 <= page_size <= 100:
        raise ValueError("invalid pagination")
    with engine.connect() as c:
        ids: list[str] = list(
            c.execute(
                text("""SELECT id FROM semantic_caption_tasks
                        ORDER BY created_at DESC,id LIMIT :limit OFFSET :offset"""),
                dict(limit=page_size, offset=(page - 1) * page_size),
            ).scalars()
        )
        total: int = c.execute(text("SELECT count(*) FROM semantic_caption_tasks")).scalar_one()
        return dict(items=[_get(c, i) for i in ids], total=total, page=page, page_size=page_size)


def active(engine: Engine) -> CaptionTaskResult | None:
    with engine.connect() as c:
        identifier = c.execute(
            text("SELECT id FROM semantic_caption_tasks WHERE status='running'")
        ).scalar_one_or_none()
        return _get(c, identifier) if identifier else None


def clips(engine: Engine, task: str, page: int = 1, page_size: int = 12) -> ItemPage[CaptionClip]:
    with engine.connect() as c:
        _get(c, task)
        return caption_versions.clip_page(c, task, page, page_size)


def clip_asset(engine: Engine, task: str, clip: str, thumbnail: bool = False) -> Asset:
    from egoflow.persistence.annotation_assets import get_asset

    with engine.connect() as c:
        row = (
            c.execute(
                text("""SELECT sc.video_asset_id,p.base_thumbnail_id,
            tr.thumbnail_asset_id FROM semantic_caption_clips sc
            LEFT JOIN video_preview_bindings p ON p.video_stream_id=sc.video_stream_id
            LEFT JOIN video_thumbnail_renders tr ON tr.id=p.base_thumbnail_id
            WHERE sc.task_id=:task AND sc.id=:clip"""),
                dict(task=task, clip=clip),
            )
            .mappings()
            .first()
        )
        if not row:
            raise JobError("JOB_NOT_FOUND", "clip not found")
        return get_asset(c, row["thumbnail_asset_id"] if thumbnail else row["video_asset_id"])


def results(engine: Engine, task: str, offset: int = 0, limit: int = 100) -> CaptionResults:
    if offset < 0 or not 1 <= limit <= 100:
        raise ValueError("invalid result pagination")
    with engine.connect() as c:
        _get(c, task)
        rows = c.execute(
            text("""SELECT w.*,n.result_json,n.generation_id FROM semantic_caption_windows w
            LEFT JOIN caption_normalizations n ON n.id=w.normalization_id
            WHERE w.task_id=:task ORDER BY w.position LIMIT :limit OFFSET :offset"""),
            dict(task=task, limit=limit, offset=offset),
        ).mappings()
        items: list[CaptionWindowResult] = []
        for row in rows:
            item = dict(row)
            item.pop("input_item_id")
            for key in ("input_json", "source_json", "result_json"):
                item[key.removesuffix("_json")] = json.loads(item.pop(key) or "null")
            items.append(cast(CaptionWindowResult, item))
    return dict(
        items=items,
        offset=offset,
        limit=limit,
        result_kind="semantic_candidates",
        time_axis="video_first_valid_pts",
        recording_time_mapping="not_applied",
        cross_window_merge="not_applied",
    )
