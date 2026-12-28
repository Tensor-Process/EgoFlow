"""Real EgoHand engine. Heavy imports happen only after worker startup."""

import json
import logging
import time
from dataclasses import asdict
from pathlib import Path

from .artifacts import sha256
from .video_pipeline import run_video

logger = logging.getLogger(__name__)


class EgoHandEngine:
    def __init__(self, config):
        self.config = config
        self.predictor = None
        self.detector = None
        self.provenance = {}

    def load(self):
        import numpy as np
        import torch

        from inference.camera.intrinsics import resolve_K
        from inference.hand_detector_2d.rtdetr.detector import RTDetrConfig
        from inference.pipeline.predictor import EgoHandPredictor

        cfg = self.config
        cfg.check_assets()
        if not torch.cuda.is_available():
            raise RuntimeError("CUDA_UNAVAILABLE: NVIDIA GPU is not available")
        torch.cuda.set_device(cfg.device)
        started = time.monotonic()
        logger.info(
            "event=model_load_started device=%s dtype=%s pose_batch=%s detector_batch=%s",
            cfg.device,
            cfg.dtype,
            cfg.pose_batch_size,
            cfg.detector_batch_size,
        )
        hashes = {
            "checkpoint_sha256": sha256(cfg.checkpoint),
            "detector_sha256": sha256(cfg.detector_weights),
        }
        self.predictor = EgoHandPredictor.from_checkpoint(
            egohand_ckpt_path=cfg.checkpoint,
            soma_hand_data_folder=cfg.soma_assets,
            batch_size=cfg.pose_batch_size,
            device=cfg.device,
            dtype=getattr(torch, cfg.dtype),
            smooth=True,
            use_perspective_cropping=True,
        )
        self.detector = RTDetrConfig(
            weights=str(cfg.detector_weights),
            batch_size=cfg.detector_batch_size,
            bbox_smoothing=True,
        ).build(device=cfg.device, tracking=True)
        if "CUDAExecutionProvider" not in self.detector.detector.providers:
            raise RuntimeError("ONNX_CUDA_UNAVAILABLE: refusing silent CPU fallback")
        warmup_calibration = {
            "model": "PINHOLE",
            "image_width": 256,
            "image_height": 256,
            "camera_matrix": {"matrix_3x3": [[256, 0, 128], [0, 256, 128], [0, 0, 1]]},
            "distortion_coefficients": [],
        }
        warmup_camera, _ = resolve_K(256, 256, warmup_calibration, perspective_cropping=True)
        warmup_started = time.monotonic()
        logger.info("event=warmup_started pose_image_size=256x256 hand_crops=2")
        # Synthetic inputs only warm kernels; they are never published as annotations.
        self.detector.detect_frames([np.zeros((640, 640, 3), dtype=np.uint8)])
        self.predictor.run(
            images_bgr=[np.zeros((256, 256, 3), dtype=np.uint8)],
            image_ids=["warmup"],
            bboxes_per_image={"warmup": {h: [128, 128, 192] for h in ("left", "right")}},
            hands=["left", "right"],
            intrinsics_per_image={"warmup": warmup_camera},
            frame_times={"warmup": 0.0},
            defer_smoothing=True,
        )
        torch.cuda.synchronize(cfg.device)
        logger.info(
            "event=warmup_completed elapsed_seconds=%.3f", time.monotonic() - warmup_started
        )
        upstream = json.loads((Path(__file__).parent / "upstream/manifest.json").read_text())
        self.provenance = {
            **hashes,
            "upstream_revision": upstream["revision"],
            "torch_version": torch.__version__,
            "cuda_version": torch.version.cuda,
            "device": torch.cuda.get_device_name(cfg.device),
            "detector_providers": self.detector.detector.providers,
            "configuration": {
                k: str(v) if isinstance(v, Path) else v for k, v in asdict(cfg).items()
            },
            "model_load_seconds": time.monotonic() - started,
        }
        logger.info(
            "event=model_load_completed elapsed_seconds=%.3f detector_providers=%s",
            self.provenance["model_load_seconds"],
            self.detector.detector.providers,
        )

    def infer(self, request, directory, progress, cancel):
        return run_video(self, request, directory, progress, cancel)
