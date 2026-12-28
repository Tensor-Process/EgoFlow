"""One release plan, distinct immutable choices of target, fields and media clock."""

from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Protocol

from egoflow.core.contracts import content_digest
from egoflow.datasets.annotations.exporting import Basis, TrainingPlan
from egoflow.datasets.exports.contracts import (
    Descriptor,
    Issue,
    PreviewV2,
    Resolved,
    SpecV2,
    Target,
)

RULES = "episode-group-v1/selection-2"


@dataclass(frozen=True)
class Plan:
    basis: Basis
    dataset: TrainingPlan
    spec: SpecV2
    report: PreviewV2
    implementation: str


class Adapter(Protocol):
    implementation: str
    standalone: bool
    descriptor: Descriptor

    def describe(self) -> Descriptor: ...
    def inspect(self, dataset: TrainingPlan, spec: SpecV2) -> tuple[Resolved, list[Issue]]: ...
    def write(self, plan: Plan, path: Path) -> None:
        """Write the staged ZIP and validate it before returning."""
        ...


class Registry:
    def __init__(self, adapters: Iterable[Adapter]) -> None:
        self.items: dict[Target, Adapter] = {}
        for adapter in adapters:
            key = adapter.descriptor.target
            if key in self.items:
                raise ValueError(f"重复的导出格式 {key}")
            self.items[key] = adapter

    def describe(self) -> list[Descriptor]:
        return [adapter.describe() for adapter in self.items.values()]

    def resolve(self, spec: SpecV2) -> Adapter:
        adapter = self.items.get(spec.target)
        if not adapter:
            raise ValueError("不支持的导出格式或版本")
        description = adapter.describe()
        if description.unavailable:
            raise ValueError(description.unavailable)
        required = description.required
        if spec.unit == "segment":
            required += description.segment_required
        if any(not getattr(spec.content, key) for key in required):
            raise ValueError("请保留当前格式及样本粒度的必选内容")
        return adapter


def plan_target(adapter: Adapter, basis: Basis, dataset: TrainingPlan, spec: SpecV2) -> Plan:
    estimate = dataset.estimate
    resolved, issues = adapter.inspect(dataset, spec)
    if (resolved.train, resolved.evaluation) != (estimate.train, estimate.evaluation):
        raise ValueError("目标适配器更改了样本划分")
    affected = {issue.episode_id for issue in issues}
    if spec.unit == "segment" and not basis.child and estimate.missing:
        present = {r.member.source.item_id for r in dataset.rows}
        for m in basis.selected:
            if m.source.item_id not in present and m.episode_id not in affected:
                issues.append(
                    Issue(
                        code="MISSING_ACTION",
                        episode_id=m.episode_id,
                        name=m.source.name,
                        detail="任务缺少可用动作",
                    )
                )
                affected.add(m.episode_id)
    keep = {m.lineage.root.item for m in basis.selected if m.episode_id not in affected}
    retained = [item for root, item in basis.source_items if root in keep] if issues else []
    blocked = estimate.blocked
    if issues:
        blocked = f"{len(affected)} 个任务不符合导出要求"
    digest = content_digest(
        [
            RULES,
            estimate.plan_id,
            spec.model_dump(mode="json"),
            adapter.implementation,
            resolved.model_dump(mode="json"),
            [
                [
                    asset.sha256 if asset else None
                    for asset in (
                        m.media.hands if spec.content.hands else None,
                        m.media.auxiliary if spec.content.camera else None,
                        m.media.original_hdf5 if spec.content.hands else None,
                        *(
                            (m.media.prediction.normalized, m.media.prediction.raw)
                            if spec.content.hands and m.media.prediction
                            else ()
                        ),
                    )
                ]
                for m in basis.selected
            ],
            [issue.model_dump(mode="json") for issue in issues],
        ]
    )
    report = PreviewV2(
        **(estimate.model_dump() | {"plan_id": digest, "blocked": blocked}),
        resolved=resolved,
        issues=issues,
        retained_ids=retained,
    )
    return Plan(basis, replace(dataset, estimate=report), spec, report, adapter.implementation)
