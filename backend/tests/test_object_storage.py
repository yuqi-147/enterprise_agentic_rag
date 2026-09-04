from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from app.storage.object_storage import (
    LocalObjectStorage,
    ObjectStorageError,
    build_document_object_key,
)


class LocalObjectStorageTests(TestCase):
    def test_round_trip_uses_versioned_key(self) -> None:
        with TemporaryDirectory() as directory:
            storage = LocalObjectStorage(Path(directory))
            key = build_document_object_key(
                tenant_id="company_a",
                document_id="d1",
                version_id="v2",
                suffix=".PDF",
            )
            uri = storage.put_bytes(
                object_key=key,
                content=b"pdf bytes",
                content_type="application/pdf",
            )

            self.assertEqual(
                uri,
                "local://tenants/company_a/documents/d1/versions/v2/original.pdf",
            )
            self.assertEqual(storage.read_bytes(uri), b"pdf bytes")
            storage.delete(uri)
            self.assertFalse((Path(directory) / key).exists())

    def test_rejects_object_key_outside_root(self) -> None:
        with TemporaryDirectory() as directory:
            storage = LocalObjectStorage(Path(directory))
            with self.assertRaises(ObjectStorageError):
                storage.put_bytes(
                    object_key="../../outside.pdf",
                    content=b"unsafe",
                    content_type="application/pdf",
                )
