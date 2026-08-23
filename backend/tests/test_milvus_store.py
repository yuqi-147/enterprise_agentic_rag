from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from app.rag.vectorstores.milvus_store import delete_document_vectors


class DeleteDocumentVectorsTests(TestCase):
    def test_deletes_from_dense_and_hybrid_collections(self) -> None:
        client = Mock()
        client.has_collection.return_value = True
        settings = SimpleNamespace(
            milvus_uri="http://milvus.test",
            milvus_collection="documents_dense",
            milvus_hybrid_collection="documents_hybrid",
        )

        with (
            patch(
                "app.rag.vectorstores.milvus_store.get_settings",
                return_value=settings,
            ),
            patch(
                "app.rag.vectorstores.milvus_store.MilvusClient",
                return_value=client,
            ),
        ):
            delete_document_vectors(document_id="document-1")

        deleted_collections = {
            call.kwargs["collection_name"]
            for call in client.delete.call_args_list
        }
        self.assertEqual(
            deleted_collections,
            {"documents_dense", "documents_hybrid"},
        )
        for call in client.delete.call_args_list:
            self.assertEqual(
                call.kwargs["filter"],
                'document_id == "document-1"',
            )
