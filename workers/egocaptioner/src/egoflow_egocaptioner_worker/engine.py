"""Single-load BF16/SDPA generation engine; no database or nested model processes."""

import importlib.metadata
import logging
import os
import time
from pathlib import Path

from egoflow.core.captioning import CaptionRequest
from egoflow.core.errors import ModelInputError

from .config import verify_assets
from .prompt_builder import PromptCatalog
from .prompt_builder import build_prompt as build_prompt

LOG = logging.getLogger(__name__)


class EgoCaptionerEngine:
    def __init__(self, config):
        self.config = config
        self.model = self.processor = None

    def load(self):
        cache = self.config.cache_directory
        for key, folder in (
            ("HF_HOME", "huggingface"),
            ("TORCH_HOME", "torch"),
            ("TRITON_CACHE_DIR", "triton"),
            ("TORCHINDUCTOR_CACHE_DIR", "torchinductor"),
            ("CUDA_CACHE_PATH", "cuda"),
        ):
            os.environ[key] = str(cache / folder)
        os.environ["HF_HUB_OFFLINE"] = "1"
        verify_assets(self.config)
        self.prompts = PromptCatalog()
        for name, version in self.config.identity["runtime"].items():
            if name in ("dtype", "attention", "linear_attention"):
                continue
            if importlib.metadata.version(name).split("+")[0] != version:
                raise ValueError(f"MODEL_RUNTIME_CHANGED: {name} must be {version}")
        import torch
        from transformers import AutoModelForImageTextToText
        from transformers.models.qwen3_5.modeling_qwen3_5 import is_fast_path_available

        from .processing import PtsAwareProcessor

        if not torch.cuda.is_available() or not torch.cuda.is_bf16_supported():
            raise RuntimeError("CUDA BF16 GPU required")
        if torch.version.cuda != "12.8":
            raise RuntimeError("CUDA 12.8 PyTorch build required")
        if is_fast_path_available:
            raise RuntimeError(
                "MODEL_RUNTIME_CHANGED: linear attention kernels require re-profiling"
            )
        self.processor = PtsAwareProcessor.from_pretrained(
            self.config.checkpoint, local_files_only=True
        )
        self.model = AutoModelForImageTextToText.from_pretrained(
            self.config.checkpoint,
            dtype=torch.bfloat16,
            device_map={"": "cuda:0"},
            attn_implementation="sdpa",
            local_files_only=True,
        ).eval()
        # Minimal prefill and one token; production memory profiling is a separate operation.
        request = CaptionRequest(
            task_id="warmup",
            run_id="warmup",
            video_path=Path("/warmup.mp4"),
            video_sha256="0" * 64,
            video_size_bytes=1,
            range_start_us=0,
            range_end_us=1_000_000,
            task="overview",
            generation={"max_new_tokens": 1},
        )
        evidence = {
            "source_frame_count": 4,
            "source_duration_us": 1_000_000,
            "frames": [{"frame_index": i, "local_time_us": i * 250000} for i in range(4)],
        }
        self.generate(request, torch.zeros((4, 3, 256, 256)), evidence)
        torch.cuda.synchronize()
        LOG.info("event=ready revision=%s", self.config.revision)

    def infer(self, request, path):
        import av

        from .video import prepare_frames

        try:
            started = time.monotonic()
            video, evidence = prepare_frames(path, request, self.config.limits)
        except av.error.FFmpegError as exc:
            raise ModelInputError("INVALID_VIDEO", "video decoding failed") from exc
        decode_seconds = time.monotonic() - started
        raw, status, metrics = self.generate(request, video, evidence)
        metrics["decode_seconds"] = decode_seconds
        return raw, status, evidence, metrics

    def generate(self, request, video, evidence):
        import torch
        from transformers import set_seed

        from .processing import prepare_inputs

        if self.model is None:
            raise RuntimeError("model is not loaded")
        rendered = self.prompts.render(
            request.task,
            request.range_end_us - request.range_start_us,
            request.language,
        )
        evidence.update(rendered)
        inputs = prepare_inputs(self.processor, video, evidence, rendered["prompt"])
        input_tokens = int(inputs.input_ids.shape[1])
        if input_tokens > self.config.limits.max_input_tokens:
            raise ModelInputError("REQUEST_TOO_LARGE", "input token limit exceeded")
        inputs = inputs.to("cuda:0")
        set_seed(request.generation.seed)
        torch.cuda.reset_peak_memory_stats()
        started = time.monotonic()
        with torch.inference_mode():
            outputs = self.model.generate(
                **inputs,
                max_new_tokens=request.generation.max_new_tokens,
                do_sample=False,
            )
        torch.cuda.synchronize()
        tokens = outputs[:, input_tokens:]
        raw = self.processor.batch_decode(
            tokens, skip_special_tokens=True, clean_up_tokenization_spaces=False
        )[0]
        count = int(tokens.shape[1])
        eos = self.model.generation_config.eos_token_id
        eos = eos if isinstance(eos, list) else [eos]
        ended = count > 0 and int(tokens[0, -1]) in eos
        status = "empty" if not raw.strip() else "complete" if ended else "truncated"
        metrics = {
            "input_tokens": input_tokens,
            "output_tokens": count,
            "generation_seconds": time.monotonic() - started,
            "peak_torch_allocated_bytes": torch.cuda.max_memory_allocated(),
            "peak_torch_reserved_bytes": torch.cuda.max_memory_reserved(),
            "runtime": self.config.identity["runtime"],
            "device": "cuda:0",
        }
        return raw, status, metrics
