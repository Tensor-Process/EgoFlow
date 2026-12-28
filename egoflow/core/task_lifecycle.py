"""Pure lifecycle decisions shared by task commands and task projections."""

from dataclasses import dataclass
from typing import Literal

from egoflow.core.tasks import TaskAction, TaskControlAction, TaskStatus


@dataclass(frozen=True)
class TaskState:
    status: TaskStatus
    phase: str | None
    requested_action: TaskControlAction | None


@dataclass(frozen=True)
class ControlPolicy:
    blocked_phases: frozenset[str] = frozenset()
    terminate_paused: bool = False
    repeat: Literal["reject", "same", "terminate_overrides"] = "reject"

    def decide(
        self, state: TaskState, action: TaskControlAction
    ) -> Literal["request", "unchanged", "terminate_paused", "reject"]:
        if state.status == "paused" and action == "terminate" and self.terminate_paused:
            return "terminate_paused"
        if state.status != "running" or state.phase in self.blocked_phases:
            return "reject"
        if state.requested_action is None:
            return "request"
        if self.repeat == "same" and state.requested_action == action:
            return "request"
        if self.repeat == "terminate_overrides":
            return "request" if action == "terminate" else "unchanged"
        return "reject"

    def available_actions(self, state: TaskState) -> list[TaskAction]:
        actions: list[TaskAction] = ["details"]
        if state.status == "paused":
            actions.append("resume")
            if self.terminate_paused:
                actions.append("terminate")
        elif state.requested_action is None:
            for action in ("pause", "terminate"):
                if self.decide(state, action) == "request":
                    actions.append(action)
        return actions


def decide_settlement(
    *,
    requested_action: TaskControlAction | None,
    has_remaining_work: bool,
    error_code: str | None,
) -> Literal["paused", "completed", "terminated"]:
    if requested_action == "terminate":
        return "terminated"
    if requested_action == "pause" or error_code or has_remaining_work:
        return "paused"
    return "completed"


def parse_control_action(value: str) -> TaskControlAction:
    if value == "pause":
        return "pause"
    if value == "terminate":
        return "terminate"
    raise ValueError("invalid task control action")
