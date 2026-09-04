from unittest import TestCase
from unittest.mock import patch
from http.client import RemoteDisconnected

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import app.models  # noqa: F401: register ORM models
from app.db.session import Base
from app.rag.embeddings.embedding_model import (
    BatchedDashScopeEmbeddings,
    CachedEmbeddings,
)


class FakeDashScopeEmbeddings:
    """不调用外部接口的 Embedding 测试替身。"""

    def __init__(self) -> None:
        self.batches: list[list[str]] = []

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self.batches.append(texts)
        return [[float(int(text.split("-")[1]))] for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return [float(len(text))]


class BatchedDashScopeEmbeddingsTests(TestCase):
    def test_splits_large_document_list_and_preserves_order(self) -> None:
        client = FakeDashScopeEmbeddings()
        model = BatchedDashScopeEmbeddings(client, batch_size=20)  # type: ignore[arg-type]
        texts = [f"text-{index}" for index in range(45)]

        embeddings = model.embed_documents(texts)

        self.assertEqual([len(batch) for batch in client.batches], [20, 20, 5])
        self.assertEqual(embeddings, [[float(index)] for index in range(45)])

    def test_delegates_single_query(self) -> None:
        model = BatchedDashScopeEmbeddings(
            FakeDashScopeEmbeddings(),  # type: ignore[arg-type]
            batch_size=20,
        )

        self.assertEqual(model.embed_query("检索问题"), [4.0])

    def test_retries_transient_remote_disconnect_for_one_batch(self) -> None:
        class FlakyEmbeddings(FakeDashScopeEmbeddings):
            def __init__(self) -> None:
                super().__init__()
                self.attempts = 0

            def embed_documents(self, texts: list[str]) -> list[list[float]]:
                self.attempts += 1
                if self.attempts == 1:
                    raise RemoteDisconnected(
                        "Remote end closed connection without response"
                    )
                return super().embed_documents(texts)

        client = FlakyEmbeddings()
        model = BatchedDashScopeEmbeddings(
            client,  # type: ignore[arg-type]
            batch_size=5,
            max_retries=2,
            retry_base_seconds=0,
        )

        with patch("app.rag.embeddings.embedding_model.sleep") as mocked_sleep:
            self.assertEqual(model.embed_documents(["text-1"]), [[1.0]])

        self.assertEqual(client.attempts, 2)
        mocked_sleep.assert_called_once_with(0)


class CachedEmbeddingsTests(TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)

    def tearDown(self) -> None:
        self.engine.dispose()

    def test_reuses_normalized_content_across_calls_and_within_batch(self) -> None:
        class CountingEmbeddings:
            def __init__(self) -> None:
                self.calls: list[list[str]] = []

            def embed_documents(self, texts: list[str]) -> list[list[float]]:
                self.calls.append(texts)
                return [[float(len(text))] for text in texts]

            def embed_query(self, text: str) -> list[float]:
                return [float(len(text))]

        client = CountingEmbeddings()
        model = CachedEmbeddings(
            client,  # type: ignore[arg-type]
            model_version="embedding-v1",
            session_factory=lambda: Session(self.engine),
        )

        first = model.embed_documents(["Alpha", " alpha ", "Beta"])
        second = model.embed_documents(["ALPHA", "Beta"])

        self.assertEqual(client.calls, [["Alpha", "Beta"]])
        self.assertEqual(first, [[5.0], [5.0], [4.0]])
        self.assertEqual(second, [[5.0], [4.0]])
