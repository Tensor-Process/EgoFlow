"""Reproducible archive layout and bounded video encoding for training exports."""

import csv
import hashlib
import io
import json
from collections import Counter
from collections.abc import Sequence
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryFile
from typing import Any
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from egoflow.application.annotations.video import encode, open_decoder
from egoflow.connectors.errors import optional_module
from egoflow.datasets.annotations.exporting import VERSION, Basis, ExportSpec, Row, TrainingPlan
from egoflow.datasets.annotations.layers import SENSORS, STATIC
from egoflow.datasets.exports.contracts import Content
from egoflow.datasets.frame_layers import read_layers


def _json(value: Any) -> str:
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )


def _csv(records: list[dict[str, Any]]) -> bytes:
    output = io.StringIO(newline="")
    keys = list(dict.fromkeys(k for r in records for k in r))
    writer = csv.DictWriter(output, fieldnames=keys)
    writer.writeheader()
    for row in records:
        writer.writerow(
            {k: _json(v) if isinstance(v, (list, dict, bool)) else v for k, v in row.items()}
        )
    return output.getvalue().encode("utf-8")


def _frames(row: Row, times: Sequence[int], arrays: dict[str, Any], spec: ExportSpec) -> bytes:
    np = optional_module("numpy", "video")
    block = slice(row.first, row.stop)
    pts = np.asarray(times[block], dtype=np.int64)
    fields = {
        k: v if k in STATIC else v[block]
        for k, v in arrays.items()
        if (spec.sensors if k in SENSORS else spec.hands) and k != "intrinsic"
    }
    fields.update(
        frame_index=np.arange(len(pts), dtype=np.int64),
        source_frame_index=np.arange(row.first, row.stop, dtype=np.int64),
        source_timestamp_us=pts,
        timestamp_us=pts - row.origin,
        end_us=np.int64(row.duration),
    )
    if spec.mask:
        mask = np.zeros(len(pts), dtype=bool)
        for a in row.matched:
            mask[a.first_frame - row.first : a.stop_frame - row.first] = True
        fields["supervision_mask"] = mask
    data = io.BytesIO()
    np.savez_compressed(data, **fields)
    return data.getvalue()


def _record(row: Row, spec: ExportSpec, key: str, weight: float) -> dict[str, Any]:
    m = row.member
    source, media, root = m.source, m.media, m.lineage.root
    record: dict[str, Any] = dict(
        record_id=key,
        unit=spec.unit,
        episode_id=m.episode_id,
        episode_revision_id=root.snapshot,
        episode_item_id=root.item,
        item_id=source.item_id,
        stream_id=source.stream,
        segment_set_revision_id=source.set_id,
        split=row.partition,
        sampling_weight=weight,
        duration_us=row.duration,
        source_range_us=[row.start, row.end],
        local_range_us=[0, row.duration],
        source_frame_range=[row.first, row.stop],
        first_pts_us=row.origin,
        frame_count=row.stop - row.first,
        frame_data=f"frames/{key}.npz",
        video_sha256=media.video.sha256,
        source_video_asset_id=str(media.video.id),
        source_track=media.track,
        video=f"video/{key}.mp4" if spec.media == "mp4" else str(media.video.uri),
        task_revision_id=root.instruction_id,
    )
    if spec.hands:
        record.update(hand_id=source.hand, hand_sha256=media.hands.sha256 if media.hands else None)
    if spec.sensors:
        record.update(
            sensor_asset_id=source.auxiliary,
            sensor_sha256=media.auxiliary.sha256 if media.auxiliary else None,
        )
    if spec.calibration:
        record.update(
            calibration_id=source.calibration,
            camera=media.camera.model_dump(mode="json") if media.camera else None,
        )
    if a := row.action:
        seg = next(s for s in source.segments if s.revision_id == a.revision_id)
        terminal = None if m.lineage.clip_range else seg.end_us == source.duration
        interval = m.episode_range(seg)
        record.update(
            action_id=m.action_id,
            segment_id=a.segment_id,
            segment_revision_id=a.revision_id,
            action_label_id=m.action_label_id,
            action=a.description,
            action_result=None,
            track=a.track,
            review_state=seg.review_state,
            episode_range_us=[interval.start_us, interval.end_us],
            episode_terminal=terminal,
            truncated=None if terminal is None else not terminal,
        )
        if spec.context:
            record["task_context"] = {"instruction": root.instruction}
    else:
        record.update(
            task_instruction=root.instruction,
            task_result=None,
            timeline_status=source.timeline_status,
            segments=[
                dict(
                    id=s.segment_id,
                    revision=s.revision_id,
                    track=s.track,
                    start_us=s.start_us,
                    end_us=s.end_us,
                    action=s.description,
                    review_state=s.review_state,
                )
                for s in source.segments
            ],
        )
    return record


