"""仅供 Docker OCR 服务使用的最小 HTTP 入口。

服务仅加入内部 Docker 网络，接收原始图片字节并返回 OCR 文本；不保存上传内容。
HTTPServer 采用单请求执行，避免 3.5GB 内存机器上并发 OCR 争抢 CPU/内存。
"""

from __future__ import annotations

import json
import os
from functools import lru_cache
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlparse


MAX_IMAGE_BYTES = 30 * 1024 * 1024
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "bmp", "tiff", "tif"}


@lru_cache
def get_pipeline():
    from paddleocr import PaddleOCR

    return PaddleOCR(
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_textline_orientation=False,
    )


def recognize(image_bytes: bytes, extension: str) -> str:
    suffix = extension.lower().lstrip(".")
    if suffix not in ALLOWED_EXTENSIONS:
        raise ValueError(f"不支持的图片格式：{suffix}")

    with TemporaryDirectory(prefix="enterprise-rag-ocr-") as directory:
        image_path = Path(directory) / f"input.{suffix}"
        image_path.write_bytes(image_bytes)
        results = get_pipeline().predict(input=str(image_path))
        texts: list[str] = []
        for result in results:
            texts.extend(result_texts(result))
    return "\n".join(text for text in texts if text)


def result_texts(result: object) -> list[str]:
    payload = getattr(result, "json", result)
    if callable(payload):
        payload = payload()
    if isinstance(payload, str):
        payload = json.loads(payload)
    if not isinstance(payload, dict):
        return []
    data = payload.get("res", payload)
    if not isinstance(data, dict):
        return []
    texts = data.get("rec_texts")
    if isinstance(texts, list):
        return [str(text) for text in texts]
    text = data.get("rec_text")
    return [str(text)] if text else []


class OcrRequestHandler(BaseHTTPRequestHandler):
    server_version = "enterprise-rag-ocr/1"

    def do_GET(self) -> None:  # noqa: N802 - http.server 约定的方法名
        if urlparse(self.path).path == "/health":
            self.send_json(HTTPStatus.OK, {"status": "ok"})
            return
        self.send_json(HTTPStatus.NOT_FOUND, {"detail": "not found"})

    def do_POST(self) -> None:  # noqa: N802 - http.server 约定的方法名
        parsed = urlparse(self.path)
        if parsed.path != "/v1/recognize":
            self.send_json(HTTPStatus.NOT_FOUND, {"detail": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if not 0 < length <= MAX_IMAGE_BYTES:
            self.send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"detail": "图片为空或超过 30MB"})
            return

        extension = parse_qs(parsed.query).get("extension", ["png"])[0]
        try:
            text = recognize(self.rfile.read(length), extension)
        except ValueError as error:
            self.send_json(HTTPStatus.BAD_REQUEST, {"detail": str(error)})
        except Exception as error:  # OCR 模型/损坏文件错误要返回给调用方，并保留容器进程
            self.log_error("OCR failed: %s", error)
            self.send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"detail": "OCR 处理失败"})
        else:
            self.send_json(HTTPStatus.OK, {"text": text})

    def send_json(self, status: HTTPStatus, payload: dict[str, object]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main() -> None:
    # 首次启动先下载/加载模型；健康检查只在模型就绪后才会通过。
    if os.getenv("OCR_PRELOAD_MODEL", "true").lower() in {"1", "true", "yes"}:
        get_pipeline()
    port = int(os.getenv("OCR_PORT", "8080"))
    HTTPServer(("0.0.0.0", port), OcrRequestHandler).serve_forever()


if __name__ == "__main__":
    main()
