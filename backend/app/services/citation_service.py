"""将回答中的事实级引用标记与结构化检索证据对应起来。"""

import re
from collections.abc import Iterable

from app.schemas.chat import ChatCitation


# 模型只会看到 Chunk ID，因此用稳定 ID 而非本轮临时序号表达引用。
# 前端再按回答中的首次出现顺序展示为【1】、【2】等论文式标记。
_CITATION_MARKER = re.compile(
    r"【(?:引用|citation)\s*:\s*([^】]+)】",
    flags=re.IGNORECASE,
)


def cited_chunk_ids(answer: str) -> list[str]:
    """按正文中首次出现顺序提取模型明确引用的 Chunk ID。"""

    ids: list[str] = []
    seen: set[str] = set()
    for match in _CITATION_MARKER.finditer(answer):
        chunk_id = match.group(1).strip()
        if chunk_id and chunk_id not in seen:
            seen.add(chunk_id)
            ids.append(chunk_id)
    return ids


def citations_used_in_answer(
    answer: str,
    available_citations: Iterable[ChatCitation],
) -> list[ChatCitation]:
    """仅保留正文实际引用且确实来自本轮检索的证据。"""

    by_chunk_id = {
        citation.chunk_id: citation
        for citation in available_citations
        if citation.chunk_id
    }
    return [
        by_chunk_id[chunk_id]
        for chunk_id in cited_chunk_ids(answer)
        if chunk_id in by_chunk_id
    ]
