"""Pinned Qwen3VL processor extension using true, window-local frame timestamps."""

from transformers.models.qwen3_vl.processing_qwen3_vl import Qwen3VLProcessor


class PtsAwareProcessor(Qwen3VLProcessor):
    timestamp_map = None

    def _calculate_timestamps(self, indices, video_fps, merge_size=2):
        if self.timestamp_map is None:
            raise ValueError("actual PTS context is required")
        indices = list(indices)
        while len(indices) % merge_size:
            indices.append(indices[-1])
        times = [self.timestamp_map[int(i)] / 1_000_000 for i in indices]
        return [
            (times[i] + times[i + merge_size - 1]) / 2 for i in range(0, len(times), merge_size)
        ]


def prepare_inputs(processor, video, evidence, prompt):
    frames = evidence["frames"]
    indices = [f["frame_index"] for f in frames]
    metadata = {
        "fps": 1.0,
        "frames_indices": indices,
        "total_num_frames": evidence["source_frame_count"],
        "duration": evidence["source_duration_us"] / 1_000_000,
        "video_backend": "pyav",
    }
    messages = [
        {
            "role": "user",
            "content": [
                {"type": "video", "video": "local-video"},
                {"type": "text", "text": prompt},
            ],
        }
    ]
    text = processor.apply_chat_template(
        messages, tokenize=False, add_generation_prompt=True, enable_thinking=False
    )
    processor.timestamp_map = {f["frame_index"]: f["local_time_us"] for f in frames}
    try:
        inputs = processor(
            text=[text],
            videos=[video],
            video_metadata=[metadata],
            do_sample_frames=False,
            do_resize=False,
            return_tensors="pt",
        )
        evidence["display_timestamps_seconds"] = processor._calculate_timestamps(
            indices, 1.0, processor.video_processor.temporal_patch_size
        )
        return inputs
    finally:
        processor.timestamp_map = None
