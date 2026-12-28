"""Parse complete EgoCaptioner outputs without model, storage or network dependencies."""

import hashlib
import re
from decimal import Decimal

from egoflow.core.captioning import CaptionNormalization, CaptionRequest, CaptionSegment
from egoflow.core.contracts import content_digest
from egoflow.core.errors import ModelInputError

PARSER_VERSION = "egocaptioner.parser/4"
_NO_STEPS = "NO_STEPS"
_NO_INSTRUCTION = "NO_INSTRUCTION"
_HEADINGS = re.compile(r"\A\s*\[overview\]\s*([\s\S]*?)\s*\[detailed steps\]\s*", re.I)
_STEP = re.compile(r"^\[(\d+(?:\.\d+)?)-(\d+(?:\.\d+)?)\][ \t]*", re.M)


def normalize_caption(
    raw: str, request: CaptionRequest, generation_status: str, *, generation_key: str | None = None
) -> CaptionNormalization:
    if generation_status != "complete":
        raise ModelInputError("GENERATION_" + generation_status.upper(), "not a complete caption")
    if not raw.strip():
        raise ModelInputError("GENERATION_EMPTY", "empty caption")
    raw_sha = hashlib.sha256(raw.encode()).hexdigest()
    offset = 0
    if raw.lstrip().startswith("<think>") and "</think>" in raw:
        offset = raw.index("</think>") + len("</think>")
    elif raw.lstrip().startswith("</think>"):
        offset = raw.index("</think>") + len("</think>")
    elif raw.lstrip().startswith("<think>"):
        raise ModelInputError("CAPTION_FORMAT_INVALID", "unterminated thinking section")
    text = raw[offset:]
    overview: str | None = None
    segments: list[CaptionSegment] = []
    issues: list[str] = []
    if request.task in ("full", "overview"):
        instruction = text.strip()
        if request.task == "full":
            header = _HEADINGS.match(text)
            if not header:
                raise ModelInputError("CAPTION_FORMAT_INVALID", "missing overview/steps headings")
            instruction = header[1].strip()
            offset += header.end()
            text = text[header.end() :]
        if instruction == _NO_INSTRUCTION:
            issues.append("no_instruction")
        elif (
            not instruction
            or _NO_STEPS in instruction
            or _NO_INSTRUCTION in instruction
            or instruction.startswith("[")
            or len(instruction.splitlines()) != 1
        ):
            raise ModelInputError("CAPTION_FORMAT_INVALID", "expected one task instruction")
        else:
            overview = instruction
    if request.task != "overview":
        # Only an explicit empty list is valid. Reject missing or malformed timestamps.
        matches = list(_STEP.finditer(text))
        if _NO_INSTRUCTION in text:
            raise ModelInputError("CAPTION_FORMAT_INVALID", "unexpected instruction marker")
        if text.strip() == _NO_STEPS:
            issues.append("no_steps")
        elif _NO_STEPS in text:
            raise ModelInputError("CAPTION_FORMAT_INVALID", "NO_STEPS must stand alone")
        elif not matches or text[: matches[0].start()].strip():
            raise ModelInputError("CAPTION_FORMAT_INVALID", "missing steps or unconsumed prefix")
        for i, match in enumerate(matches):
            end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            description = text[match.end() : end].strip()
            # A malformed timestamp/header must not disappear inside a preceding description.
            if not description or re.search(r"^\s*\[", description, re.M):
                raise ModelInputError("CAPTION_FORMAT_INVALID", "invalid or unconsumed step")
            a, b = (int(Decimal(match[j]) * 1_000_000) for j in (1, 2))
            if not 0 <= a < b <= request.range_end_us - request.range_start_us:
                raise ModelInputError("CAPTION_RANGE_INVALID", "predicted interval outside input")
            if segments:
                previous = segments[-1]
                if a < previous.local_start_us:
                    issues.append(f"out_of_order:{i}")
                if a < previous.local_end_us:
                    issues.append(f"overlap:{i - 1}:{i}")
                elif a > previous.local_end_us:
                    issues.append(f"gap:{i - 1}:{i}")
            segments.append(
                CaptionSegment(
                    position=i,
                    source_start_us=request.range_start_us + a,
                    source_end_us=request.range_start_us + b,
                    local_start_us=a,
                    local_end_us=b,
                    description=description,
                    raw_start=offset + match.start(),
                    raw_end=offset + end,
                )
            )
    return CaptionNormalization(
        parser_version=PARSER_VERSION,
        language=request.language,
        overview=overview,
        segments=tuple(segments),
        issues=tuple(issues),
        raw_sha256=raw_sha,
        normalization_key=content_digest(
            {
                "raw": raw_sha,
                "parser": PARSER_VERSION,
                "task": request.task,
                "start": request.range_start_us,
                "end": request.range_end_us,
                "input": request.content_identity,
                "generation": generation_key,
            }
        ),
    )
