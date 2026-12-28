"""Bounded, on-demand JPEGs. Work exclusively in presentation time."""

from base64 import b64encode

from egoflow.connectors.errors import optional_module
from egoflow.connectors.storage.local import verified_open
from egoflow.core.contracts import Contract
from egoflow.datasets.annotations.model import AnnotationScope
from egoflow.datasets.contracts import Asset
from egoflow.datasets.previews import encode_thumbnail


class Thumbnail(Contract):
    time_us: int
    jpeg_base64: str


def render(
    video: Asset,
    track_index: int,
    scope: AnnotationScope,
    start_us: int,
    end_us: int | None,
    count: int,
) -> list[Thumbnail]:
    end = scope.duration_us if end_us is None else end_us
    if not 0 <= start_us < end <= scope.duration_us or not 1 <= count <= 24:
        raise ValueError("无效的缩略图范围")
    av = optional_module("av", "video")
    images: list[Thumbnail] = []
    with verified_open(video) as handle, av.open(handle, mode="r") as container:
        stream = next(t for t in container.streams.video if t.index == track_index)
        first = next((f for f in container.decode(stream) if f.pts is not None), None)
        if first is None or stream.time_base is None:
            raise ValueError("视频时间戳不可用")
        tick = stream.time_base * 1_000_000
        for i in range(count):
            target = start_us + (end - start_us) * i // count
            if images and images[-1].time_us >= target:
                continue
            container.seek(
                first.pts + int((scope.start_us + target) / tick), stream=stream, backward=True
            )
            for frame in container.decode(stream):
                if frame.pts is None or frame.is_corrupt:
                    continue
                time_us = round((frame.pts - first.pts) * tick) - scope.start_us
                if time_us < target:
                    continue
                if time_us >= end:
                    return images
                width = min(frame.width, 240)
                pixels = frame.reformat(
                    width=width,
                    height=max(2, round(width * frame.height / frame.width)),
                    format="rgb24",
                )
                jpeg, _, _ = encode_thumbnail(pixels.to_ndarray(), int(frame.rotation))
                images.append(
                    Thumbnail(time_us=time_us, jpeg_base64=b64encode(jpeg).decode("ascii"))
                )
                break
    return images
