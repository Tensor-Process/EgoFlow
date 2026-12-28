"""LeRobotDataset v3.0 Parquet + MP4. Each shard holds one complete episode."""

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from egoflow.application.annotations.video import Decoder
from egoflow.application.exports.planning import Plan
from egoflow.connectors.errors import optional_module
from egoflow.connectors.readers.egodex import HAND_NAMES
from egoflow.datasets.annotations.exporting import Media, Row
from egoflow.datasets.exports.contracts import Descriptor, SpecV2, Target
from egoflow.datasets.frame_layers import prediction_joints, read_layers
from egoflow.infrastructure.exports.common import External, dump, task, video, windows

RGB = "observation.images.ego"
XYZ = "observation.hand.xyz"
VALID = "observation.hand.valid"
INTRINSIC = "observation.camera.intrinsic"
POSE = "observation.camera.world_from_camera"
LANGUAGE = "language_persistent"
CHUNK = "chunk-{chunk_index:03d}/file-{file_index:03d}"
DATA = "data/" + CHUNK + ".parquet"
VIDEO = "videos/{video_key}/" + CHUNK + ".mp4"
META = "meta/episodes/" + CHUNK + ".parquet"


def features(plan: Plan) -> dict[str, Any]:
    shape = plan.report.resolved
    info = {
        "video.height": shape.height,
        "video.width": shape.width,
        "video.codec": "h264",
        "video.pix_fmt": "yuv420p"
        if not ((shape.width or 0) % 2 or (shape.height or 0) % 2)
        else "yuv444p",
        "video.is_depth_map": False,
        "video.fps": shape.fps,
        "video.channels": 3,
        "has_audio": False,
    }
    result: dict[str, Any] = {
        RGB: dict(
            dtype="video",
            shape=[shape.height, shape.width, 3],
            names=["height", "width", "channels"],
            info=info,
        )
    }
    for name in ("index", "episode_index", "frame_index", "task_index", "timestamp"):
        result[name] = dict(
            dtype="float32" if name == "timestamp" else "int64", shape=[1], names=None
        )
    if plan.spec.content.hands:
        names = [joint + "." + axis for joint in HAND_NAMES for axis in "xyz"]
        result[XYZ] = dict(dtype="float32", shape=[150], names=names)
        result[VALID] = dict(dtype="bool", shape=[50], names=list(HAND_NAMES))
    if plan.spec.content.camera:
        for name, n in ((INTRINSIC, 3), (POSE, 4)):
            result[name] = dict(
                dtype="float32",
                shape=[n * n],
                names=[f"r{i}c{j}" for i in range(n) for j in range(n)],
            )
    if plan.spec.unit == "episode" and plan.report.segments:
        result[LANGUAGE] = dict(dtype="language", shape=[1], names=None)
    return result


def observations(media: Media, times: Sequence[int], spec: SpecV2) -> dict[str, Any]:
    np = optional_module("numpy", "video")
    c = spec.content
    data = read_layers(
        media.hands if c.hands else None, media.auxiliary if c.camera else None, times
    )
    out = {}
    n = len(times)
    if c.hands:
        if "camera_from_joint" in data and "valid" in data:
            if (
                "hand_names" in data
                and tuple(np.asarray(data["hand_names"]).astype(str).flat) != HAND_NAMES
            ):
                raise ValueError("手部关节顺序无法映射")
            xyz = data["camera_from_joint"][..., :3, 3]
            valid = data["valid"]
        elif {
            "joints_wrist_relative",
            "wrist_translation_camera",
            "geometry_valid",
            "prediction_present",
        } <= data.keys():
            xyz, valid = prediction_joints(data, slice(None))
        else:
            raise ValueError("缺少可映射的手部骨骼，可取消勾选")
        if xyz.shape != (n, 2, 25, 3) or valid.shape != (n, 2, 25):
            raise ValueError("手部骨骼不符合左右手各 25 个关节的定义")
        valid = valid & np.isfinite(xyz).all(axis=-1)
        out[XYZ] = np.where(valid[..., None], xyz, 0).astype("float32").reshape(n, 150)
        out[VALID] = valid.reshape(n, 50)
    if c.camera:
        assert media.camera
        if "world_from_camera" not in data or data["world_from_camera"].shape != (n, 4, 4):
            raise ValueError("缺少逐帧相机位姿，可取消相机参数")
        k = np.asarray(media.camera.camera_matrix.matrix_3x3, dtype="float32")
        out[INTRINSIC] = np.broadcast_to(k.reshape(9), (n, 9))
        out[POSE] = data["world_from_camera"].astype("float32").reshape(n, 16)
    if any(not np.isfinite(array).all() for array in out.values()):
        raise ValueError("观测包含非有限值，无法写入 LeRobot")
    return out


