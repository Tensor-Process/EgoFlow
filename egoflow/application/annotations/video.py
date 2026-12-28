"""Encode selected display frames and share a single verified decoder across adjacent cuts."""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from fractions import Fraction
from typing import Any, BinaryIO

from egoflow.connectors.errors import optional_module
from egoflow.connectors.storage.local import verified_open
from egoflow.datasets.annotations.exporting import Media, Row


@dataclass(frozen=True)
class Decoder:
    container: Any
    stream: Any
    base: int


@contextmanager
def open_decoder(media: Media) -> Iterator[Decoder]:
    av = optional_module("av", "video")
    with verified_open(media.video, reuse=True) as handle, av.open(handle, "r") as src:
        stream = next(s for s in src.streams.video if s.index == media.track)
        base = next((f.pts for f in src.decode(stream) if f.pts is not None), None)
        if base is None:
            raise ValueError("源视频缺少可解码的显示帧")
        yield Decoder(src, stream, base)


def encode(
    decoder: Decoder, row: Row, times: Sequence[int], output: BinaryIO, *, fps: int | None = None
) -> None:
    """Encode exactly the selected display frames with microsecond PTS, without audio."""
    av = optional_module("av", "video")
    src, stream, base = decoder.container, decoder.stream, decoder.base
    local = [t - row.origin for t in times[row.first : row.stop]]
    # External formats use their verified constant frame grid. Preserve the original
    # cut and source PTS independently, even when an action ends between frames.
    target = [round(i * 1_000_000 / fps) for i in range(len(local))] if fps else local
    duration = round(len(local) * 1_000_000 / fps) if fps else row.duration
    dimensions = stream.width, stream.height
    tick = stream.time_base * 1_000_000
    src.seek(base + int(row.origin / tick), backward=True, stream=stream)
    with av.open(
        output,
        "w",
        format="mp4",
        options={"video_track_timescale": "1000000", "movie_timescale": "1000000"},
    ) as dst:
        enc = dst.add_stream("libx264", rate=fps or stream.average_rate or 30)
        enc.width, enc.height = dimensions
        enc.pix_fmt = "yuv420p" if not (enc.width % 2 or enc.height % 2) else "yuv444p"
        enc.codec_context.time_base = enc.time_base = Fraction(1, 1_000_000)
        enc.options = {"crf": "16", "preset": "veryfast", "threads": "2", "bf": "0"}

        def mux(packet: Any) -> None:
            # The interval may end before the next source frame, even on a one-frame clip.
            if packet.pts == target[-1]:
                packet.duration = duration - target[-1]
            dst.mux(packet)

        index = 0
        for frame in src.decode(stream):
            if frame.pts is None:
                continue
            pts = int((frame.pts - base) * tick)
            if pts < row.origin:
                continue
            if pts >= row.end:
                break
            if frame.is_corrupt or index >= len(local) or pts - row.origin != local[index]:
                raise ValueError("视频解码结果偏离所选源帧")
            frame = frame.reformat(format=enc.pix_fmt)
            frame.pts = target[index]
            frame.time_base = Fraction(1, 1_000_000)
            for packet in enc.encode(frame):
                mux(packet)
            index += 1
        for packet in enc.encode(None):
            mux(packet)
    output.seek(0)
    with av.open(output, "r") as check:
        encoded = check.streams.video[0]
        actual = [
            int(p.pts * encoded.time_base * 1_000_000)
            for p in check.demux(encoded)
            if p.pts is not None
        ]
        if (
            actual != target
            or encoded.duration != duration
            or (encoded.width, encoded.height) != dimensions
        ):
            raise ValueError("打包的视频未通过逐帧时间与尺寸校验")
    output.seek(0)