def build(
    path: Path,
    basis: Basis,
    plan: TrainingPlan,
    spec: ExportSpec,
    *,
    content: Content | None = None,
) -> None:
    files: dict[str, str] = {}
    records = []
    totals = Counter(r.member.episode_id for r in plan.rows)
    last = None
    layers: dict[str, Any] = {}
    decoder = None
    with ZipFile(path, "w", allowZip64=True) as archive, ExitStack() as source:

        def write(name: str, data: bytes) -> None:
            files[name] = hashlib.sha256(data).hexdigest()
            archive.writestr(
                ZipInfo(name),
                data,
                compress_type=ZIP_DEFLATED if name.endswith((".csv", ".json", ".jsonl")) else 0,
            )

        for index, row in enumerate(plan.rows):
            key = f"{index:08d}"
            media = row.member.media
            times = plan.times[row.member.source.stream]
            if media != last:
                source.close()
                if spec.media == "mp4":
                    decoder = source.enter_context(open_decoder(media))
                layers = read_layers(
                    media.hands if spec.hands else None,
                    media.auxiliary if spec.sensors else None,
                    times,
                )
                # V1 grouped confidence with the independent sensor layer. V2 camera
                # selection alone must not expose per-joint confidence columns.
                if content and not content.hands:
                    layers.pop("confidences", None)
                    layers.pop("confidence_names", None)
                last = media
            weight = 1 / totals[row.member.episode_id] if spec.sampling == "episode" else 1.0
            record = _record(row, spec, key, weight)
            if content and not content.semantics:
                record.update(task_instruction=None, segments=[])
            write(record["frame_data"], _frames(row, times, layers, spec))
            if decoder is not None:
                with TemporaryFile(dir=path.parent) as video:
                    encode(decoder, row, times, video)
                    digest = hashlib.sha256()
                    with archive.open(ZipInfo(record["video"]), "w", force_zip64=True) as dest:
                        while chunk := video.read(1024 * 1024):
                            digest.update(chunk)
                            dest.write(chunk)
                    files[record["video"]] = digest.hexdigest()
            records.append(record)
        if spec.format == "csv":
            if spec.unit == "episode":
                segments = [
                    {"record_id": r["record_id"], **s} for r in records for s in r.pop("segments")
                ]
                write(
                    "segments.csv",
                    _csv(segments)
                    if segments
                    else b"record_id,id,revision,track,start_us,end_us,action,review_state\r\n",
                )
            write("records.csv", _csv(records))
        else:
            write("records.jsonl", "".join(_json(r) + "\n" for r in records).encode())
        manifest: dict[str, Any] = dict(
            version=VERSION,
            release_snapshot_id=basis.release_snapshot,
            selection=spec.model_dump(mode="json"),
            summary=plan.estimate.model_dump(mode="json"),
            mapping="source PTS in microseconds, [first,stop), local zero at first included frame",
            split_rule="SHA256 of canonical [episode-group-v1, episode_id], first 48 bits mod 100",
            checksums_sha256=files.copy(),
        )
        if content and not content.semantics:
            manifest["semantics"] = False
        write("manifest.json", _json(manifest).encode())
    with ZipFile(path) as completed:
        if completed.testzip() or set(completed.namelist()) != set(files):
            raise ValueError("导出文件完整性校验失败")
