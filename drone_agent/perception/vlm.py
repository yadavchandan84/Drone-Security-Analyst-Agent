"""Frame describers: turn a frame into a text description.

* `SimulatedDescriber` – the frame already carries a text description (the
  assignment's simulated feed). This is the default and needs no model.
* `BlipDescriber` – runs the BLIP image-captioning VLM locally via Hugging Face
  Transformers on real images (optional: `pip install -r requirements-vlm.txt`).
* `OpenAIVisionDescriber` – sends the image to a multimodal chat model through
  LangChain and asks for a security-focused description (needs OPENAI_API_KEY).

All describers share one method, `describe(frame) -> str`, so the pipeline
does not care where descriptions come from.
"""
from __future__ import annotations

import base64
import os
from pathlib import Path
from typing import Protocol

from ..models import Frame

SECURITY_PROMPT = (
    "You are the camera analyst of a security drone. Describe this frame in one sentence for a "
    "security log. Mention every vehicle (colour, make, model, type), every person (clothing, "
    "what they are doing), animals, packages, fire or smoke, and the location if visible. "
    "If nothing is happening say 'No activity'."
)


class FrameDescriber(Protocol):
    def describe(self, frame: Frame) -> str: ...


class SimulatedDescriber:
    """Pass-through: the simulated feed already contains the VLM text."""

    def describe(self, frame: Frame) -> str:
        return frame.description


class BlipDescriber:
    """Local captioning with Salesforce BLIP (conditional captioning)."""

    def __init__(self, model_name: str = "Salesforce/blip-image-captioning-base", prompt: str = "a security camera photo of"):
        try:
            from transformers import BlipForConditionalGeneration, BlipProcessor  # type: ignore
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise RuntimeError("BLIP needs `pip install -r requirements-vlm.txt`") from exc
        self.processor = BlipProcessor.from_pretrained(model_name)
        self.model = BlipForConditionalGeneration.from_pretrained(model_name)
        self.prompt = prompt

    def describe(self, frame: Frame) -> str:  # pragma: no cover - requires model weights
        from PIL import Image

        if not frame.image_path:
            return frame.description
        image = Image.open(frame.image_path).convert("RGB")
        inputs = self.processor(image, self.prompt, return_tensors="pt")
        out = self.model.generate(**inputs, max_new_tokens=40)
        caption = self.processor.decode(out[0], skip_special_tokens=True)
        return caption.replace(self.prompt, "").strip().capitalize()


class OpenAIVisionDescriber:
    """Security-focused captions from a multimodal LLM (default gpt-4o-mini)."""

    def __init__(self, model: str | None = None):
        from langchain_openai import ChatOpenAI

        if not os.getenv("OPENAI_API_KEY"):
            raise RuntimeError("OPENAI_API_KEY is not set")
        self.llm = ChatOpenAI(model=model or os.getenv("OPENAI_VISION_MODEL", "gpt-4o-mini"), temperature=0)

    def describe(self, frame: Frame) -> str:  # pragma: no cover - network call
        from langchain_core.messages import HumanMessage

        if not frame.image_path:
            return frame.description
        data = base64.b64encode(Path(frame.image_path).read_bytes()).decode()
        suffix = Path(frame.image_path).suffix.lstrip(".").lower() or "jpeg"
        msg = HumanMessage(content=[
            {"type": "text", "text": SECURITY_PROMPT},
            {"type": "image_url", "image_url": {"url": f"data:image/{suffix};base64,{data}"}},
        ])
        return str(self.llm.invoke([msg]).content).strip()


def get_describer(name: str = "simulated") -> FrameDescriber:
    name = name.lower()
    if name == "blip":
        return BlipDescriber()
    if name in ("openai", "gpt4o", "vision"):
        return OpenAIVisionDescriber()
    return SimulatedDescriber()
