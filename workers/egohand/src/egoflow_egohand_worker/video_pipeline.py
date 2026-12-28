"""Two-pass bounded decoding, with full-clip tracking and pose smoothing."""

import json
import time

from .artifacts import write_json
from .logging_utils import job_logger


class Cancelled(RuntimeError):
    pass


def check_cancel(cancel):
    if cancel.is_set():
        raise Cancelled("Cancelled at a safe inference boundary")


def run_video(engine, request, directory, progress, cancel):
    import numpy as np
    import torch

    from inference.camera.intrinsics import resolve_K
    from inference.hand_detector_2d.rtdetr.detector import boxes_from_tracks
    from inference.pipeline.results_io import save_hand_results_clip
    from inference.video_io import get_video_meta, read_video_frames_batched

    start = time.monotonic()
    cfg = engine.config
    video = directory / "video.mp4"
    calibration = json.loads((directory / "intrinsics.json").read_text())
    metadata = get_video_meta(str(video))
    width, height, count = metadata["width"], metadata["height"], metadata["num_frames"]
    if width <= 0 or height <= 0 or count <= 0:
        raise ValueError("INVALID_VIDEO: no readable frames")
    total = min(count, request.max_frames) if request.max_frames else count
    if total > cfg.max_video_frames:
        raise ValueError(f"VIDEO_TOO_LONG: {total} > {cfg.max_video_frames}")
    camera, _ = resolve_K(width, height, calibration, perspective_cropping=True)
    fps = metadata["fps"]
    log = job_logger(__name__, request)
    log.info(
        "event=video_validated width=%s height=%s frames=%s source_frames=%s fps=%.3f",
        width,
        height,
        total,
        count,
        fps,
    )
    times, ids, detections = {}, [], []
    torch.cuda.reset_peak_memory_stats(cfg.device)

    for batch in read_video_frames_batched(str(video), cfg.decode_batch_frames, total):
        check_cancel(cancel)
        new_ids = [f"{i:06d}" for i, _ in batch]
        detections.extend(engine.detector.detect_frames([frame for _, frame in batch]))
        ids.extend(new_ids)
        times.update({fid: int(fid) / fps for fid in new_ids})
        progress("detecting", len(ids), total)
    if len(ids) != total:
        raise ValueError(f"VIDEO_DECODE_INCOMPLETE: expected {total}, got {len(ids)}")
    check_cancel(cancel)
    boxes, tracking = boxes_from_tracks(
        ids,
        detections,
        ["left", "right"],
        image_width=width,
        enforce_lr_order=engine.detector.enforce_lr_order,
        drop_gap_filled=engine.detector.drop_gap_filled,
        smoothing=engine.detector.smoothing,
        frame_times=[times[fid] for fid in ids],
    )
    del detections
    # These are already final padded square boxes. Pass them directly to the
    # predictor: the GT-box pipeline would add another 30% of padding.
    per_image = {
        fid: {h: boxes[h][fid] for h in ("left", "right") if fid in boxes[h]} for fid in ids
    }
    output = directory / "output/video"
    output.mkdir(parents=True)
    for hand in ("left", "right"):
        write_json(
            output / f"video_{hand}_bbox.json",
            {fid: np.asarray(box).tolist() for fid, box in boxes[hand].items()},
        )
    results = {"left": {}, "right": {}}
    result_bytes, decoded = 0, 0
    for batch in read_video_frames_batched(str(video), cfg.decode_batch_frames, total):
        check_cancel(cancel)
        batch_ids = [f"{i:06d}" for i, _ in batch]
        found = engine.predictor.run(
            images_bgr=[frame for _, frame in batch],
            image_ids=batch_ids,
            bboxes_per_image={fid: per_image[fid] for fid in batch_ids},
            hands=["left", "right"],
            intrinsics_per_image=dict.fromkeys(batch_ids, camera),
            frame_times={fid: times[fid] for fid in batch_ids},
            defer_smoothing=True,
        )
        for hand in results:
            for record in found[hand].values():
                result_bytes += sum(v.nbytes for v in record.values() if isinstance(v, np.ndarray))
            results[hand].update(found[hand])
        if result_bytes > cfg.max_result_bytes:
            raise ValueError("RESULT_MEMORY_LIMIT: shorten the input video")
        decoded += len(batch)
        progress("reconstructing", decoded, total)
    if decoded != total:
        raise ValueError("VIDEO_DECODE_INCOMPLETE: reconstruction pass")
    if not any(results.values()):
        raise ValueError("NO_HAND_PREDICTIONS: no usable hands detected")
    check_cancel(cancel)
    progress("postprocessing", total, total)
    engine.predictor.postprocess_results(
        results,
        ids,
        per_image,
        frame_times=times,
        intrinsics_per_image=dict.fromkeys(ids, camera),
    )
    check_cancel(cancel)
    for hand, records in results.items():
        remapped = [
            {**record, "hand_poses": record["poses"], "pred_cam_t": record["transl"]}
            for record in records.values()
        ]
        save_hand_results_clip(output / f"{hand}_results.npz", list(records), remapped)
    torch.cuda.synchronize(cfg.device)
    stats = {
        "decoded_frames": total,
        "source_frames": count,
        "fps": fps,
        "width": width,
        "height": height,
        "predictions": {hand: len(records) for hand, records in results.items()},
        "inference_seconds": time.monotonic() - start,
        "torch_peak_allocated_bytes": torch.cuda.max_memory_allocated(cfg.device),
        "torch_peak_reserved_bytes": torch.cuda.max_memory_reserved(cfg.device),
        "raw_result_array_bytes": result_bytes,
        "tracking": tracking,
    }
    write_json(output / "perf.json", stats)
    log.info(
        "event=video_inference_completed elapsed_seconds=%.3f left_predictions=%s "
        "right_predictions=%s torch_peak_allocated_bytes=%s torch_peak_reserved_bytes=%s",
        stats["inference_seconds"],
        stats["predictions"]["left"],
        stats["predictions"]["right"],
        stats["torch_peak_allocated_bytes"],
        stats["torch_peak_reserved_bytes"],
    )
    return stats
