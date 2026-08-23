from unittest import TestCase

from app.rag.embeddings.embedding_model import BatchedDashScopeEmbeddings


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
