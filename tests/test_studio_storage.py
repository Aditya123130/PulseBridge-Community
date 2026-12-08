"""Rooted immutable capture evidence; no arbitrary browser paths."""

from pathlib import Path
import os, tempfile, unittest
from unittest.mock import patch
from pi.studio_storage import CaptureCatalog
from pi.studio_models import StudioError, json_value


class StudioStorageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        (self.root / "sample.jsonl").write_bytes(b"original")

    def catalog(self):
        result = CaptureCatalog(self.root)
        self.addCleanup(result.close)
        return result

    def test_private_snapshot_preserves_exact_bytes_and_cleans(self):
        catalog = self.catalog()
        item = catalog.items()[0]
        self.assertEqual(set(item), {"id", "name"})
        with catalog.snapshot(item["id"]) as source:
            path = source.path
            self.assertEqual(path.read_bytes(), b"original")
            self.assertNotEqual(path.parent, self.root)
            self.assertEqual(
                source.sha256,
                "0682c5f2076f099c34cfdd15a9e063849ed437a49677e6fcc5b4198c76575be5",
            )
        self.assertFalse(path.exists())
        self.assertEqual((self.root / "sample.jsonl").read_bytes(), b"original")

    def test_unknown_and_traversal_ids_rejected(self):
        catalog = self.catalog()
        for value in ("../outside", "/etc/passwd", "", None, True):
            with self.subTest(value=value), self.assertRaises(StudioError):
                catalog.snapshot(value)

    def test_symlink_leaf_never_catalogued_or_followed(self):
        outside = self.root.parent / (self.root.name + "-outside")
        outside.write_bytes(b"private")
        self.addCleanup(outside.unlink)
        (self.root / "link").symlink_to(outside)
        catalog = self.catalog()
        self.assertEqual([x["name"] for x in catalog.items()], ["sample.jsonl"])

    def test_root_symlink_rejected(self):
        link = self.root.parent / (self.root.name + "-link")
        link.symlink_to(self.root, target_is_directory=True)
        self.addCleanup(link.unlink)
        with self.assertRaises(StudioError):
            CaptureCatalog(link)

    def test_replaced_and_edited_file_rejects_stale_catalog_identity(self):
        catalog = self.catalog()
        identity = catalog.items()[0]["id"]
        (self.root / "sample.jsonl").write_bytes(b"changed")
        with self.assertRaises(StudioError):
            catalog.snapshot(identity)

    def test_anchor_survives_root_path_replacement(self):
        catalog = self.catalog()
        identity = catalog.items()[0]["id"]
        old = self.root.parent / (self.root.name + "-old")
        self.root.rename(old)
        self.root.mkdir()
        self.addCleanup(lambda: __import__("shutil").rmtree(old))
        (self.root / "sample.jsonl").write_bytes(b"new file")
        with catalog.snapshot(identity) as source:
            self.assertEqual(source.path.read_bytes(), b"original")

    def test_size_and_catalog_bounds(self):
        with (self.root / "large").open("wb") as f:
            f.truncate(32 * 1024 * 1024 + 1)
        catalog = self.catalog()
        large = next(i for i in catalog.items() if i["name"] == "large")
        with self.assertRaises(StudioError):
            catalog.snapshot(large["id"])
        for index in range(17):
            (self.root / str(index)).touch()
        with self.assertRaises(StudioError):
            CaptureCatalog(self.root)

    def test_closed_catalog_is_not_reusable_and_close_idempotent(self):
        catalog = self.catalog()
        identity = catalog.items()[0]["id"]
        catalog.close()
        catalog.close()
        with self.assertRaises(StudioError):
            catalog.snapshot(identity)

    def test_json_projection_preserves_large_integer_precision(self):
        self.assertEqual(
            json_value({"x": (1 << 64) - 1, "n": -(1 << 63)}),
            {"x": str((1 << 64) - 1), "n": str(-(1 << 63))},
        )
        with self.assertRaises(ValueError):
            json_value(object())
        with self.assertRaises(ValueError):
            json_value(float("nan"))

    def test_fdopen_allocation_failure_closes_owned_file_descriptor(self):
        catalog = self.catalog()
        key = catalog.items()[0]["id"]
        before = len(os.listdir("/proc/self/fd"))
        with patch("pi.studio_storage.os.fdopen", side_effect=OSError("injected")):
            with self.assertRaises(StudioError):
                catalog.snapshot(key)
        self.assertEqual(len(os.listdir("/proc/self/fd")), before)

    def test_json_mapping_never_invokes_custom_key_string_conversion(self):
        called = []

        class Key:
            def __str__(self):
                called.append(True)
                return "unsafe"

        with self.assertRaises(ValueError):
            json_value({Key(): 1})
        self.assertEqual(called, [])


class StudioStorageOwnershipTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        (self.root / "source").write_bytes(b"original")
        self.catalog = CaptureCatalog(self.root)
        self.addCleanup(self.catalog.close)
        self.key = self.catalog.items()[0]["id"]

    def test_returned_snapshots_hold_four_slots_until_successful_close(self):
        copies = [self.catalog.snapshot(self.key) for _ in range(4)]
        try:
            with self.assertRaises(StudioError) as error:
                self.catalog.snapshot(self.key)
            self.assertEqual(error.exception.code, "capture_owner_limit")
            self.assertEqual(self.catalog.pending_cleanup, 0)
            self.catalog.sweep()
            self.assertTrue(all(item.path.exists() for item in copies))
            copies[0].close()
            with self.catalog.snapshot(self.key) as item:
                self.assertEqual(item.path.read_bytes(), b"original")
        finally:
            for item in copies:
                item.close()

    def test_source_close_failure_is_structured_and_retry_owned(self):
        original = os.fdopen
        wrappers = []

        class Wrapper:
            fail = True

            def __init__(self, *args, **kwargs):
                self.file = original(*args, **kwargs)
                wrappers.append(self)

            def fileno(self):
                return self.file.fileno()

            def read(self, n):
                return self.file.read(n)

            def close(self):
                if self.fail:
                    raise OSError("private/path/close")
                self.file.close()

        with patch("pi.studio_storage.os.fdopen", Wrapper):
            with self.assertRaises(StudioError) as error:
                self.catalog.snapshot(self.key)
        self.assertEqual(error.exception.code, "capture_cleanup_pending")
        self.assertNotIn("private", str(error.exception))
        self.assertEqual(self.catalog.pending_cleanup, 1)
        Wrapper.fail = False
        self.catalog.sweep()
        self.assertEqual(self.catalog.pending_cleanup, 0)
        self.assertTrue(wrappers[0].file.closed)

    def test_copy_failure_cleanup_failure_retained_and_retryable(self):
        with patch.object(Path, "open", side_effect=OSError("private/copy")):
            with patch.object(
                tempfile.TemporaryDirectory,
                "cleanup",
                side_effect=OSError("private/cleanup"),
            ):
                with self.assertRaises(StudioError) as error:
                    self.catalog.snapshot(self.key)
        self.assertEqual(error.exception.code, "capture_cleanup_pending")
        self.assertEqual(self.catalog.pending_cleanup, 1)
        self.catalog.sweep()
        self.assertEqual(self.catalog.pending_cleanup, 0)
        with self.catalog.snapshot(self.key) as item:
            self.assertEqual(item.path.read_bytes(), b"original")

    def test_failed_cleanup_exhaustion_rejects_work_until_retry(self):
        with patch.object(Path, "open", side_effect=OSError("copy")):
            with patch.object(
                tempfile.TemporaryDirectory, "cleanup", side_effect=OSError("cleanup")
            ):
                for _ in range(4):
                    with self.assertRaises(StudioError):
                        self.catalog.snapshot(self.key)
                self.assertEqual(self.catalog.pending_cleanup, 4)
                with self.assertRaises(StudioError) as error:
                    self.catalog.snapshot(self.key)
                self.assertEqual(error.exception.code, "capture_owner_limit")
        self.catalog.sweep()
        self.assertEqual(self.catalog.pending_cleanup, 0)

    def test_snapshot_close_failure_retains_slot_and_catalog_close_retries(self):
        item = self.catalog.snapshot(self.key)
        path = item.path
        with patch.object(
            tempfile.TemporaryDirectory, "cleanup", side_effect=OSError("private")
        ):
            with self.assertRaises(StudioError):
                item.close()
            with self.assertRaises(StudioError) as error:
                self.catalog.close()
            self.assertEqual(error.exception.code, "capture_cleanup_pending")
        self.assertEqual(self.catalog.pending_cleanup, 1)
        self.catalog.sweep()
        self.catalog.close()
        self.assertFalse(path.exists())
        self.assertEqual(self.catalog.pending_cleanup, 0)

    def test_anchored_open_is_serialized_with_close_and_copy_retains_directory(self):
        from concurrent.futures import ThreadPoolExecutor
        import threading

        entered = threading.Event()
        release_open = threading.Event()
        copying = threading.Event()
        release_copy = threading.Event()
        closing = threading.Event()
        original = os.open
        open_file = Path.open

        def opening(*args, **kwargs):
            if kwargs.get("dir_fd") is not None:
                entered.set()
                if not release_open.wait(5):
                    raise AssertionError("open gate timed out")
            return original(*args, **kwargs)

        def open_target(path, mode="r", *args, **kwargs):
            if mode == "xb":
                copying.set()
                if not release_copy.wait(5):
                    raise AssertionError("copy gate timed out")
            return open_file(path, mode, *args, **kwargs)

        def close_catalog():
            closing.set()
            with self.assertRaises(StudioError) as error:
                self.catalog.close()
            self.assertEqual(error.exception.code, "capture_cleanup_pending")

        with (
            ThreadPoolExecutor(max_workers=2) as pool,
            patch("pi.studio_storage.os.open", opening),
            patch.object(Path, "open", open_target),
        ):
            pending = pool.submit(self.catalog.snapshot, self.key)
            try:
                self.assertTrue(entered.wait(5))
                close = pool.submit(close_catalog)
                self.assertTrue(closing.wait(5))
                self.assertFalse(close.done())
                release_open.set()
                self.assertTrue(copying.wait(5))
                close.result(5)
            finally:
                release_open.set()
                release_copy.set()
            item = pending.result(5)
        self.addCleanup(item.close)
        self.assertEqual(item.path.read_bytes(), b"original")
        item.close()
        self.catalog.close()

    def test_close_after_handoff_reclaims_completed_snapshots(self):
        items = [self.catalog.snapshot(self.key) for _ in range(4)]
        self.catalog.close()
        self.catalog.close()
        with self.assertRaises(StudioError) as error:
            self.catalog.snapshot(self.key)
        self.assertEqual(error.exception.code, "catalog_closed")
        for item in items:
            self.assertFalse(item.path.parent.exists())
            item.close()
        self.assertEqual(self.catalog.pending_cleanup, 0)

    def test_close_claim_does_not_follow_an_inflight_copy_into_handoff(self):
        from concurrent.futures import ThreadPoolExecutor
        import threading

        fd_count = len(os.listdir("/proc/self/fd"))
        copying = threading.Event()
        release_copy = threading.Event()
        close_unlocked = threading.Event()
        release_close = threading.Event()
        open_file = Path.open
        lock = self.catalog._lock

        def open_target(path, mode="r", *args, **kwargs):
            if mode == "xb":
                copying.set()
                if not release_copy.wait(5):
                    raise AssertionError("copy gate timed out")
            return open_file(path, mode, *args, **kwargs)

        class AdmissionGate:
            def __enter__(self):
                return lock.__enter__()

            def __exit__(self, *args):
                lock.__exit__(*args)
                if threading.current_thread().name.startswith("catalog-close"):
                    if not close_unlocked.is_set():
                        close_unlocked.set()
                        if not release_close.wait(5):
                            raise AssertionError("close gate timed out")

        with (
            ThreadPoolExecutor(max_workers=1) as copies,
            ThreadPoolExecutor(max_workers=1, thread_name_prefix="catalog-close") as closes,
            patch.object(Path, "open", open_target),
            patch.object(self.catalog, "_lock", AdmissionGate()),
        ):
            pending = copies.submit(self.catalog.snapshot, self.key)
            try:
                self.assertTrue(copying.wait(5))
                closing = closes.submit(self.catalog.close)
                self.assertTrue(close_unlocked.wait(5))
                release_copy.set()
                item = pending.result(5)
                self.addCleanup(item.close)
            finally:
                release_copy.set()
                release_close.set()
            with self.assertRaises(StudioError) as error:
                closing.result(5)
            self.assertEqual(error.exception.code, "capture_cleanup_pending")
        self.assertEqual(item.path.read_bytes(), b"original")
        item.close()
        self.assertFalse(item.path.parent.exists())
        self.catalog.close()
        self.assertEqual(self.catalog.pending_cleanup, 0)
        self.assertEqual(len(os.listdir("/proc/self/fd")), fd_count - 1)

    def test_snapshot_disposal_is_claimed_once_during_catalog_sweep(self):
        from concurrent.futures import ThreadPoolExecutor
        import threading

        item = self.catalog.snapshot(self.key)
        self.addCleanup(item.close)
        entered = threading.Event()
        release = threading.Event()
        cleanup = item._temporary.cleanup

        def dispose():
            entered.set()
            if not release.wait(5):
                raise AssertionError("cleanup gate timed out")
            cleanup()

        with ThreadPoolExecutor(max_workers=1) as pool, patch.object(
            item._temporary, "cleanup", side_effect=dispose
        ) as mocked:
            closing = pool.submit(item.close)
            try:
                self.assertTrue(entered.wait(5))
                self.catalog.sweep()
                with self.assertRaises(StudioError) as error:
                    self.catalog.close()
                self.assertEqual(error.exception.code, "capture_cleanup_pending")
                with self.assertRaises(StudioError):
                    item.close()
            finally:
                release.set()
            closing.result(5)
            mocked.assert_called_once_with()
        self.assertFalse(item.path.parent.exists())
        self.catalog.close()
        self.assertEqual(self.catalog.pending_cleanup, 0)

    def test_target_close_failure_keeps_descriptor_owned_until_sweep(self):
        original = Path.open
        wrappers = []

        class Target:
            fail = True

            def __init__(self, file):
                self.file = file
                wrappers.append(self)

            def write(self, data):
                return self.file.write(data)

            def close(self):
                if self.fail:
                    raise OSError("private/target-close")
                self.file.close()

        def opening(path, *args, **kwargs):
            return Target(original(path, *args, **kwargs))

        with patch.object(Path, "open", opening):
            with self.assertRaises(StudioError) as error:
                self.catalog.snapshot(self.key)
        self.assertEqual(error.exception.code, "capture_cleanup_pending")
        self.assertEqual(self.catalog.pending_cleanup, 1)
        self.assertFalse(wrappers[0].file.closed)
        Target.fail = False
        self.catalog.sweep()
        self.assertTrue(wrappers[0].file.closed)
        self.assertEqual(self.catalog.pending_cleanup, 0)

    def test_exact_byte_limit_accepts_boundary_and_rejects_one_less(self):
        with patch("pi.studio_storage.MAX_FILE_BYTES", 8):
            with self.catalog.snapshot(self.key) as item:
                self.assertEqual(item.path.read_bytes(), b"original")
        with patch("pi.studio_storage.MAX_FILE_BYTES", 7):
            with self.assertRaises(StudioError) as error:
                self.catalog.snapshot(self.key)
        self.assertEqual(
            (error.exception.code, error.exception.status), ("capture_limit", 413)
        )
        self.assertEqual(self.catalog.pending_cleanup, 0)


if __name__ == "__main__":
    unittest.main()
