"""Freezone 图片节点辅助逻辑。"""

from __future__ import annotations

from pathlib import Path

from novelvideo.freezone.vision_gateway import (
    FREEZONE_IMAGE_REVERSE_PROMPT_TIMEOUT_SECONDS,
    VisionInput,
    call_freezone_vision_model,
    image_media_type,
)
from novelvideo.egress_context import TrustedEgressContext
from novelvideo.official_defaults import DEFAULT_FREEZONE_VISION_MODEL
from novelvideo.utils.language_guard import language_scope
from novelvideo.utils.source_language import AssetLanguage

DEFAULT_IMAGE_REVERSE_PROMPT_INSTRUCTION = (
    "根据图片生成结构化中文提示词，包括主体描述、环境、光影、镜头语言、风格关键词。"
)
DEFAULT_IMAGE_REVERSE_PROMPT_INSTRUCTION_EN = (
    "Write a structured English prompt from the image, covering the subject, the setting, "
    "the lighting, the camera language and style keywords."
)


def default_image_reverse_prompt_instruction(language: AssetLanguage) -> str:
    """The instruction used when the user types none; sent to the model as the user's request."""
    return (
        DEFAULT_IMAGE_REVERSE_PROMPT_INSTRUCTION_EN
        if language == "en"
        else DEFAULT_IMAGE_REVERSE_PROMPT_INSTRUCTION
    )


def build_image_reverse_prompt_task(
    instruction: str = "", language: AssetLanguage = "zh"
) -> str:
    if language == "en":
        lines_en = [
            "You are an assistant that reverse-engineers prompts for an image node.",
            "I will give you one image; infer one English prompt from its content that can be used directly for text-to-image or image-to-image.",
            "Requirements:",
            "- Output only the final prompt, with no explanation, no markdown and no quotation marks.",
            "- The prompt should cover the subject, setting, composition / shot size, lighting, color tone, material / detail, mood and style.",
            "- Use the natural wording of someone writing prompts, not an analysis report.",
            "- Do not invent key subjects or plot actions that are not in the image.",
            "- Keep it concise but dense with information, ready to paste into an image model.",
        ]
        clean_instruction_en = str(instruction or "").strip()
        if clean_instruction_en:
            lines_en.extend(["Extra requirements from the user:", clean_instruction_en])
        return "\n".join(lines_en)
    lines = [
            "你是一个图片节点提示词反推助手。",
            "我会给你一张图片，请根据图片内容反推出一段直接可用于文生图或图生图的中文提示词。",
            "要求：",
            "- 只输出最终提示词，不要解释，不要 markdown，不要引号。",
            "- 提示词应包含：主体、场景、构图/景别、光线、色调、材质/细节、氛围、风格。",
            "- 用创作者写提示词的自然表达，不要写成分析报告。",
            "- 不要编造图片里没有的关键主体或剧情动作。",
            "- 保持精炼但信息密度高，适合直接粘贴给图片模型。",
    ]
    clean_instruction = str(instruction or "").strip()
    if clean_instruction:
        lines.extend(["用户补充要求：", clean_instruction])
    return "\n".join(lines)


async def reverse_prompt_from_image(
    *,
    image_path: Path,
    instruction: str = "",
    language: AssetLanguage = "zh",
    egress_context: TrustedEgressContext | None = None,
) -> str:
    prompt = build_image_reverse_prompt_task(instruction, language)
    image_bytes = image_path.read_bytes()
    from novelvideo.freezone.presets import (
        complete_freezone_vision_egress,
        prepare_freezone_vision_egress,
    )

    vision_egress = await prepare_freezone_vision_egress(
        egress_context=egress_context,
        model_name=DEFAULT_FREEZONE_VISION_MODEL,
        prompt=prompt,
        images=[image_bytes],
        timeout_seconds=FREEZONE_IMAGE_REVERSE_PROMPT_TIMEOUT_SECONDS,
    )
    with language_scope(language, supplied=[instruction]):
        _model, prompt_text = await call_freezone_vision_model(
            prompt=prompt,
            images=[
                VisionInput(
                    data=image_bytes,
                    media_type=image_media_type(image_path.name),
                )
            ],
            timeout_seconds=FREEZONE_IMAGE_REVERSE_PROMPT_TIMEOUT_SECONDS,
            transport_context=vision_egress.transport_context if vision_egress else None,
        )
    prompt_text = prompt_text.strip()
    if prompt_text.startswith("```"):
        prompt_text = "\n".join(
            line for line in prompt_text.splitlines() if not line.strip().startswith("```")
        ).strip()
    if not prompt_text:
        raise RuntimeError("reverse prompt model returned empty prompt")
    await complete_freezone_vision_egress(vision_egress, result=prompt_text)
    return prompt_text
