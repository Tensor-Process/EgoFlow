"""Freeze caption inputs and compute window identities before task admission."""

from collections.abc import Iterator
from contextlib import closing
from typing import Any

from egoflow.application.semantic_caption.windows import overview_sampling, plan_windows
from egoflow.connectors.storage.local import local_path
from egoflow.core.captioning import (
    CaptionRequest,
    CaptionSampling,
    CaptionTask,
    CaptionWorkerConfig,
)
from egoflow.core.contracts import content_digest
from egoflow.core.errors import JobError
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.datasets.annotations.assembly import POLICY
from egoflow.datasets.cleaned import CleanedBatchReader
from egoflow.datasets.semantic_caption_task_contracts import SemanticCaptionTaskCreate
from egoflow.persistence.semantic_caption_tasks import SemanticCaptionTaskRepository


def _inferences(
    request: SemanticCaptionTaskCreate, duration: int, *, whole_video: bool
) -> Iterator[tuple[int, int, CaptionTask, CaptionSampling]]:
    if whole_video and request.layers == ("semantic",):
        yield 0, duration, "overview", overview_sampling(duration, request.sampling)
        return
    spans = plan_windows(duration, request.sampling, request.overlap_us)
    task = request.task
    if whole_video:
        # Only a window covering the entire episode can supply a task instruction.
        task = "full" if "semantic" in request.layers and len(spans) == 1 else "segments"
    for start, end in spans:
        yield start, end, task, request.sampling
    if whole_video and "semantic" in request.layers and len(spans) > 1:
        yield 0, duration, "overview", overview_sampling(duration, request.sampling)


def prepare_plan(
    settings: LocalStorageConfig,
    repository: SemanticCaptionTaskRepository,
    request: SemanticCaptionTaskCreate,
    profile: CaptionWorkerConfig,
    identifier: str,
    *,
    original_planner: bool = False,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    definition = request.model_dump(
        mode="json", exclude={"target"} if request.target is None else None
    ) | {"profile": profile.identity}
    whole_video = request.result_mode == "annotations" and not original_planner
    if request.result_mode == "annotations":
        definition["assembly_policy"] = POLICY
    else:
        # Preserve pre-migration task fingerprints.
        definition.pop("result_mode")
        definition.pop("layers")
    if (
        request.sampling.max_frames > profile.limits.max_frames
        or request.sampling.target_fps > profile.limits.max_fps
        or request.generation.max_new_tokens > profile.limits.max_new_tokens
    ):
        raise JobError("REQUEST_TOO_LARGE", "request exceeds deployment profile")
    windows: list[dict[str, Any]] = []
    if request.input_version_id:
        members = repository.input_members(
            str(request.input_version_id), scoped=request.result_mode == "annotations"
        )
    else:
        assert request.batch_id is not None
        with closing(CleanedBatchReader(settings)) as reader:
            refs = []
            if request.item_ids:
                refs = [
                    reader.repository.accepted_item(str(request.batch_id), str(item))
                    for item in request.item_ids
                ]
            else:
                cursor = -1
                while len(refs) < request.limit:
                    page = reader.list_items(
                        request.batch_id,
                        after_position=cursor,
                        limit=min(1000, request.limit - len(refs)),
                    )
                    refs.extend(page.items)
                    if page.next_after_position is None:
                        break
                    cursor = page.next_after_position
            members = [ref.model_dump(mode="json") for ref in refs]
    for ref in members:
        if not ref["duration_us"]:
            raise JobError("INVALID_TIMELINE", "source duration is unavailable")
        asset = ref["video_asset"]
        scope = ref.get("scope")
        offset = scope["start_us"] if scope else 0
        duration = scope["end_us"] - offset if scope else ref["duration_us"]
        for start, end, task, sampling in _inferences(request, duration, whole_video=whole_video):
            item = CaptionRequest(
                task_id=identifier,
                run_id="unassigned",
                video_path=local_path(asset["uri"]),
                video_sha256=asset["sha256"],
                video_size_bytes=asset["size_bytes"],
                range_start_us=offset + start,
                range_end_us=offset + end,
                task=task,
                language=request.language,
                sampling=sampling,
                generation=request.generation,
            )
            windows.append({"input": item.model_dump(mode="json"), "source": ref})
            if len(windows) > 100000:
                raise JobError("JOB_TOO_LARGE", "maximum 100,000 windows")
    if not windows:
        raise JobError("NO_ACCEPTED_ITEMS", "no accepted videos selected")
    definition["planner_version"] = "caption.windows/3" if whole_video else "caption.windows/1"
    definition["window_plan_sha256"] = content_digest(
        [
            {
                "item_id": window["source"].get("input_item_id", window["source"].get("item_id")),
                "input": CaptionRequest.model_validate(window["input"]).content_identity,
            }
            for window in windows
        ]
    )

    return definition, windows
