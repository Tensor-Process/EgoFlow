"""Validated media windows and a shared external bundle. No access to catalog state."""

import hashlib
import json
from collections import Counter
from collections.abc import Iterator, Sequence
from contextlib import ExitStack
from importlib.util import find_spec
from pathlib import Path
from typing import Any
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from egoflow.application.annotations.video import Decoder, encode, open_decoder
from egoflow.application.exports.planning import RULES, Plan
from egoflow.connectors.errors import optional_module
from egoflow.datasets.annotations.exporting import Media, Row, TrainingPlan
from egoflow.datasets.exports.contracts import Descriptor, Issue, Resolved, SpecV2


def task(row: Row) -> str:
    value = row.action.description if row.action else row.member.lineage.root.instruction
    return (value or "").strip()


def grid(clock: Sequence[int], decoder: Decoder) -> tuple[int, int, int]:
    if len(clock) < 2:
        raise ValueError("源视频过短，无法确定帧率")
    fps = round((len(clock) - 1) * 1_000_000 / (clock[-1] - clock[0]))
    if fps < 1 or any(abs(t - clock[0] - i * 1_000_000 / fps) > 1000 for i, t in enumerate(clock)):
        raise ValueError("源时间戳不符合统一整数帧率，无法逐帧对齐")
    return fps, decoder.stream.width, decoder.stream.height


def dump(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False), encoding="utf-8")


def windows(plan: Plan) -> Iterator[tuple[int, Row, Decoder]]:
    last = None
    decoder = None
    with ExitStack() as stack:
        for i, row in enumerate(plan.dataset.rows):
            media = row.member.media
            if media != last:
                stack.close()
                decoder = stack.enter_context(open_decoder(media))
                last = media
            assert decoder
            yield i, row, decoder


def video(path: Path, plan: Plan, row: Row, decoder: Decoder) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w+b") as output:
        encode(
            decoder,
            row,
            plan.dataset.times[row.member.source.stream],
            output,
            fps=plan.report.resolved.fps,
        )


class Format:
    standalone = False
    descriptor: Descriptor
    implementation: str
    packages: tuple[str, ...] = ("numpy", "av")

    def describe(self) -> Descriptor:
        missing = [p for p in self.packages if find_spec(p) is None]
        if missing:
            return self.descriptor.model_copy(
                update={"unavailable": "缺少依赖 " + ", ".join(missing)}
            )
        return self.descriptor


