"""Resolve media outside the writer transaction; only publish a confirmed plan."""

from typing import Protocol

from egoflow.datasets.annotations.splitting import (
    ActionFilter,
    Plan,
    Result,
    Selection,
    Source,
    Split,
    plan_segments,
)
from egoflow.datasets.contracts import Asset
from egoflow.datasets.frame_clock import frame_clock
from egoflow.datasets.preview_contracts import GalleryError


class SplitStore(Protocol):
    def sources(self, dataset: str, snapshot: str) -> list[Source]: ...
    def video(self, stream: str) -> tuple[Asset, int | None, int]: ...
    def replay(self, dataset: str, command: Split) -> Result | None: ...
    def publish(
        self, dataset: str, command: Split, plan: Plan, sources: dict[str, Source]
    ) -> Result: ...


def _plan(store: SplitStore, dataset: str, selection: Selection) -> tuple[Plan, dict[str, Source]]:
    sources = store.sources(dataset, selection.snapshot_id)
    requested = set(selection.item_ids) if selection.item_ids is not None else None
    rules = ActionFilter.create(selection)
    times = {}
    for source in sources:
        if requested is not None and source.item_id not in requested:
            continue
        if rules.needs_clock(source):
            asset, count, track = store.video(source.stream)
            times[source.item_id] = frame_clock(asset, count, track)
    return plan_segments(sources, selection, times), {s.item_id: s for s in sources}


def preview(store: SplitStore, dataset: str, selection: Selection) -> Plan:
    return _plan(store, dataset, selection)[0]


def split(store: SplitStore, dataset: str, command: Split) -> Result:
    if prior := store.replay(dataset, command):
        return prior
    plan, sources = _plan(store, dataset, command.selection)
    if not plan.actions:
        raise ValueError("没有可拆分的动作，请检查筛选条件和视频帧范围")
    if plan.plan_id != command.plan_id:
        raise GalleryError("PLAN_CHANGED", "拆分预估已变化，请重新预览")
    return store.publish(dataset, command, plan, sources)
