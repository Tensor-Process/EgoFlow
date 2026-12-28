"""Keep the existing Native ZIP layout and encoding implementation."""

from pathlib import Path

from egoflow.application.annotations.archive import build
from egoflow.application.exports.planning import Plan
from egoflow.datasets.annotations.exporting import VERSION, TrainingPlan
from egoflow.datasets.exports.contracts import Descriptor, Issue, Resolved, SpecV2, Target
from egoflow.infrastructure.exports.common import Format


class Native(Format):
    implementation = "native/1"
    descriptor = Descriptor(
        target=Target(id="native", version=VERSION),
        label="EgoFlow Native",
        files="JSONL + NPZ",
        video="本机视频引用",
        required=("video",),
        segment_required=("semantics",),
        locations={
            "video": "records.jsonl 中的本机路径，需要可访问源视频",
            "hands": "frames/*.npz",
            "semantics": "records.jsonl",
            "camera": "records.jsonl 和 frames/*.npz",
        },
        paths=("manifest.json", "records.jsonl", "frames/00000000.npz"),
    )

    def inspect(self, dataset: TrainingPlan, spec: SpecV2) -> tuple[Resolved, list[Issue]]:
        e = dataset.estimate
        return Resolved(train=e.train, evaluation=e.evaluation), []

    def write(self, plan: Plan, path: Path) -> None:
        build(
            path,
            plan.basis,
            plan.dataset,
            plan.spec.source_spec(standalone=self.standalone),
            content=plan.spec.content,
        )
