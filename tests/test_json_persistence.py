import json
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

try:
    from tests.support_runtime import configure_test_runtime
except ModuleNotFoundError:
    from support_runtime import configure_test_runtime

configure_test_runtime()

from backend.ignored import IgnoredManager
from backend.library import LibraryManager
from backend.settings import AppSettings, SettingsManager
from backend.storage import StorageUnavailableError


class JsonPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.workspace_root = Path(__file__).resolve().parents[1]
        self.temp_dir = TemporaryDirectory(dir=self.workspace_root / "cache")
        self.root = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_missing_files_initialize_defaults(self):
        library = LibraryManager(self.root / "library.json")
        settings = SettingsManager(self.root / "settings.json")
        ignored = IgnoredManager(self.root / "ignored.json")

        self.assertEqual([], library.get_all())
        self.assertEqual("en", settings.get().languages[0])
        self.assertEqual([], ignored.get_all_paths())

    def test_corrupt_authoritative_files_are_preserved_and_unavailable(self):
        cases = (
            ("library.json", LibraryManager, "get_all", []),
            ("settings.json", SettingsManager, "get", AppSettings()),
            ("ignored.json", IgnoredManager, "get_all_paths", []),
        )
        for filename, manager_type, method_name, expected_default in cases:
            with self.subTest(filename=filename):
                path = self.root / filename
                path.write_text('{"unterminated":', encoding="utf-8")
                manager = manager_type(path)
                self.assertFalse(manager.is_available())
                self.assertEqual('{"unterminated":', path.read_text(encoding="utf-8"))
                with self.assertRaises(StorageUnavailableError):
                    getattr(manager, method_name)()

    def test_schema_corruption_does_not_reset_authoritative_files(self):
        library_path = self.root / "library.json"
        library_path.write_text(json.dumps({"/media/a.mkv": []}), encoding="utf-8")
        library = LibraryManager(library_path)
        self.assertFalse(library.is_available())
        self.assertEqual({"/media/a.mkv": []}, json.loads(library_path.read_text(encoding="utf-8")))

        ignored_path = self.root / "ignored.json"
        ignored_path.write_text(json.dumps({"/media/a.mkv": {"added_at": "missing path"}}), encoding="utf-8")
        ignored = IgnoredManager(ignored_path)
        self.assertFalse(ignored.is_available())
        self.assertEqual(
            {"/media/a.mkv": {"added_at": "missing path"}},
            json.loads(ignored_path.read_text(encoding="utf-8")),
        )

    def test_failed_atomic_write_keeps_disk_and_memory_snapshot(self):
        path = self.root / "library.json"
        library = LibraryManager(path)
        library.update_file({"path": "/media/old.mkv", "title": "old"})
        original_disk = path.read_text(encoding="utf-8")

        with patch("backend.storage.os.replace", side_effect=OSError("interrupted replace")):
            with self.assertRaises(StorageUnavailableError):
                library.update_file({"path": "/media/new.mkv", "title": "new"})

        self.assertEqual(original_disk, path.read_text(encoding="utf-8"))
        self.assertEqual([{"path": "/media/old.mkv", "title": "old"}], library.get_all())

    def test_getters_do_not_expose_mutable_internal_state(self):
        library = LibraryManager(self.root / "library.json")
        library.update_file({"path": "/media/a.mkv", "subtitles": [{"path": "/media/a.en.srt"}]})
        item = library.get_all()[0]
        item["title"] = "changed"
        item["subtitles"][0]["path"] = "changed"

        self.assertEqual(
            [{"path": "/media/a.en.srt"}],
            library.get_all()[0]["subtitles"],
        )
        self.assertNotIn("title", library.get_all()[0])

    def test_scoped_concurrent_updates_are_serialized(self):
        library = LibraryManager(self.root / "library.json")

        def add(path):
            library.update_file({"path": path, "title": path})

        threads = [threading.Thread(target=add, args=(f"/media/{index}.mkv",)) for index in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual({f"/media/{index}.mkv" for index in range(8)}, {item["path"] for item in library.get_all()})

    def test_library_lookup_preserves_first_alias_and_isolation_across_mutations(self):
        library = LibraryManager(self.root / "library.json")
        original = {"path": "/media/./A.mkv", "subtitles": [{"language": "en"}]}
        library.update_batch([original, {"path": "/media/A.mkv", "name": "second"}])
        original["subtitles"].clear()
        item = library.get_by_path("/media/A.mkv")
        self.assertEqual("/media/./A.mkv", item["path"])
        item["subtitles"][0]["language"] = "de"
        self.assertEqual("en", library.get_by_path("/media/A.mkv")["subtitles"][0]["language"])
        library.remove_file("/media/./A.mkv")
        self.assertEqual("second", library.get_by_path("/media/./A.mkv")["name"])
        library.move_file("/media/A.mkv", "/media/B.mkv")
        self.assertIsNone(library.get_by_path("/media/A.mkv"))
        self.assertEqual("second", library.get_by_path("/media/B.mkv")["name"])
        library.load()
        self.assertEqual("second", library.get_by_path("/media/B.mkv")["name"])

    def test_bulk_ignore_removes_aliases_in_one_write(self):
        library = LibraryManager(self.root / "library.json")
        library.update_batch([{"path": "/media/" + name} for name in ("./A.mkv", "B.mkv", "C.mkv")])
        revision = library.revision()
        library.remove_paths(["/media/A.mkv", "/media/B.mkv"])
        self.assertEqual(revision + 1, library.revision())
        self.assertEqual([{"path": "/media/C.mkv"}], library.get_all())
        library.remove_paths(["/media/B.mkv"])
        self.assertEqual(revision + 1, library.revision())

    def test_library_unchanged_updates_skip_writes_and_failed_transforms_are_isolated(self):
        library = LibraryManager(self.root / "library.json")
        item = {"path": "/media/A.mkv", "subtitles": [{"language": "en"}]}
        library.update_file(item)
        revision = library.revision()
        with patch("backend.storage.atomic_write_json") as write:
            library.update_file(item)
            library.update_batch([item])
            library.remove_missing([item["path"]], [item["path"]])
            self.assertTrue(library.update_transform(item["path"], lambda row: row))
            write.assert_not_called()
        self.assertEqual(revision, library.revision())

        def mutate(row):
            row["subtitles"].clear()
            return row

        with patch("backend.storage.os.replace", side_effect=OSError("interrupted")):
            with self.assertRaises(StorageUnavailableError):
                library.update_transform(item["path"], mutate)
        self.assertEqual([item], library.get_all())
        self.assertEqual(revision, library.revision())

    def test_settings_models_are_copy_safe(self):
        settings = SettingsManager(self.root / "settings.json")
        settings.save(AppSettings(languages=["en"]))

        first = settings.get()
        first.languages.append("sl")
        self.assertEqual(["en"], settings.get().languages)

        settings.update(languages=settings.get().languages + ["sl"])
        self.assertEqual(["en", "sl"], settings.get().languages)

    def test_settings_and_ignored_write_failures_keep_disk_and_memory(self):
        settings_path = self.root / "settings.json"
        settings = SettingsManager(settings_path)
        settings.save(AppSettings(languages=["en"]))
        settings_disk = settings_path.read_text(encoding="utf-8")

        ignored_path = self.root / "ignored.json"
        ignored = IgnoredManager(ignored_path)
        ignored.add("/media/existing.mkv")
        ignored_disk = ignored_path.read_text(encoding="utf-8")

        with patch("backend.storage.os.replace", side_effect=OSError("replace failed")):
            with self.assertRaises(StorageUnavailableError):
                settings.update(languages=["sl"])
            with self.assertRaises(StorageUnavailableError):
                ignored.add("/media/new.mkv")

        self.assertEqual(settings_disk, settings_path.read_text(encoding="utf-8"))
        self.assertEqual(["en"], settings.get().languages)
        self.assertEqual(ignored_disk, ignored_path.read_text(encoding="utf-8"))
        self.assertEqual(["/media/existing.mkv"], ignored.get_all_paths())

        # A failed replace is retryable: the manager stays readable and a
        # later successful save clears the diagnostic.
        self.assertTrue(settings.storage_status()["available"])
        self.assertEqual("the persisted JSON could not be saved", settings.storage_status()["last_save_error"])
        settings.update(languages=["sl"])
        self.assertIsNone(settings.storage_status()["last_save_error"])
        self.assertEqual(["sl"], settings.get().languages)

    def test_settings_read_modify_write_updates_keep_both_scopes(self):
        settings = SettingsManager(self.root / "settings.json")

        def update_delay():
            settings.update(delay_between_downloads=2.0)

        def update_batch_size():
            settings.update(scan_batch_size=25)

        threads = [threading.Thread(target=update_delay), threading.Thread(target=update_batch_size)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        current = settings.get()
        self.assertEqual(2.0, current.delay_between_downloads)
        self.assertEqual(25, current.scan_batch_size)


if __name__ == "__main__":
    unittest.main()
