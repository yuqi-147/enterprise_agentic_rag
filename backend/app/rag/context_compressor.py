"""无损引用元数据的查询感知上下文压缩。"""

from __future__ import annotations

import re

from langchain_core.documents import Document


def _terms(text: str) -> set[str]:
    # 同时保留英文/数字词与中文二元词，使无分词器时仍能定位相关句。
    normalized = text.casefold()
    words = set(re.findall(r"[a-z0-9_]{2,}", normalized))
    chinese = "".join(re.findall(r"[\u4e00-\u9fff]", normalized))
    words.update(chinese[index : index + 2] for index in range(max(0, len(chinese) - 1)))
    return words


def compress_document_context(
    document: Document,
    *,
    query: str,
    max_chars: int,
) -> Document:
    """仅保留最贴近问题的句子，并在无法安全缩短时返回原文。"""

    original = document.page_content.strip()
    if len(original) <= max_chars:
        return document

    query_terms = _terms(query)
    sentences = [
        sentence.strip()
        for sentence in re.split(r"(?<=[。！？!?；;\n])", original)
        if sentence.strip()
    ]
    if len(sentences) < 2:
        return document

    ranked = sorted(
        enumerate(sentences),
        key=lambda item: (len(_terms(item[1]).intersection(query_terms)), -item[0]),
        reverse=True,
    )
    chosen: list[tuple[int, str]] = []
    used = 0
    for index, sentence in ranked:
        extra = len(sentence) + (1 if chosen else 0)
        if chosen and used + extra > max_chars:
            continue
        if not chosen and len(sentence) > max_chars:
            sentence = sentence[:max_chars].rstrip() + "…"
            extra = len(sentence)
        chosen.append((index, sentence))
        used += extra
        if used >= max_chars:
            break
    if not chosen:
        return document

    metadata = dict(document.metadata)
    metadata["context_compressed"] = True
    metadata["original_char_count"] = len(original)
    return Document(
        page_content="\n".join(sentence for _index, sentence in sorted(chosen)),
        metadata=metadata,
    )
