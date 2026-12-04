"""T4: 对比选择。"""

import logging
import time

from pydantic_ai import Agent, BinaryContent

from .models import CandidateRanking, CompareResult
from .prompts import verification_prompt
from .sanitize import sanitize_prompt_input
from novelvideo.utils.language_guard import language_scope
from .utils import compress_image

logger = logging.getLogger(__name__)


class SketchComparer:
    """对比 N 张候选草图，输出排序。"""

    def __init__(self, language: str = "zh"):
        self.language = language
        self._agent: Agent | None = None

    def _get_agent(self) -> Agent:
        if self._agent is None:
            from novelvideo.config import (
                get_newapi_structured_output_model_settings,
                get_pydantic_model,
            )

            self._agent = Agent(
                get_pydantic_model(),
                system_prompt=verification_prompt("SKETCH_COMPARE", self.language),
                output_type=CompareResult,
                model_settings=get_newapi_structured_output_model_settings(),
                output_retries=2,
                name="导演级分镜评审",
            )
        return self._agent

    async def compare_sketches(
        self,
        candidate_paths: list[tuple[str, str]],
        visual_description: str,
        reference_paths: list[str] | None = None,
    ) -> CompareResult:
        if len(candidate_paths) < 2:
            raise ValueError("At least 2 candidates required for comparison")

        safe_desc = sanitize_prompt_input(visual_description)

        en = self.language == "en"
        ref_section = ""
        if reference_paths:
            ref_section = (
                f"\n\nFirst come {len(reference_paths)} already chosen reference images (for style-consistency comparison), then the candidate sketches."
                if en
                else f"\n\n以下先展示 {len(reference_paths)} 张已选定的参考图（用于风格一致性对比），然后是候选草图。"
            )

        if en:
            task = (
                f"Compare the candidate sketches below and choose the one that suits this beat best.\n"
                f"Image description: {safe_desc}\n"
                f"{len(candidate_paths)} candidates in total."
                f"{ref_section}"
            )
        else:
            task = (
                f"对比以下候选草图，选择最适合此 beat 的一张。\n"
                f"画面描述: {safe_desc}\n"
                f"共 {len(candidate_paths)} 张候选。"
                f"{ref_section}"
            )

        prompt_parts: list = [task]

        if reference_paths:
            for i, ref_path in enumerate(reference_paths, 1):
                prompt_parts.append(f"\n--- Reference image {i} ---" if en else f"\n--- 参考图 {i} ---")
                ref_bytes = compress_image(ref_path)
                prompt_parts.append(BinaryContent(data=ref_bytes, media_type="image/jpeg"))

        for i, (pool_id, img_path) in enumerate(candidate_paths, 1):
            prompt_parts.append(
                f"\n--- Candidate {i} (ID: {pool_id}) ---" if en else f"\n--- 候选 {i} (ID: {pool_id}) ---"
            )
            img_bytes = compress_image(img_path)
            prompt_parts.append(BinaryContent(data=img_bytes, media_type="image/jpeg"))

        agent = self._get_agent()
        start = time.monotonic()
        with language_scope(self.language, supplied=[visual_description, *(pid for pid, _ in candidate_paths)]):
            result = await agent.run(prompt_parts)
        elapsed = time.monotonic() - start

        output = result.output
        if output.ranking:
            for item in output.ranking:
                if not item.pool_id and 1 <= item.rank <= len(candidate_paths):
                    item.pool_id = candidate_paths[item.rank - 1][0]
        else:
            output.ranking = [
                CandidateRanking(
                    pool_id=candidate_paths[i][0],
                    rank=1 if (i + 1) == output.selected_index else i + 2,
                    reason="selected" if (i + 1) == output.selected_index else "",
                )
                for i in range(len(candidate_paths))
            ]

        logger.info(
            "Sketch compare: selected=%d/%d elapsed=%.1fs",
            output.selected_index,
            len(candidate_paths),
            elapsed,
        )
        return output
