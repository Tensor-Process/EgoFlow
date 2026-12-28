"""Merge by action identity for logical samples and stream identity for recordings."""

from collections import deque
from dataclasses import dataclass, field, replace

from egoflow.datasets.versioning.contracts import Merge, Side

LAYERS = ("hand", "semantic", "calibration", "segments")


@dataclass(frozen=True)
class Sample:
    item_id: str = field(compare=False)
    hand: str | None
    semantic: str | None
    calibration: str | None
    name: str = field(default="", compare=False)
    segments: str | None = None
    # Only derived samples have a physical source distinct from their logical key.
    source_stream: str | None = None


Manifest = dict[str, Sample]


def ancestors(graph: dict[str, list[str]], start: str) -> dict[str, int]:
    distance = {start: 0}
    queue = deque([start])
    while queue:
        node = queue.popleft()
        for parent in graph.get(node, []):
            if parent not in distance:
                distance[parent] = distance[node] + 1
                queue.append(parent)
    return distance


def merge_base(graph: dict[str, list[str]], target: str, source: str) -> str:
    """Refuse ambiguous criss-cross histories instead of silently losing edits."""
    left, right = ancestors(graph, target), ancestors(graph, source)
    common = left.keys() & right.keys()
    best = common.difference(p for node in common for p in graph.get(node, []))
    if len(best) != 1:
        raise ValueError("无法确定唯一共同祖先，请选择明确的来源快照")
    return next(iter(best))


def changes(before: Sample | None, after: Sample | None) -> list[str]:
    if before is None:
        return ["added"] if after else []
    if after is None:
        return ["removed"]
    return [k for k in LAYERS if getattr(before, k) != getattr(after, k)]


@dataclass
class Result:
    samples: Manifest = field(default_factory=dict)
    conflicts: dict[str, str] = field(default_factory=dict)


def merge(
    base: Manifest,
    target: Manifest,
    source: Manifest,
    spec: Merge,
    choices: dict[str, Side],
    hand_cameras: dict[str, str],
) -> Result:
    result = Result()
    for stream in dict.fromkeys([*target, *source]):
        old, left, right = base.get(stream), target.get(stream), source.get(stream)

        def choose(layer: str, reason: str, key: str = stream) -> bool:
            identifier = f"{key}/{layer}"
            result.conflicts[identifier] = reason
            return choices.get(identifier) == "source"

        selected: Sample | None = left
        if spec.scope == "samples":
            include = {
                "union": True,
                "intersection": bool(left and right),
                "target_only": bool(left and not right),
                "source_only": bool(right and not left),
            }
            selected = (left or right) if include[str(spec.rule)] else None
        elif left is None or right is None:
            if spec.scope == "full":
                if not old:
                    selected = left or right
                elif old == (left or right):
                    selected = None
                elif choose("sample", "一侧删除了样本，另一侧修改了标注"):
                    selected = right
        else:
            layers = LAYERS if spec.scope == "full" else spec.layers
            updated = left
            for layer in layers:
                a, b, original = (
                    getattr(left, layer),
                    getattr(right, layer),
                    getattr(old, layer, None),
                )
                if a == b or b == original:
                    continue
                if a == original or choose(layer, "两侧修改了同一类型的标注"):
                    updated = replace(updated, **{layer: b})
            if updated.hand and hand_cameras[updated.hand] != updated.calibration:
                # A hand track is only valid with its own camera parameters.
                pair = right if choose("camera_pair", "骨骼与标定不兼容，请成对选择") else left
                updated = replace(updated, hand=pair.hand, calibration=pair.calibration)
            selected = updated
        if selected:
            result.samples[stream] = selected
    return result
