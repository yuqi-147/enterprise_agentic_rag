"""PaddleOCR v3 客户端；生产环境优先调用独立 OCR 服务。"""

from __future__ import annotations

import json
from functools import lru_cache
from http.client import RemoteDisconnected
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from app.core.config import get_settings


@lru_cache
def _get_pipeline():
    try:
        from paddleocr import PaddleOCR
    except ImportError as error:
        raise RuntimeError("PaddleOCR 运行时未安装") from error
    return PaddleOCR(
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_textline_orientation=False,
    )


def recognize_page(image_bytes: bytes) -> str:
    return recognize_image(image_bytes, extension="png")


def recognize_image(image_bytes: bytes, *, extension: str) -> str:
    """识别图片；生产环境走 OCR 服务，本地环境可走进程内 PaddleOCR。"""

    settings = get_settings()
    if settings.ocr_service_url:
        return _recognize_remote(
            image_bytes,
            extension=extension,
            service_url=settings.ocr_service_url,
            timeout_seconds=settings.ocr_request_timeout_seconds,
        )

    return _recognize_local(image_bytes, extension=extension)


def _recognize_remote(
    image_bytes: bytes,
    *,
    extension: str,
    service_url: str,
    timeout_seconds: int,
) -> str:
    suffix = extension.lstrip(".").lower() or "png"
    endpoint = f"{service_url.rstrip('/')}/v1/recognize?{urlencode({'extension': suffix})}"
    request = Request(
        endpoint,
        data=image_bytes,
        headers={"Content-Type": "application/octet-stream"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout_seconds) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (
        URLError,
        TimeoutError,
        RemoteDisconnected,
        OSError,
        json.JSONDecodeError,
    ) as error:
        raise RuntimeError(f"OCR 服务不可用：{error}") from error

    text = payload.get("text") if isinstance(payload, dict) else None
    if not isinstance(text, str):
        raise RuntimeError("OCR 服务返回了无效响应")
    return text


def _recognize_local(image_bytes: bytes, *, extension: str) -> str:
    """调用 PP-OCRv5，并兼容 Result.json 的对象或字符串形式。"""

    suffix = f".{extension.lstrip('.').lower()}"
    with TemporaryDirectory(prefix="enterprise-rag-ocr-") as directory:
        image_path = Path(directory) / f"input{suffix}"
        image_path.write_bytes(image_bytes)
        results = _get_pipeline().predict(input=str(image_path))
        texts: list[str] = []
        for result in results:
            texts.extend(_result_texts(result))
    return "\n".join(text for text in texts if text)


def _result_texts(result) -> list[str]:
    payload = getattr(result, "json", result)
    if callable(payload):
        payload = payload()
    if isinstance(payload, str):
        payload = json.loads(payload)
    if not isinstance(payload, dict):
        return []
    result_data = payload.get("res", payload)
    texts = result_data.get("rec_texts")
    if isinstance(texts, list):
        return [str(text) for text in texts]
    text = result_data.get("rec_text")
    return [str(text)] if text else []
