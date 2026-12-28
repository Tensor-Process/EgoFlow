"""本地原型入口：探测来源、验证内存清单并预览有界批次。"""

import argparse
import json
import sys
from contextlib import closing
from itertools import islice
from pathlib import Path

from egoflow.connectors.contracts import EgoDexOptions, EgoDexSpec, RawVideoSpec
from egoflow.connectors.reading import iter_batches
from egoflow.connectors.sources.local import ADAPTER_VERSION, inspect_source, validate_source
from egoflow.core.contracts import Evidence, TimeRange
from egoflow.datasets.reading import Selection


def main(argv: list[str] | None = None) -> int:
    """默认只向 stdout 输出摘要；--manifest 才显式写出清单，不连接数据库。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adapter", choices=("raw_video", "egodex"), required=True)
    parser.add_argument("--source", type=Path, required=True, help="MP4 file or source directory")
    parser.add_argument(
        "--declared-split", help="explicit user declaration, never inferred from folder"
    )
    parser.add_argument("--stream", default="rgb", help="stream name in the first recording")
    parser.add_argument("--max-samples", type=int, default=8)
    parser.add_argument("--max-bytes", type=int, default=16 * 1024 * 1024)
    parser.add_argument("--preview-batches", type=int, default=1)
    parser.add_argument("--start-us", type=int)
    parser.add_argument("--end-us", type=int)
    parser.add_argument(
        "--manifest", type=Path, help="optional JSON output (must not already exist)"
    )
    args = parser.parse_args(argv)
    if args.preview_batches < 0:
        parser.error("--preview-batches must be nonnegative")
    if (args.start_us is None) != (args.end_us is None):
        parser.error("--start-us and --end-us must be used together")
    if args.adapter == "raw_video" and args.declared_split:
        parser.error("--declared-split is only supported for egodex")
    try:
        uri = args.source.resolve(strict=True).as_uri()
        spec = (
            RawVideoSpec(uri=uri, adapter_version=ADAPTER_VERSION)
            if args.adapter == "raw_video"
            else EgoDexSpec(
                uri=uri,
                adapter_version=ADAPTER_VERSION,
                options=EgoDexOptions(
                    declared_split=args.declared_split,
                    split_evidence=(
                        Evidence(
                            kind="user",
                            reference="CLI --declared-split",
                            description=f"User declared split {args.declared_split}",
                        ),
                    )
                    if args.declared_split
                    else (),
                ),
            )
        )
        draft = inspect_source(spec)
        if any(issue.severity == "error" for issue in draft.issues):
            print(
                json.dumps(
                    {"issues": [issue.model_dump(mode="json") for issue in draft.issues]},
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 1
        manifest = validate_source(draft)
        record = manifest.recordings[0]
        stream = next(
            (
                stream
                for stream in manifest.streams
                if stream.recording_id == record.id and stream.name == args.stream
            ),
            None,
        )
        if stream is None:
            raise ValueError(f"stream {args.stream!r} is not provided in the first recording")
        selection = Selection(
            source_revision_id=manifest.id,
            recording_id=record.id,
            stream_id=stream.id,
            interval=TimeRange(start_us=args.start_us, end_us=args.end_us)
            if args.start_us is not None
            else None,
            max_samples=args.max_samples,
            max_bytes=args.max_bytes,
        )
        with closing(iter_batches(manifest, selection)) as batches:
            preview = [
                batch.summary().model_dump(mode="json")
                for batch in islice(batches, args.preview_batches)
            ]
        if args.manifest is not None:
            with args.manifest.open("x", encoding="utf-8") as output:
                output.write(manifest.model_dump_json(indent=2) + "\n")
        print(
            json.dumps(
                {
                    "adapter": spec.adapter,
                    "source_revision_id": str(manifest.id),
                    "recordings": len(manifest.recordings),
                    "episodes": len(manifest.episodes),
                    "assets": len(manifest.assets),
                    "streams": [
                        {
                            "name": stream.name,
                            "recording_id": str(stream.recording_id),
                            "samples": stream.sample_count,
                            "clock_mapped": stream.time.mapping is not None,
                        }
                        for stream in manifest.streams
                    ],
                    "preview_scope": (
                        "first recording, selected stream; preview is not full quality validation"
                    ),
                    "preview": preview,
                    "issues": [issue.model_dump(mode="json") for issue in manifest.issues],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    except (ValueError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