def language(pa: Any, row: Row, fps: int) -> Any:
    # Use empty lists for gaps or overlaps. Never carry an ambiguous label forward.
    dtype = pa.list_(
        pa.struct(
            [
                pa.field("role", pa.string(), nullable=False),
                pa.field("content", pa.string()),
                pa.field("style", pa.string()),
                pa.field("timestamp", pa.float32(), nullable=False),
                pa.field("camera", pa.string()),
                pa.field("tool_calls", pa.list_(pa.string())),
            ]
        )
    )
    labels: list[list[dict[str, Any]]] = [[] for _ in range(row.stop - row.first)]
    for a in row.matched:
        start = max(row.first, a.first_frame)
        annotation = dict(
            role="assistant",
            content=a.description,
            style="subtask",
            timestamp=(start - row.first) / fps,
        )
        for i in range(start, min(row.stop, a.stop_frame)):
            labels[i - row.first].append(annotation)
    values = pa.array([v if len(v) == 1 else [] for v in labels], type=dtype)
    if not hasattr(pa, "json_"):
        return values
    # Arrow cannot build nested extension types directly from a Python sequence.
    fields = list(dtype.value_type)
    fields[-1] = pa.field("tool_calls", pa.list_(pa.json_()))
    return values.cast(pa.list_(pa.struct(fields)))


class Stats:
    """Accumulate per-channel population moments; invalid joint placeholders are excluded."""

    def __init__(self) -> None:
        self.values: dict[str, Any] = {}

    def add(self, key: str, values: Any, mask: Any = None) -> None:
        np = optional_module("numpy", "video")
        a = values.astype("float64").reshape(len(values), -1)
        valid = np.ones_like(a, dtype=bool) if mask is None else mask
        v = np.where(valid, a, 0)
        count = valid.sum(axis=0)
        sums = v.sum(axis=0)
        squares = (v * v).sum(axis=0)
        lo = np.where(valid, a, np.inf).min(axis=0)
        hi = np.where(valid, a, -np.inf).max(axis=0)
        if key in self.values:
            n, s, q, low, high = self.values[key]
            count += n
            sums += s
            squares += q
            lo = np.minimum(lo, low)
            hi = np.maximum(hi, high)
        self.values[key] = (count, sums, squares, lo, hi)

    def summary(self, frames: int) -> dict[str, Any]:
        np = optional_module("numpy", "video")
        result = {}
        for k, (n, s, q, lo, hi) in self.values.items():
            mean = s / np.maximum(n, 1)
            std = np.sqrt(np.maximum(q / np.maximum(n, 1) - mean**2, 0))
            result[k] = {
                name: np.where(n, arr, 0).reshape((-1, 1, 1) if k == RGB else (-1,)).tolist()
                for name, arr in (("min", lo), ("max", hi), ("mean", mean), ("std", std))
            }
            result[k]["count"] = [frames]
            if k == XYZ:
                result[k]["valid_count"] = n.tolist()
        return result


