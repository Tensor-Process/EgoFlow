"""Load and validate the packaged Markdown prompts before allocating GPU memory."""

import argparse
import hashlib
import re
from decimal import ROUND_FLOOR, Decimal, DecimalException
from pathlib import Path
from string import Formatter
from typing import Annotated, Literal, get_args

from egoflow.core.captioning import CaptionLanguage, CaptionTask
from egoflow.core.contracts import Contract, NonEmpty
from egoflow.core.errors import ModelInputError
from pydantic import Field

PROMPTS = Path(__file__).parent / "prompts"
Version = Annotated[str, Field(pattern=r"^[0-9]+\.[0-9]+\.[0-9]+$")]


class PromptTask(Contract):
    name: NonEmpty
    version: Version
    variables: tuple[Literal["duration"], ...]
    templates: dict[CaptionLanguage, NonEmpty]


class PromptManifest(Contract):
    name: Literal["egocaptioner"]
    version: Version
    description: NonEmpty
    common: dict[CaptionLanguage, NonEmpty]
    tasks: dict[CaptionTask, PromptTask]


def _markdown(root: Path, language: str, relative: str) -> str:
    path = root / relative
    if (
        Path(relative).parts != (language, path.name)
        or path.suffix != ".md"
        or path.resolve().parent != root / language
        or path.is_symlink()
    ):
        raise ValueError(f"Invalid {language} prompt path: {relative}")
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError(f"Empty prompt: {relative}")
    return text


def _sections(markdown: str) -> dict[str, str]:
    """Each level-two heading names a reusable fragment, without its heading."""
    prefix, *parts = re.split(r"^## ([a-z][a-z0-9_]*)[ \t]*$", markdown, flags=re.M)
    if prefix or not parts:
        raise ValueError("Expected named sections in common.md")
    sections = {}
    for key, body in zip(parts[::2], parts[1::2], strict=True):
        if key in sections or key == "duration" or not body.strip():
            raise ValueError(f"Invalid common.md section: {key}")
        sections[key] = body.strip()
    return sections


def _compile(body: str, sections: dict[str, str], variables: set[str]) -> str:
    # Expand static fragments first. Request values are substituted just once, at inference.
    body = re.sub(r"\{([a-z][a-z0-9_]*)\}", lambda m: sections.get(m[1], m[0]), body)
    fields = set()
    for _, name, spec, conversion in Formatter().parse(body):
        if name is not None:
            if name not in variables or spec or conversion:
                raise ValueError(f"Invalid prompt field: {name}")
            fields.add(name)
    if fields != variables:
        raise ValueError(f"Missing prompt fields: {sorted(variables - fields)}")
    return body


class PromptCatalog:
    """Pin all six templates for the lifetime of a worker."""

    def __init__(self, root: Path = PROMPTS):
        root = root.resolve()
        self.manifest = PromptManifest.model_validate_json((root / "manifest.json").read_bytes())
        self.templates: dict[tuple[str, str], str] = {}
        languages = set(get_args(CaptionLanguage))
        if set(self.manifest.common) != languages or set(self.manifest.tasks) != set(
            get_args(CaptionTask)
        ):
            raise ValueError("Incomplete prompt catalog")
        shared = {
            lang: _sections(_markdown(root, lang, path))
            for lang, path in self.manifest.common.items()
        }
        for task, entry in self.manifest.tasks.items():
            required = {"duration"}
            if set(entry.variables) != required or len(entry.variables) != len(required):
                raise ValueError(f"Invalid variables for {task}")
            if set(entry.templates) != languages:
                raise ValueError(f"Missing language for {task}")
            for lang, path in entry.templates.items():
                body = _markdown(root, lang, path)
                self.templates[task, lang] = _compile(body, shared[lang], required)

    def render(
        self,
        task: CaptionTask,
        duration_us: int,
        language: CaptionLanguage = "en",
    ):
        if language not in self.manifest.common:
            raise ModelInputError("INVALID_LANGUAGE", "unsupported caption language")
        if task not in self.manifest.tasks:
            raise ModelInputError("REQUEST_INVALID", "unsupported caption task")
        duration = (Decimal(duration_us) / 1_000_000).quantize(Decimal("0.1"), rounding=ROUND_FLOOR)
        if duration <= 0:
            raise ModelInputError("INVALID_TIMELINE", "window must be at least 0.1 seconds")
        template = self.templates[task, language]
        prompt = template.format(duration=f"{duration:.1f}")
        return {
            "prompt": prompt,
            "prompt_metadata": {
                "version": self.manifest.version,
                "task_version": self.manifest.tasks[task].version,
                "template_sha256": hashlib.sha256(template.encode()).hexdigest(),
                "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
            },
        }


def build_prompt(task, duration_us, language="en"):
    """Render a single prompt without starting a model."""
    return PromptCatalog().render(task, duration_us, language)["prompt"]


def main():
    parser = argparse.ArgumentParser(description="Preview the exact prompt without a GPU.")
    parser.add_argument("--task", choices=get_args(CaptionTask), required=True)
    parser.add_argument("--language", choices=get_args(CaptionLanguage), default="en")
    parser.add_argument("--duration", default="8", help="seconds")
    args = parser.parse_args()
    try:
        duration_us = int(Decimal(args.duration) * 1_000_000)
        result = PromptCatalog().render(args.task, duration_us, args.language)
    except (ValueError, DecimalException, OverflowError, OSError) as exc:
        parser.error(str(exc))
    print(result["prompt"])


if __name__ == "__main__":
    main()
