from pathlib import Path

from langchain_core.documents import Document
from langchain_community.document_loaders import (
    Docx2txtLoader,
    PyPDFLoader,
    TextLoader,
)


class UnsupportedDocumentTypeError(ValueError):
    """上传了系统暂不支持的文件类型。"""


def load_document(file_path: Path) -> list[Document]:
    suffix = file_path.suffix.lower()

    if suffix == ".pdf":
        loader = PyPDFLoader(str(file_path))

    elif suffix == ".docx":
        loader = Docx2txtLoader(str(file_path))


    elif suffix == ".md":
        loader = TextLoader(
            str(file_path),
            encoding="utf-8",
            autodetect_encoding=True,
        )

    else:
        raise UnsupportedDocumentTypeError(
            f"暂不支持该文件类型：{suffix}"
        )

    documents = loader.load()

    for document in documents:
        document.metadata["filename"] = file_path.name
        document.metadata["file_type"] = suffix

        # PyPDFLoader 的 page 从 0 开始，转换成用户习惯的 1 开始
        if "page" in document.metadata:
            document.metadata["page_number"] = (
                document.metadata["page"] + 1
            )
        else:
            document.metadata["page_number"] = None

    return documents