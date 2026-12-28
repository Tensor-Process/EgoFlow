"""Complete ready members without media I/O or model inference."""

from collections.abc import Iterable
from typing import Protocol
from uuid import uuid4

from egoflow.core.tasks import TaskRun
from egoflow.datasets.annotations.assembly import CaptionInput, Proposal, assemble


class CandidateStore(Protocol):
    def ready(self, run: TaskRun, item: str | None) -> Iterable[CaptionInput]: ...
    def save_result(self, run: TaskRun, sample: CaptionInput, proposal: Proposal) -> None: ...


def finalize(store: CandidateStore, run: TaskRun, item: str | None = None) -> None:
    for sample in store.ready(run, item):
        store.save_result(run, sample, assemble(sample, lambda: str(uuid4())))