class External(Format):
    standalone = True
    uniform = True
    mapping: dict[str, str] = {}

    def check(self, media: Media, times: Sequence[int], spec: SpecV2, fps: int) -> None:
        raise NotImplementedError

    def inspect(self, dataset: TrainingPlan, spec: SpecV2) -> tuple[Resolved, list[Issue]]:
        issues: dict[str, Issue] = {}
        shape = None
        seen: set[tuple[str, str | None, str | None, str | None]] = set()
        for row in dataset.rows:
            m = row.member
            if m.episode_id in issues:
                continue
            try:
                if not task(row):
                    raise ValueError("缺少任务指令或动作文本")
                k = (m.source.stream, m.source.hand, m.source.auxiliary, m.source.calibration)
                if k in seen:
                    continue
                times = dataset.times[m.source.stream]
                with open_decoder(m.media) as decoder:
                    current = grid(times, decoder)
                fps, width, height = current
                if spec.content.camera:
                    cam = m.media.camera
                    if not cam or not m.media.auxiliary:
                        raise ValueError("缺少相机内参或逐帧位姿")
                    if cam.model != "PINHOLE" or (cam.image_width, cam.image_height) != (
                        width,
                        height,
                    ):
                        raise ValueError("相机模型或标定尺寸与目标不匹配")
                self.check(m.media, times, spec, fps)
                if self.uniform and shape and shape != current:
                    raise ValueError("帧率或分辨率与其他任务不一致")
                shape = current
                seen.add(k)
            except (ValueError, OSError) as exc:
                issues[m.episode_id] = Issue(
                    code="INCOMPATIBLE_SOURCE",
                    episode_id=m.episode_id,
                    name=m.source.name,
                    detail=str(exc),
                )
        e = dataset.estimate
        return Resolved(
            train=e.train,
            evaluation=e.evaluation,
            fps=shape[0] if shape else None,
            width=shape[1] if shape and self.uniform else None,
            height=shape[2] if shape and self.uniform else None,
        ), list(issues.values())

    def write_dataset(self, plan: Plan, root: Path) -> list[dict[str, Any]]:
        """Return a target locator per row, after target-specific readback."""
        raise NotImplementedError

    def write(self, plan: Plan, path: Path) -> None:
        base = path.parent / "bundle"
        metadata = base / "egoflow"
        frames = metadata / "frames"
        frames.mkdir(parents=True)
        locations = self.write_dataset(plan, base / "dataset")
        np = optional_module("numpy", "video")
        totals = Counter(r.member.episode_id for r in plan.dataset.rows)
        with (metadata / "records.jsonl").open("w", encoding="utf-8") as out:
            for i, (row, loc) in enumerate(zip(plan.dataset.rows, locations, strict=True)):
                m = row.member
                src = m.source
                name = f"{i:08d}"
                pts = np.asarray(
                    plan.dataset.times[src.stream][row.first : row.stop], dtype=np.int64
                )
                np.savez_compressed(
                    frames / f"{name}.npz",
                    source_timestamp_us=pts,
                    source_frame_index=np.arange(row.first, row.stop, dtype=np.int64),
                )
                episode_range = [0, src.duration]
                if action := row.action:
                    segment = next(s for s in src.segments if s.revision_id == action.revision_id)
                    interval = m.episode_range(segment)
                    episode_range = [interval.start_us, interval.end_us]
                record = dict(
                    record_id=name,
                    episode_id=m.episode_id,
                    item_id=src.item_id,
                    split=row.partition,
                    sampling_weight=1 / totals[m.episode_id],
                    target=loc,
                    source_video_sha256=m.media.video.sha256,
                    source_track=m.media.track,
                    episode_range_us=episode_range,
                    source_offset_us=src.offset,
                    source_hdf5_sha256=m.media.original_hdf5.sha256
                    if plan.spec.content.hands and m.media.original_hdf5
                    else None,
                    source_range_us=[row.start, row.end],
                    source_frame_range=[row.first, row.stop],
                    episode_snapshot_id=m.lineage.root.snapshot,
                    task_revision_id=m.lineage.root.instruction_id,
                    hand_id=src.hand if plan.spec.content.hands else None,
                    calibration_id=src.calibration if plan.spec.content.camera else None,
                    task=task(row),
                    frame_data=f"frames/{name}.npz",
                    segments=[
                        dict(
                            id=s.segment_id,
                            revision=s.revision_id,
                            action=s.description,
                            start_us=s.start_us,
                            end_us=s.end_us,
                            track=s.track,
                        )
                        for s in src.segments
                        if not row.action or s.revision_id == row.action.revision_id
                    ],
                )
                out.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")
        checksums = {}
        with ZipFile(path, "w", allowZip64=True) as archive:
            for file in sorted(base.rglob("*")):
                if not file.is_file():
                    continue
                key = file.relative_to(base).as_posix()
                with file.open("rb") as handle:
                    checksums[key] = hashlib.file_digest(handle, "sha256").hexdigest()
                archive.write(
                    file,
                    key,
                    compress_type=ZIP_DEFLATED
                    if file.suffix in (".json", ".jsonl")
                    else ZIP_STORED,
                )
            manifest = metadata / "manifest.json"
            dump(
                manifest,
                dict(
                    selection=plan.spec.model_dump(mode="json"),
                    implementation=plan.implementation,
                    rules_version=RULES,
                    release_snapshot_id=plan.basis.release_snapshot,
                    mapping={
                        k: v
                        for k, v in self.mapping.items()
                        if k not in ("hands", "camera") or getattr(plan.spec.content, k)
                    },
                    frame_range="Source frames [first, stop), timestamps in microseconds",
                    summary=plan.report.model_dump(mode="json"),
                    checksums_sha256=checksums,
                ),
            )
            archive.write(manifest, "egoflow/manifest.json")
        with ZipFile(path) as check:
            if check.testzip() or len(check.namelist()) != len(checksums) + 1:
                raise ValueError("导出文件完整性校验失败")
