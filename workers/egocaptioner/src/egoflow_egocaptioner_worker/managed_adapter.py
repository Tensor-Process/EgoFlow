"""EgoFlow's existing Health/Infer adapter, publishing one bounded result bundle."""

import logging
import re
from pathlib import Path

from egoflow.core.captioning import CaptionManifest, CaptionRequest, CaptionWorkerConfig
from egoflow.core.contracts import content_digest
from egoflow.core.errors import ModelInputError
from pydantic import ValidationError

from .artifacts import artifact, atomic_write, snapshot, write_json


class EgoCaptionerAdapter:
    def load(self, config, output):
        from .engine import EgoCaptionerEngine

        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
        self.config = CaptionWorkerConfig.model_validate(config)
        self.output = Path(output).resolve()
        self.output.mkdir(parents=True, exist_ok=True)
        self.engine = EgoCaptionerEngine(self.config)
        self.engine.load()

    def infer(self, request_id, inputs):
        try:
            request = CaptionRequest.model_validate(inputs)
        except ValidationError as exc:
            raise ModelInputError("REQUEST_INVALID", "invalid caption request fields") from exc
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", request_id):
            raise ModelInputError("REQUEST_INVALID", "invalid request ID")
        limits = self.config.limits
        if (
            request.sampling.max_frames > limits.max_frames
            or request.sampling.target_fps > limits.max_fps
            or request.generation.max_new_tokens > limits.max_new_tokens
        ):
            raise ModelInputError("REQUEST_TOO_LARGE", "request exceeds deployment profile")
        directory = self.output / request_id
        if directory.exists():
            raise ModelInputError("REQUEST_CONFLICT", "use a fresh ID for an interrupted request")
        directory.mkdir(mode=0o700)
        source = directory / "input.mp4"
        log = logging.LoggerAdapter(logging.getLogger(__name__), {})
        log.info(
            "event=verify request_id=%s task_id=%s run_id=%s",
            request_id,
            request.task_id,
            request.run_id,
        )
        try:
            snapshot(request, source, limits.max_video_bytes)
            log.info("event=infer request_id=%s", request_id)
            raw, status, evidence, metrics = self.engine.infer(request, source)
            raw_bytes = raw.encode()
            if len(raw_bytes) > limits.max_result_bytes:
                raise ModelInputError("RESULT_TOO_LARGE", "caption byte limit exceeded")
            atomic_write(directory / "raw.txt", raw_bytes)
            evidence["input"] = request.model_dump(mode="json")
            write_json(directory / "evidence.json", evidence)
            write_json(directory / "metrics.json", metrics)
            files = {
                name: artifact(directory / filename)
                for name, filename in (
                    ("raw", "raw.txt"),
                    ("evidence", "evidence.json"),
                    ("metrics", "metrics.json"),
                )
            }
            if sum(f.size_bytes for f in files.values()) > limits.max_result_bytes:
                raise ModelInputError("RESULT_TOO_LARGE", "result byte limit exceeded")
            result = CaptionManifest(
                request_id=request_id,
                request_sha256=content_digest(request.model_dump(mode="json")),
                generation_key=request.generation_key(self.config.profile_sha256),
                model_revision=self.config.revision,
                profile_sha256=self.config.profile_sha256,
                video_sha256=request.video_sha256,
                range_start_us=request.range_start_us,
                range_end_us=request.range_end_us,
                task=request.task,
                generation_status=status,
                finish_reason={"complete": "eos", "truncated": "length", "empty": "empty"}[status],
                artifacts=files,
            )
            target = directory / "manifest.json"
            write_json(target, result.model_dump(mode="json"))
            log.info("event=published request_id=%s generation_status=%s", request_id, status)
            return target
        finally:
            source.unlink(missing_ok=True)
