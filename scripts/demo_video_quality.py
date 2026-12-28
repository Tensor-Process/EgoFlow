"""生成合成视频，在独立项目中演示导入 → 共享扫描 → SQL 读回。拒绝覆盖既有目录。"""

import argparse
import json
import shutil
from fractions import Fraction
from pathlib import Path

from egoflow.application.quality import VideoQualityService
from egoflow.connectors.contracts import RawVideoSpec
from egoflow.connectors.errors import optional_module
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.operators.quality import QualityConfig
from egoflow.persistence.sqlite import initialize_storage


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, required=True)
    args = parser.parse_args()
    settings = LocalStorageConfig(project_root=args.project_root)
    if settings.project_root.exists():
        raise SystemExit("choose a new project directory; existing data will not be overwritten")
    av = optional_module("av", "video")
    np = optional_module("numpy", "video")
    inputs = settings.project_root / "inputs"
    inputs.mkdir(parents=True)
    video = inputs / "sample.mp4"
    with av.open(str(video), "w") as container:
        stream = container.add_stream("mpeg4", rate=30)
        stream.width, stream.height, stream.pix_fmt = 64, 48, "yuv420p"
        for index in range(180):
            pixels = np.zeros((48, 64, 3), dtype=np.uint8)
            if index < 60:
                y, x = np.indices((48, 64))
                pixels[:] = (((x // 4 + y // 4) % 2) * 255)[:, :, None]
            elif index >= 120:
                pixels[:] = 180
            frame = av.VideoFrame.from_ndarray(pixels, format="rgb24")
            frame.pts, frame.time_base = index, Fraction(1, 30)
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)
    shutil.copyfile(video, inputs / "duplicate.mp4")
    initialize_storage(settings)
    service = VideoQualityService(settings)
    try:
        source = service.catalog.import_source(
            RawVideoSpec(uri=inputs.as_uri(), adapter_version="0.1"), actor="local:demo"
        )
        recording = source.manifest.recordings[0]
        result = service.scan(
            source.manifest.id, recording.id, QualityConfig(sharpness_threshold=10)
        )
        print(
            json.dumps(
                {
                    "project_root": str(settings.project_root),
                    "database": str(settings.database_file),
                    "source_revision_id": str(source.manifest.id),
                    "recording_id": str(recording.id),
                    "scan_id": result["id"],
                    "status": result["status"],
                    "processed_frames": result["processed_frames"],
                    "checks": result["checks"],
                    "findings": service.results.findings_page(result["id"]),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    finally:
        service.close()


if __name__ == "__main__":
    main()