class Partition:
    def __init__(self, root: Path, plan: Plan) -> None:
        self.root = root
        self.plan = plan
        self.features = features(plan)
        self.stats = Stats()
        self.frames = 0
        self.episodes: list[dict[str, Any]] = []
        self.tasks: dict[str, int] = {}

    def append(self, row: Row, decoder: Decoder, obs: dict[str, Any]) -> int:
        pa = optional_module("pyarrow", "analytics")
        pq = optional_module("pyarrow.parquet", "analytics")
        np = optional_module("numpy", "video")
        av = optional_module("av", "video")
        fps = self.plan.report.resolved.fps
        assert fps
        ep = len(self.episodes)
        n = row.stop - row.first
        text = task(row)
        task_id = self.tasks.setdefault(text, len(self.tasks))
        chunk, file = divmod(ep, 1000)
        ids = dict(chunk_index=chunk, file_index=file)
        path = self.root / DATA.format(**ids)
        path.parent.mkdir(parents=True, exist_ok=True)
        movie = self.root / VIDEO.format(video_key=RGB, **ids)
        video(movie, self.plan, row, decoder)
        decoded = 0
        with av.open(str(movie)) as stream:
            for frame in stream.decode(video=0):
                decoded += 1
                pixels = frame.to_ndarray(format="rgb24")[::8, ::8].reshape(-1, 3)
                self.stats.add(RGB, pixels / 255)
        if decoded != n:
            raise ValueError("LeRobot 视频读回帧数不一致")
        arrays = {
            "index": np.arange(self.frames, self.frames + n, dtype="int64"),
            "frame_index": np.arange(n, dtype="int64"),
            "episode_index": np.full(n, ep, dtype="int64"),
            "task_index": np.full(n, task_id, dtype="int64"),
            "timestamp": (np.arange(n) / fps).astype("float32"),
            **{key: a[row.first : row.stop] for key, a in obs.items()},
        }
        columns = {}
        for k, a in arrays.items():
            self.stats.add(k, a, arrays[VALID].repeat(3, axis=1) if k == XYZ else None)
            columns[k] = (
                pa.FixedSizeListArray.from_arrays(pa.array(a.reshape(-1)), a.shape[1])
                if a.ndim == 2
                else pa.array(a)
            )
        if LANGUAGE in self.features:
            columns[LANGUAGE] = language(pa, row, fps)
        table = pa.table(columns)
        pq.write_table(table, path, compression="zstd")
        if not pq.read_table(path).equals(table):
            raise ValueError("LeRobot 样本读回校验失败")
        prefix = f"videos/{RGB}/"
        self.episodes.append(
            {
                "episode_index": ep,
                "tasks": [text],
                "length": n,
                "dataset_from_index": self.frames,
                "dataset_to_index": self.frames + n,
                "data/chunk_index": chunk,
                "data/file_index": file,
                "meta/episodes/chunk_index": 0,
                "meta/episodes/file_index": 0,
                prefix + "chunk_index": chunk,
                prefix + "file_index": file,
                prefix + "from_timestamp": 0.0,
                prefix + "to_timestamp": n / fps,
            }
        )
        self.frames += n
        return ep

    def finish(self) -> None:
        pa = optional_module("pyarrow", "analytics")
        pq = optional_module("pyarrow.parquet", "analytics")
        pd = optional_module("pandas", "analytics")
        meta = self.root / META.format(chunk_index=0, file_index=0)
        meta.parent.mkdir(parents=True, exist_ok=True)
        pq.write_table(pa.Table.from_pylist(self.episodes), meta)
        tasks = pd.DataFrame(
            {"task_index": list(self.tasks.values())}, index=pd.Index(list(self.tasks), name="task")
        )
        task_path = self.root / "meta/tasks.parquet"
        tasks.to_parquet(task_path, engine="pyarrow")
        if pq.read_table(meta).to_pylist() != self.episodes or not pd.read_parquet(
            task_path
        ).equals(tasks):
            raise ValueError("LeRobot 元数据读回校验失败")
        total = len(self.episodes)
        dump(
            self.root / "meta/info.json",
            dict(
                codebase_version="v3.0",
                robot_type=None,
                fps=self.plan.report.resolved.fps,
                total_episodes=total,
                total_frames=self.frames,
                total_tasks=len(tasks),
                chunks_size=1000,
                data_files_size_in_mb=100,
                video_files_size_in_mb=500,
                splits={self.root.name: f"0:{total}"},
                data_path=DATA,
                video_path=VIDEO,
                features=self.features,
            ),
        )
        dump(self.root / "meta/stats.json", self.stats.summary(self.frames))


class LeRobot(External):
    implementation = "lerobot/1"
    mapping = {
        "hands": (
            "Left then right, wrist/thumb/index/middle/ring/little, camera XYZ in metres. "
            "Validity per joint. Invalid coordinates set to zero and excluded from moments."
        ),
        "camera": "Row-major pinhole intrinsics (pixels), world-from-camera transform (metres).",
        "rgb": "RGB statistics sample every eighth pixel in both axes, scaled to [0,1].",
    }
    packages = (*External.packages, "pyarrow", "pandas")
    descriptor = Descriptor(
        target=Target(id="lerobot", version="3.0"),
        label="LeRobot",
        files="Parquet + MP4",
        video="按样本分片",
        required=("video", "semantics"),
        partitioned=True,
        locations={
            "video": "videos/observation.images.ego/",
            "hands": "observation.hand.xyz 与 observation.hand.valid",
            "semantics": "task_index → meta/tasks.parquet",
            "camera": "observation.camera.*",
        },
        paths=(
            "meta/info.json",
            "meta/stats.json",
            "meta/tasks.parquet",
            "meta/episodes/chunk-000/file-000.parquet",
            "data/chunk-000/file-000.parquet",
            f"videos/{RGB}/chunk-000/file-000.mp4",
        ),
    )

    def check(self, media: Media, times: Sequence[int], spec: SpecV2, fps: int) -> None:
        observations(media, times, spec)

    def write_dataset(self, plan: Plan, root: Path) -> list[dict[str, Any]]:
        partitions: dict[str, Partition] = {}
        last = None
        obs: dict[str, Any] = {}
        result = []
        for _, row, decoder in windows(plan):
            key = row.partition
            if key not in partitions:
                partitions[key] = Partition(root / key, plan)
            if row.member.media != last:
                last = row.member.media
                obs = observations(last, plan.dataset.times[row.member.source.stream], plan.spec)
            ep = partitions[key].append(row, decoder, obs)
            result.append(dict(episode_index=ep))
        for partition in partitions.values():
            partition.finish()
        return result
