"""Two bounded decoding passes; actual PTS are the sole source of frame timing."""

import bisect
import math
from fractions import Fraction

from egoflow.core.errors import ModelInputError


def scan_video(path, limits):
    import av

    times, pts = [], []
    origin = None
    last_duration = None
    with av.open(str(path)) as container:
        if not container.streams.video:
            raise ModelInputError("INVALID_VIDEO", "no video stream")
        stream = container.streams.video[0]
        stream.thread_type = "NONE"
        for frame in container.decode(stream):
            if frame.width * frame.height > limits.max_decode_pixels:
                raise ModelInputError("REQUEST_TOO_LARGE", "decoded frame pixel limit exceeded")
            if frame.pts is None or frame.time_base is None:
                raise ModelInputError("INVALID_TIMELINE", "missing frame PTS")
            point = Fraction(frame.pts) * frame.time_base
            if origin is None:
                origin = point
            time_us = int((point - origin) * 1_000_000)
            if times and time_us <= times[-1]:
                raise ModelInputError("INVALID_TIMELINE", "non-increasing video PTS")
            times.append(time_us)
            pts.append(frame.pts)
            last_duration = getattr(frame, "duration", 0)
            if len(times) > limits.max_source_frames:
                raise ModelInputError("REQUEST_TOO_LARGE", "source frame limit exceeded")
        if not times:
            raise ModelInputError("INVALID_VIDEO", "no decoded frames")
        if last_duration:
            end_time = point + last_duration * frame.time_base
        else:
            if stream.duration is None or stream.start_time is None:
                raise ModelInputError("INVALID_TIMELINE", "missing video end time")
            end_time = (stream.start_time + stream.duration) * stream.time_base
        # Match the importer's exclusive end so the final window fits at fractional frame times.
        end = math.ceil((end_time - origin) * 1_000_000)
        if end <= times[-1]:
            raise ModelInputError("INVALID_TIMELINE", "invalid video end time")
        return {
            "times_us": times,
            "pts": pts,
            "duration_us": end,
            "origin": str(origin),
            "time_base": str(stream.time_base),
        }


def sampling_indices(times_us, start_us, end_us, sampling):
    count = max(4, math.ceil((end_us - start_us) / 1_000_000 * sampling.target_fps / 2) * 2)
    if count > sampling.max_frames:
        raise ModelInputError("REQUEST_TOO_LARGE", "split the video into smaller windows")
    first = max(0, bisect.bisect_right(times_us, start_us) - 1)
    stop = bisect.bisect_left(times_us, end_us)
    if first >= stop:
        raise ModelInputError("INVALID_TIMELINE", "no frames in requested range")
    selected = []
    for i in range(count):
        first_time = max(start_us, times_us[first])
        last_time = max(first_time, times_us[stop - 1])
        target = first_time + (last_time - first_time) * i / (count - 1)
        index = max(first, bisect.bisect_right(times_us, target, first, stop) - 1)
        if not selected or index != selected[-1]:
            selected.append(index)
    real_count = len(selected)
    while len(selected) < 4 or len(selected) % 2:
        selected.append(selected[-1])
    return selected, real_count


def prepare_frames(path, request, limits):
    import av
    import torch
    from qwen_vl_utils.vision_process import smart_resize
    from torchvision.transforms import InterpolationMode
    from torchvision.transforms.functional import resize

    timeline = scan_video(path, limits)
    if request.range_end_us > timeline["duration_us"]:
        raise ModelInputError("INVALID_TIMELINE", "range exceeds source duration")
    indices, real_count = sampling_indices(
        timeline["times_us"], request.range_start_us, request.range_end_us, request.sampling
    )
    wanted = set(indices)
    frames = {}
    with av.open(str(path)) as container:
        stream = container.streams.video[0]
        stream.thread_type = "NONE"
        for index, frame in enumerate(container.decode(stream)):
            if index not in wanted:
                continue
            if frame.pts != timeline["pts"][index]:
                raise ModelInputError("INVALID_TIMELINE", "decode passes disagree")
            height, width = smart_resize(
                frame.height,
                frame.width,
                factor=32,
                min_pixels=65536,
                max_pixels=limits.max_pixels,
            )
            tensor = torch.from_numpy(frame.to_ndarray(format="rgb24")).permute(2, 0, 1)
            frames[index] = resize(
                tensor.float(),
                [height, width],
                interpolation=InterpolationMode.BICUBIC,
                antialias=True,
            ).float()
            if len(frames) == len(wanted):
                break
    if len(frames) != len(wanted):
        raise ModelInputError("INVALID_VIDEO", "sampled frames missing")
    video = torch.stack([frames[i] for i in indices])
    evidence = {
        "source_duration_us": timeline["duration_us"],
        "source_frame_count": len(timeline["times_us"]),
        "pts_origin_seconds": timeline["origin"],
        "time_base": timeline["time_base"],
        "decoder": "pyav",
        "resize": "torchvision.bicubic.antialias/factor32",
        "shape": list(video.shape),
        "frames": [
            {
                "frame_index": index,
                "source_pts": timeline["pts"][index],
                "source_time_us": timeline["times_us"][index],
                "local_time_us": max(0, timeline["times_us"][index] - request.range_start_us),
                "frame_local_pts_us": timeline["times_us"][index] - request.range_start_us,
                "held_at_window_start": timeline["times_us"][index] < request.range_start_us,
                "padding": position >= real_count,
            }
            for position, index in enumerate(indices)
        ],
    }
    return video, evidence
