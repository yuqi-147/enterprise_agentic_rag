from pathlib import Path

from langchain_core.documents import Document
from app.rag.parsers.document_parser import (
    UnsupportedDocumentTypeError,
    parse_document,
)


def load_document(file_path: Path) -> list[Document]:
    """兼容旧调用方，将统一元素投影为 LangChain 文档。"""

    documents = parse_document(file_path).to_langchain_documents()

    for document in documents:
        document.metadata["filename"] = file_path.name
        document.metadata["file_type"] = suffix

        document.metadata.setdefault("page_number", None)

    return documents
