"""Business control policies for version-based tasks and caption batch tasks."""

from egoflow.core.task_lifecycle import ControlPolicy

CLEANING_CONTROLS = ControlPolicy(
    blocked_phases=frozenset({"preparing", "publishing"}), repeat="same"
)
HAND_CONTROLS = ControlPolicy(blocked_phases=frozenset({"publishing"}))
CAPTION_CONTROLS = ControlPolicy(terminate_paused=True, repeat="terminate_overrides")
