"""Commands shared by HTTP, task admission and dataset history."""

from typing import Annotated, Literal, Self

from pydantic import Field, StringConstraints, model_validator

from egoflow.core.contracts import Contract, NonEmpty

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Message = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)]
Scope = Literal["annotations", "samples", "full"]
Layer = Literal["hand", "semantic", "calibration", "segments"]
SetRule = Literal["union", "intersection", "target_only", "source_only"]
Side = Literal["target", "source"]


class Target(Contract):
    branch_id: NonEmpty
    snapshot_id: NonEmpty
    revision: int = Field(ge=0, strict=True)


class TaskHistory(Contract):
    """Task input and outcome, independent of the current branch head."""

    dataset_name: str
    branch_id: str
    branch_name: str
    input_id: str
    input_no: int
    result_id: str | None
    result_no: int | None
    state: Literal["pending", "committed", "unchanged", "detached"]


class BranchCreate(Contract):
    name: Name
    snapshot_id: NonEmpty


class BranchUpdate(Target):
    name: Name | None = None
    archived: bool | None = None


class Release(BranchCreate):
    message: str = Field(default="", max_length=512)


class Commit(Target):
    message: Message
    request_id: Name


class Restore(Commit):
    from_snapshot_id: NonEmpty


class Edits(Commit):
    descriptions: dict[
        NonEmpty,
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8192)],
    ] = Field(min_length=1, max_length=1000)


class Merge(Target):
    source_id: NonEmpty
    scope: Scope
    layers: list[Layer] = Field(default_factory=list)
    rule: SetRule | None = None
    request_id: Name

    @model_validator(mode="after")
    def check_scope(self) -> Self:
        if self.source_id == self.snapshot_id:
            raise ValueError("请选择不同的快照")
        if bool(self.layers) != (self.scope == "annotations"):
            raise ValueError("仅合并标注时请指定标注类型")
        if (self.rule is not None) != (self.scope == "samples"):
            raise ValueError("仅合并样本时请指定集合规则")
        return self


class Resolutions(Contract):
    choices: dict[str, Side]
    revision: int = Field(ge=0)


class Confirm(Contract):
    message: Message
    revision: int = Field(ge=0)
