import io
import json
import logging
import copy
import socket
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from xmlrpc.client import Fault, ServerProxy, Transport, loads

from tests.support_runtime import configure_test_runtime

configure_test_runtime()

import subliminal.core as subliminal_core
import requests
from subliminal.exceptions import AuthenticationError, DownloadLimitExceeded
from subliminal.utils import handle_exception

from backend import main
from backend.settings import AppSettings
from execution import download_subtitles
from execution import provider_diagnostics as diagnostics


class _FakeProvider:
    def __init__(self, behavior="empty"):
        self.behavior = behavior
        self.calls = 0

    def initialize(self):
        if self.behavior == "init_error":
            raise AuthenticationError("bad username")

    def terminate(self):
        return None

    def list_subtitles(self, video, languages):
        self.calls += 1
        if self.behavior == "rate_limit":
            raise DownloadLimitExceeded("HTTP 429")
        if self.behavior == "search_error":
            raise RuntimeError("upstream failed")
        return []


class _FakePlugin:
    def __init__(self, provider, supported=None, media=True):
        self.provider = provider
        self.supported = supported
        self.media = media

    def __call__(self, **kwargs):
        return self.provider

    def check(self, video):
        return self.media

    def check_languages(self, languages):
        return set(languages) if self.supported is None else set(languages) & set(self.supported)


class _FakeManager:
    def __init__(self, plugin):
        self.entry = SimpleNamespace(plugin=plugin)

    def __getitem__(self, name):
        return self.entry


class ProviderDiagnosticsTests(unittest.TestCase):
    def test_legacy_opensubtitles_closes_transport_locally_even_when_logout_fails(self):
        class OfflineTransport(Transport):
            def request(self, host, handler, body, verbose=False):
                args, method = loads(body)
                calls.append((method, args))
                if method != "LogOut" or fail_logout:
                    raise Fault(-32601, method)
                return ({"status": "200 OK"},)

            def close(self):
                calls.append("closed")

        for name in ("opensubtitles", "opensubtitlesvip"):
            for fail_logout in (False, True):
                with self.subTest(name=name, fail_logout=fail_logout):
                    calls = []
                    plugin = subliminal_core.provider_manager[name].plugin
                    with mock.patch.object(plugin, "initialize"), \
                            mock.patch.object(subliminal_core, "handle_exception") as report, \
                            diagnostics.DiagnosticProviderPool(providers=[name]) as pool:
                        provider = pool[name]._provider
                        provider.server = ServerProxy("https://offline.invalid", OfflineTransport())
                        provider.token = "session"
                    self.assertEqual([("LogOut", ("session",)), "closed"], calls)
                    self.assertIsNone(provider.token)
                    self.assertEqual(int(fail_logout), report.call_count)
                    self.assertFalse(pool.initialized_providers)

    def test_no_inter_item_delay_only_when_strict_selection_has_no_providers(self):
        config = dict(paths=["a.mkv", "b.mkv", "c.mkv"], languages=["en"], providers=[],
                      strict_provider_selection=True, delay_seconds=1)
        with mock.patch.object(download_subtitles, "configure_provider_cache"), \
                mock.patch.object(download_subtitles.time, "sleep") as sleep:
            result = download_subtitles.download_batch(config)
            self.assertEqual(config["paths"], [item["path"] for item in result["results"]])
            self.assertTrue(all(item["status"] == "no_result" for item in result["results"]))
            sleep.assert_not_called()
            with mock.patch.object(download_subtitles, "resolve_providers", return_value=(["fake"], ["fake"])), \
                    mock.patch.object(download_subtitles, "download_subtitle", return_value={"status": "no_result"}):
                download_subtitles.download_batch(config)
            self.assertEqual([mock.call(1), mock.call(1)], sleep.call_args_list)

    def test_cache_initialization_is_idempotent(self):
        self.assertTrue(diagnostics.configure_provider_cache())
        self.assertTrue(diagnostics.configure_provider_cache())
        from subliminal.cache import region

        calls = []

        @region.cache_on_arguments()
        def decorated(value):
            calls.append(value)
            return value * 2

        self.assertEqual(4, decorated(2))
        self.assertEqual(4, decorated(2))
        self.assertEqual([2], calls)

    def test_classification_and_redaction_are_sanitized(self):
        error = AuthenticationError("https://user:secret@example.test/api?token=abc")
        payload = diagnostics.sanitize_error(error, stage="search", secrets=["secret", "abc"])
        self.assertEqual("authentication", payload["kind"])
        self.assertNotIn("secret", payload["error"])
        self.assertNotIn("abc", payload["error"])
        header = diagnostics.redact_text("Authorization: Bearer secret-token", ["secret-token"])
        self.assertEqual("Authorization: <redacted>", header)
        response = SimpleNamespace(status_code=429)
        self.assertEqual("rate_limit", diagnostics.classify_provider_error(SimpleNamespace(response=response)))
        for status_code in (401, 403):
            self.assertEqual(
                "authentication",
                diagnostics.classify_provider_error(SimpleNamespace(response=SimpleNamespace(status_code=status_code))),
            )
        for status_code in (408, 504):
            self.assertEqual(
                "timeout",
                diagnostics.classify_provider_error(SimpleNamespace(response=SimpleNamespace(status_code=status_code))),
            )

    def test_dns_classification_uses_the_cause_and_hides_search_data(self):
        import requests
        from urllib3.exceptions import MaxRetryError, NameResolutionError

        failed = socket.gaierror(socket.EAI_NONAME, "no address")
        reason = NameResolutionError("invalid.test", None, failed)
        wrapped = requests.ConnectionError(MaxRetryError(None, "/search?keywords=private", reason))
        self.assertEqual("dns", diagnostics.classify_provider_error(failed))
        payload = diagnostics.sanitize_error(wrapped, stage="search")
        self.assertEqual("dns", payload["kind"])
        self.assertNotIn("private", payload["error"])
        record = logging.LogRecord("subliminal", logging.ERROR, "", 0, "Connection error %s", (wrapped,),
                                   (type(wrapped), wrapped, None))
        diagnostics.SecretRedactionFilter().filter(record)
        self.assertEqual(payload["error"], logging.Formatter().format(record))
        try:
            raise failed
        except socket.gaierror:
            try:
                raise ConnectionError("provider connection failed") from None
            except ConnectionError as hidden:
                self.assertEqual("dns", diagnostics.classify_provider_error(hidden))
        self.assertEqual("network", diagnostics.classify_provider_error(ConnectionError("getaddrinfo failed")))
        self.assertEqual("timeout", diagnostics.classify_provider_error(socket.timeout()))
        self.assertEqual("network", diagnostics.classify_provider_error(requests.exceptions.SSLError()))

    def test_dns_failure_pauses_only_broken_provider_until_original_deadline(self):
        now = 1000
        recorder = diagnostics.ProviderDiagnosticsRecorder(["down", "working"], cooldown_seconds=60,
                                                            emit_events=False, clock=lambda: now)
        recorder.record_stage("down", "search", .1, error=socket.gaierror())
        self.assertTrue(recorder.is_cooling_down("down"))
        self.assertFalse(recorder.is_cooling_down("working"))
        now += 20
        summary = recorder.summary()
        self.assertEqual(0, summary["provider_summary"]["down"]["rate_limited"])
        replay = diagnostics.diagnostics_from_events(summary["provider_events"])
        self.assertEqual(1060, replay["provider_diagnostics"]["down"]["cooldown_until"])
        state = main.default_provider_runtime_state()
        with mock.patch.object(main, "provider_runtime_state", state), mock.patch.object(
            main, "save_provider_runtime_state_locked"
        ), mock.patch.object(main.time, "time", side_effect=lambda: now):
            main.update_provider_runtime_after_download(
                strategy_used="balanced", provider_summary=replay["provider_summary"],
                provider_timing_summary=replay["provider_timing_summary"],
                provider_errors={"down": "DNS lookup failed"}, cooldown_skipped={},
                rate_limited_providers=[], cooldown_minutes=1, provider_diagnostics=replay["provider_diagnostics"],
            )
            self.assertEqual((["working"], {"down": 1060}), main.apply_provider_cooldown_filter(["down", "working"], 1))
            self.assertEqual((["down"], {}), main.apply_provider_cooldown_filter(["down"], 0))
            self.assertFalse(state["providers"]["down"]["rate_limited_until"])
            now = 1061
            self.assertFalse(recorder.is_cooling_down("down"))
            self.assertEqual((["down"], {}), main.apply_provider_cooldown_filter(["down"], 1))
        disabled = diagnostics.ProviderDiagnosticsRecorder(cooldown_seconds=0, emit_events=False)
        disabled.record_stage("down", "initialize", .1, error=socket.gaierror())
        self.assertFalse(disabled.is_cooling_down("down"))

    def test_logging_filter_redacts_exception_traceback(self):
        stream = io.StringIO()
        logger = logging.getLogger("provider-diagnostics-test")
        handler = logging.StreamHandler(stream)
        handler.setFormatter(logging.Formatter("%(message)s"))
        handler.addFilter(diagnostics.SecretRedactionFilter(["secret-token"]))
        logger.handlers = [handler]
        logger.propagate = False
        try:
            raise RuntimeError("secret-token upstream failure")
        except RuntimeError:
            logger.exception("provider request failed: secret-token")
        output = stream.getvalue()
        logger.handlers = []
        self.assertNotIn("secret-token", output)
        self.assertIn("upstream failure", output)

    def test_worker_compacts_only_expected_provider_errors_and_preserves_debug(self):
        response = requests.Response()
        response.status_code = 403
        failures = [
            requests.HTTPError("forbidden secret-token", response=response),
            requests.Timeout("timeout secret-token"),
            requests.ConnectionError("reset secret-token"),
            DownloadLimitExceeded("quota secret-token"),
            socket.gaierror("could not resolve /search?keywords=private"),
        ]
        for debug in (False, True):
            with self.subTest(debug=debug):
                stream = io.StringIO()
                handler = logging.StreamHandler(stream)
                handler.setFormatter(logging.Formatter(download_subtitles.SUBLIMINAL_LOG_FORMAT))
                log_filter = diagnostics.SecretRedactionFilter(["secret-token"], debug=debug)
                handler.addFilter(log_filter)
                logger = logging.getLogger("subliminal.utils")
                with mock.patch.object(logger, "handlers", [handler]), mock.patch.object(logger, "propagate", False):
                    for provider in ("first", "second"):
                        for failure in failures:
                            for _ in range(3):
                                try:
                                    raise failure
                                except Exception as exc:
                                    handle_exception(exc, f"Provider {provider}")
                    log_filter.log_repeats(logger)
                    output = stream.getvalue()
                    self.assertNotIn("secret-token", output)
                    self.assertNotIn("private", output)
                    if debug:
                        self.assertEqual(30, output.count("Traceback (most recent call last)"))
                        self.assertNotIn("suppressed", output)
                    else:
                        self.assertNotIn("Traceback", output)
                        self.assertEqual(20, len(output.splitlines()))
                        self.assertEqual(10, output.count("suppressed=2"))
                        self.assertIn("HTTP 403", output)
                        for line in output.splitlines():
                            self.assertTrue(line.startswith("[subliminal] WARNING: Provider "))
                    stream.seek(0)
                    stream.truncate()
                    for failure in (RuntimeError("provider bug"), PermissionError("save failure")):
                        try:
                            raise failure
                        except Exception as exc:
                            handle_exception(exc, "Provider first")
                    self.assertEqual(2, stream.getvalue().count("Traceback (most recent call last)"))

    def test_optional_provider_catalog_and_worker_agree(self):
        from backend import main
        from backend.settings import AppSettings
        catalog = main.build_provider_catalog_payload(AppSettings())
        for name, keys in (("subdl", ["api_key"]), ("titlovi", ["username", "password"])):
            self.assertIn(name, download_subtitles.available_provider_names())
            self.assertIn(name, catalog["available"])
            self.assertNotIn(name, catalog["enabled"])
            self.assertEqual(keys, catalog["requires_credentials"][name])
            self.assertEqual("required", catalog["credential_requirements"][name])
            self.assertEqual({"sl", "en"}, set(catalog["supported_languages"][name]))
        for name in ("addic7ed", "opensubtitles", "opensubtitlescom"):
            self.assertEqual("optional", catalog["credential_requirements"][name])
        self.assertEqual("none", catalog["credential_requirements"]["slopodnapisi"])
        self.assertEqual({"movie": False, "episode": True}, catalog["supports"]["addic7ed"])

    def test_retired_podnapisi_is_migratable_but_never_queried(self):
        from fastapi import HTTPException
        from subliminal.extensions import get_default_providers

        old = AppSettings(providers=["podnapisi", "opensubtitles"])
        catalog = main.build_provider_catalog_payload(old)
        self.assertEqual(["podnapisi"], catalog["enabled_unavailable"])
        self.assertEqual(["opensubtitles"], catalog["enabled"])
        self.assertEqual(["podnapisi", "opensubtitles"], old.providers)
        self.assertNotIn("podnapisi", AppSettings().providers)
        self.assertNotIn("podnapisi", get_default_providers())
        self.assertNotIn("podnapisi", download_subtitles.available_provider_names())
        self.assertFalse(main.build_provider_status_payload(old)["providers"]["podnapisi"]["enabled"])
        self.assertEqual(["opensubtitles"], main.build_download_config([], ["sl"], old)["providers"])
        self.assertEqual(["opensubtitles"], download_subtitles.resolve_providers(old.providers, False)[0])
        self.assertEqual([], download_subtitles.resolve_providers(["PODNAPISI", "missing"], False)[0])
        self.assertEqual({"sl", "en", "hr"}, set(catalog["supported_languages"]["slopodnapisi"]))
        self.assertEqual([], catalog["requires_credentials"]["slopodnapisi"])
        self.assertNotIn("slopodnapisi", catalog["enabled"])
        with mock.patch.object(main, "require_storage_ready"), mock.patch.object(main, "run_download_script") as run:
            with self.assertRaises(HTTPException) as retired:
                main.test_provider(main.ProviderTestRequest(provider="podnapisi", path="fixture.mkv"))
            self.assertEqual(410, retired.exception.status_code)
            run.assert_not_called()
        with mock.patch.object(download_subtitles, "download_subtitle") as download, \
                mock.patch.object(download_subtitles.time, "sleep") as sleep:
            for strict in (False, True):
                result = download_subtitles.download_batch({
                    "paths": ["a.mkv", "b.mkv"], "providers": ["podnapisi"], "strict_provider_selection": strict,
                })
                self.assertEqual({}, result["provider_summary"])
                self.assertIn("Settings", result["results"][0]["error"])
            download.assert_not_called()
            sleep.assert_not_called()

    def test_subtis_is_optional_and_movie_only_and_mixed_languages_are_filtered(self):
        from babelfish import Language
        from subliminal.providers.subtis import SubtisProvider
        from subliminal.video import Episode, Movie

        catalog = main.build_provider_catalog_payload(AppSettings())
        self.assertIn("subtis", catalog["available"])
        self.assertNotIn("subtis", catalog["enabled"])
        self.assertEqual({"movie": True, "episode": False}, catalog["supports"]["subtis"])
        self.assertIn("es", catalog["supported_languages"]["subtis"])
        self.assertNotIn("sl", catalog["supported_languages"]["subtis"])
        spanish, english = Language("spa"), Language("eng")
        movie = Movie("Fixture.2021.mkv", "Fixture", year=2021)
        episode = Episode("Show.S01E01.mkv", "Show", 1, [1])
        recorder = diagnostics.ProviderDiagnosticsRecorder(["subtis"], emit_events=False)
        with mock.patch.object(SubtisProvider, "query", return_value=[]) as query, \
                diagnostics.DiagnosticProviderPool(providers=["subtis"], recorder=recorder) as pool:
            self.assertTrue(pool.list_subtitles_provider("subtis", episode, {spanish}).unsupported())
            self.assertTrue(pool.list_subtitles_provider("subtis", movie, {english}).unsupported())
            query.assert_not_called()
            self.assertEqual([], pool.list_subtitles(movie, {spanish, english}))
            query.assert_called_once_with(movie, {spanish})
            self.assertFalse(pool.failed_providers)
        counters = recorder.summary()["provider_diagnostics"]["subtis"]
        self.assertEqual(1, counters["unsupported_media"])
        self.assertEqual(2, counters["unsupported_languages"])

    def test_open_subtitles_com_receives_series_ids_and_its_own_hash(self):
        from babelfish import Language
        from subliminal.providers.opensubtitlescom import OpenSubtitlesComProvider, OpenSubtitlesComVipProvider
        from subliminal.video import Episode
        from execution.search_metadata import apply_search_metadata_to_video

        original = Episode("Fixture.S01E01.mkv", "Fixture", 1, [1], year=2021,
                           external_ids={"imdb_id": "tt1111111", "series_imdb_id": "tt2222222",
                                         "series_tmdb_id": "333"},
                           hashes={"opensubtitlescom": "regular", "opensubtitlescomvip": "vip"})
        corrected = apply_search_metadata_to_video(original, {
            "version": 1, "revision": 1, "updated_at": None, "values": {
                "type": "episode", "series": "Fixture", "season": 2, "episode": 3, "year": 2021,
            },
        })
        for provider, expected in ((OpenSubtitlesComProvider(), "regular"), (OpenSubtitlesComVipProvider(), "vip")):
            with mock.patch.object(provider, "query", return_value=[]) as query:
                provider.list_subtitles(original, {Language("eng")})
                self.assertEqual(expected, query.call_args.kwargs["moviehash"])
                provider.list_subtitles(corrected, {Language("eng")})
                args = query.call_args.kwargs
                self.assertIsNone(args["moviehash"])
                self.assertIsNone(args["imdb_id"])
                self.assertEqual(("tt2222222", "333"), (args["show_imdb_id"], args["show_tmdb_id"]))
                self.assertEqual((2, 3), (args["season"], args["episode"]))

    def test_real_pool_records_empty_search_unsupported_and_cooldown(self):
        fake_provider = _FakeProvider("rate_limit")
        plugin = _FakePlugin(fake_provider, supported={"en"})
        manager = _FakeManager(plugin)
        recorder = diagnostics.ProviderDiagnosticsRecorder(["fake"], cooldown_seconds=60, emit_events=False, clock=lambda: 100)
        with mock.patch.object(subliminal_core, "provider_manager", manager), mock.patch.object(
            diagnostics, "provider_manager", manager
        ):
            with diagnostics.DiagnosticProviderPool(
                providers=["fake"], diagnostic_recorder=recorder
            ) as pool:
                self.assertEqual([], pool.list_subtitles(SimpleNamespace(), {"sl"}))
                self.assertEqual(0, fake_provider.calls)
                self.assertEqual([], pool.list_subtitles(SimpleNamespace(), {"en"}))
                self.assertEqual({"fake"}, pool.discarded_providers)
                self.assertEqual({"fake"}, pool.failed_providers)
            with diagnostics.DiagnosticProviderPool(
                providers=["fake"], diagnostic_recorder=recorder
            ) as pool:
                self.assertEqual([], pool.list_subtitles(SimpleNamespace(), {"en"}))
                self.assertFalse(pool.failed_providers)
        entry = recorder.summary()["provider_diagnostics"]["fake"]
        self.assertEqual(1, entry["unsupported_languages"])
        self.assertEqual(1, entry["search_failures"])
        self.assertEqual(1, entry["skipped_cooldown"])
        self.assertEqual("rate_limit", entry["last_error_kind"])
        self.assertEqual(1, recorder.summary()["provider_timing_summary"]["fake"]["timing_sample_count"])

    def test_pool_keeps_initialization_and_search_errors_distinct(self):
        for behavior, expected_stage in (("init_error", "initialize"), ("search_error", "search")):
            provider = _FakeProvider(behavior)
            manager = _FakeManager(_FakePlugin(provider))
            recorder = diagnostics.ProviderDiagnosticsRecorder(["fake"], emit_events=False)
            with mock.patch.object(subliminal_core, "provider_manager", manager), mock.patch.object(
                diagnostics, "provider_manager", manager
            ):
                with diagnostics.DiagnosticProviderPool(
                    providers=["fake"], diagnostic_recorder=recorder
                ) as pool:
                    pool.list_subtitles(SimpleNamespace(), {"en"})
                    self.assertEqual({"fake"}, pool.failed_providers)
                    self.assertEqual(behavior == "init_error", "fake" in pool.discarded_providers)
            entry = recorder.summary()["provider_diagnostics"]["fake"]
            self.assertEqual(expected_stage, entry["last_error_stage"])
            self.assertEqual(1, entry[f"{expected_stage}_failures"])

    def test_observed_events_preserve_invalid_content_and_cooldown(self):
        summary = diagnostics.diagnostics_from_events([
            {
                "provider": "other", "stage": "search", "outcome": "skipped",
                "reason": "unsupported_media", "count": 2,
            },
            {
                "provider": "cooling", "stage": "search", "outcome": "cooldown_skip",
                "cooldown_until": 300,
            },
            {
                "provider": "fake", "stage": "download", "outcome": "error",
                "kind": "invalid_content", "duration_seconds": 0.1,
            },
            {
                "provider": "fake", "stage": "search", "outcome": "error",
                "kind": "rate_limit", "error": "HTTP 429", "duration_seconds": 0.2,
                "cooldown_until": 200,
            },
        ])
        entry = summary["provider_diagnostics"]["fake"]
        self.assertEqual(1, entry["invalid_content"])
        self.assertEqual(1, entry["download_failures"])
        self.assertEqual(1, entry["search_failures"])
        self.assertEqual("rate_limit", entry["last_error_kind"])
        self.assertEqual(200, entry["cooldown_until"])
        other = summary["provider_diagnostics"]["other"]
        self.assertEqual(2, other["unsupported_media"])
        self.assertEqual(0, other["search_successes"])
        self.assertEqual(1, summary["provider_diagnostics"]["cooling"]["skipped_cooldown"])

    def test_expired_rate_limit_remains_latest_error(self):
        state = {
            "version": 2,
            "window_started_at": "2026-09-22T00:00:00",
            "strategy_used": "balanced",
            "legacy": None,
            "providers": {
                "fake": {
                    "status": "rate_limited",
                    "rate_limited_until": time.time() - 1,
                    "cooldown_until": 0,
                    "attempted": 1,
                    "successful": 0,
                    "last_error": "HTTP 429 / rate limit",
                }
            },
        }
        settings = AppSettings(languages=["en"], providers=["fake"])
        with mock.patch.object(main, "provider_runtime_state", state):
            payload = main.build_provider_status_payload(settings)
        self.assertEqual("error", payload["providers"]["fake"]["status"])

        mixed = {
            "version": 2,
            "window_started_at": "2026-09-22T00:00:00",
            "strategy_used": "balanced",
            "legacy": None,
            "providers": {},
        }
        with mock.patch.object(main, "provider_runtime_state", mixed), mock.patch.object(
            main, "save_provider_runtime_state_locked"
        ):
            main.update_provider_runtime_after_download(
                strategy_used="balanced",
                provider_summary={"fake": {"attempted": 2, "successful": 1, "failed": 0, "no_result": 1}},
                provider_timing_summary={"fake": {"attempted": 2, "timing_sample_count": 2, "total_seconds": 0.2}},
                provider_errors={},
                cooldown_skipped={},
                rate_limited_providers=[],
                cooldown_minutes=0,
                provider_diagnostics={"fake": {"last_outcome": "error", "last_error": "upstream", "last_error_kind": "network", "last_error_stage": "search"}},
            )
        self.assertEqual("error", mixed["providers"]["fake"]["status"])

    def test_later_success_replaces_rate_limit_status(self):
        state = {
            "version": 2,
            "window_started_at": "2026-09-22T00:00:00",
            "strategy_used": "balanced",
            "legacy": None,
            "providers": {},
        }
        with mock.patch.object(main, "provider_runtime_state", state), mock.patch.object(
            main, "save_provider_runtime_state_locked"
        ):
            main.update_provider_runtime_after_download(
                strategy_used="balanced",
                provider_summary={"fake": {"attempted": 1, "successful": 0, "failed": 1, "no_result": 0}},
                provider_timing_summary={"fake": {"attempted": 1, "timing_sample_count": 1, "total_seconds": 0.1}},
                provider_errors={"fake": "HTTP 429 / rate limit"},
                cooldown_skipped={},
                rate_limited_providers=["fake"],
                cooldown_minutes=0,
                provider_diagnostics={"fake": {"last_outcome": "error", "last_error": "HTTP 429 / rate limit", "last_error_kind": "rate_limit", "last_error_stage": "search"}},
            )
            main.update_provider_runtime_after_download(
                strategy_used="balanced",
                provider_summary={"fake": {"attempted": 1, "successful": 1, "failed": 0, "no_result": 0}},
                provider_timing_summary={"fake": {"attempted": 1, "timing_sample_count": 1, "total_seconds": 0.1}},
                provider_errors={},
                cooldown_skipped={},
                rate_limited_providers=[],
                cooldown_minutes=0,
                provider_diagnostics={"fake": {"last_outcome": "healthy", "last_error": None, "last_error_kind": None, "last_error_stage": None}},
            )
            payload = main.build_provider_status_payload(AppSettings(languages=["en"], providers=["fake"]))
            self.assertEqual("healthy", payload["providers"]["fake"]["status"])
            self.assertEqual(0, payload["providers"]["fake"]["cooldown_remaining_seconds"])

    def test_search_only_worker_never_downloads_or_saves(self):
        class _ProbePlugin:
            def check_languages(self, languages):
                return set(languages)

        class _ProbeManager:
            def names(self):
                return ["fake"]

            def __getitem__(self, name):
                return SimpleNamespace(plugin=_ProbePlugin())

        class _ProbePool:
            def __init__(self, *args, diagnostic_recorder=None, **kwargs):
                self.recorder = diagnostic_recorder

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def list_subtitles(self, video, languages):
                self.recorder.record_stage("fake", "search", 0.01, candidates=1)
                return [SimpleNamespace(language="en", provider_name="fake", fps=None),
                        SimpleNamespace(language="en", provider_name="fake", fps=None, forced=True)]

        with tempfile.TemporaryDirectory(dir="cache") as directory:
            media_path = Path(directory) / "probe.mkv"
            media_path.write_bytes(b"fixture")
            with mock.patch.object(download_subtitles, "provider_manager", _ProbeManager()), mock.patch.object(
                download_subtitles, "DiagnosticProviderPool", _ProbePool
            ), mock.patch.object(
                download_subtitles, "scan_video", return_value=SimpleNamespace(frame_rate=None)
            ), mock.patch.object(
                download_subtitles, "get_scores", return_value={"hash": 100}
            ), mock.patch.object(
                download_subtitles, "compute_score", return_value=90
            ), mock.patch.object(
                download_subtitles, "download_subtitle"
            ) as download_one, mock.patch.object(
                download_subtitles, "save_subtitles"
            ) as save_subtitles:
                result = download_subtitles.download_batch({
                    "action": "search_only",
                    "paths": [str(media_path)],
                    "languages": ["en"],
                    "providers": ["fake"],
                    "provider_credentials": {},
                    "download_min_score_percent": 60,
                })
            self.assertTrue(result["success"])
            self.assertEqual("matches", result["outcome"])
            self.assertEqual(2, result["candidate_count"])
            self.assertEqual({"en": 1}, result["eligible_by_language"])
            self.assertEqual({"forced": 1}, result["diagnostics"]["rejection_reasons"])
            self.assertEqual(1, result["provider_summary"]["fake"]["attempted"])
            self.assertEqual(1, result["provider_timing_summary"]["fake"]["timing_sample_count"])
            download_one.assert_not_called()
            save_subtitles.assert_not_called()

    def test_search_only_setup_failure_is_structured_and_redacted(self):
        with mock.patch.object(
            download_subtitles,
            "resolve_providers",
            side_effect=RuntimeError("provider setup secret-token failed"),
        ):
            result = download_subtitles.download_batch({
                "action": "search_only",
                "paths": ["/media/probe.mkv"],
                "languages": ["en"],
                "providers": ["fake"],
                "provider_credentials": {"fake": {"token": "secret-token"}},
            })
        self.assertFalse(result["success"])
        self.assertEqual("error", result["outcome"])
        self.assertNotIn("secret-token", result["error"])

    def test_v1_provider_state_migration_preserves_legacy_and_lifetime(self):
        with tempfile.TemporaryDirectory(dir="cache") as directory:
            path = Path(directory) / "provider_runtime.json"
            path.write_text(json.dumps({
                "version": 1,
                "window_started_at": "2026-09-01T00:00:00",
                "providers": {
                    "fake": {
                        "attempted": 4, "successful": 3, "failed": 1,
                        "downloaded_subtitles_total": 7, "cooldown_until": 9999999999,
                    }
                },
            }), encoding="utf-8")
            with mock.patch.object(main, "PROVIDER_RUNTIME_STATE_PATH", path):
                main.provider_runtime_storage_error = None
                state = main.load_provider_runtime_state_from_disk()
            self.assertEqual(2, state["version"])
            self.assertEqual("2026-09-01T00:00:00", state["legacy"]["window_started_at"])
            self.assertEqual(4, state["legacy"]["providers"]["fake"]["attempted"])
            self.assertEqual(0, state["providers"]["fake"]["attempted"])
            self.assertEqual(7, state["providers"]["fake"]["downloaded_subtitles_total"])
            self.assertEqual(9999999999, state["providers"]["fake"]["cooldown_until"])

            durable = copy.deepcopy(state)
            with mock.patch.object(main, "provider_runtime_state", state), mock.patch.object(
                main, "provider_runtime_durable_snapshot", durable
            ), mock.patch.object(main, "provider_runtime_storage_error", None):
                main.save_provider_runtime_state_locked()
                reloaded = main.load_provider_runtime_state_from_disk()
                self.assertEqual(reloaded["legacy"], state["legacy"])
                self.assertEqual(0, reloaded["providers"]["fake"]["attempted"])

                failed = main.StorageUnavailableError(
                    "provider_runtime", "write failed", path, operation="write"
                )
                with mock.patch.object(main, "atomic_write_json", side_effect=failed):
                    with self.assertRaises(main.StorageUnavailableError):
                        main.save_provider_runtime_state_locked()
                self.assertEqual(durable, state)

    def test_provider_test_uses_saved_credentials_and_never_downloads(self):
        with tempfile.TemporaryDirectory(dir="cache") as directory:
            media_path = Path(directory) / "probe.mkv"
            media_path.write_bytes(b"fixture")
            settings = AppSettings(
                languages=["en"], providers=["gestdown"],
                provider_credentials={"gestdown": {"token": "saved"}},
            )
            fake_result = {
                "success": True, "search_only": True, "provider": "gestdown",
                "path": str(media_path), "outcome": "no_matches",
            }
            with mock.patch.object(main, "require_storage_ready"), mock.patch.object(
                main, "settings_manager", SimpleNamespace(get=lambda: settings)
            ), mock.patch.object(
                main, "library_manager", SimpleNamespace(get_by_path=lambda path: {"path": str(media_path)})
            ), mock.patch.object(
                main, "ignored_manager", SimpleNamespace(is_ignored=lambda path: False)
            ), mock.patch.object(
                main, "get_available_providers_runtime", return_value=["gestdown"]
            ), mock.patch.object(
                main, "_try_start_manual_download", return_value=True
            ), mock.patch.object(
                main, "_finish_manual_download"
            ), mock.patch.object(
                main, "run_download_script", return_value=fake_result
            ) as runner:
                result = main.test_provider(main.ProviderTestRequest(
                    path=str(media_path), provider="gestdown", languages=["en"]
                ))
            payload = runner.call_args.args[0]
            self.assertTrue(result["search_only"])
            self.assertEqual("search_only", payload["action"])
            self.assertEqual(["gestdown"], payload["providers"])
            self.assertEqual({"gestdown": {"token": "saved"}}, payload["provider_credentials"])

    def test_final_worker_diagnostics_replace_stream_replay(self):
        stream_event = {
            "diagnostics_version": 2,
            "provider": "fake",
            "stage": "search",
            "outcome": "success",
            "candidate_count": 1,
            "duration_seconds": 0.1,
        }
        final_diagnostics = {
            "fake": {
                "search_attempts": 1,
                "search_successes": 1,
                "search_seconds": 0.1,
                "candidate_count": 1,
            }
        }
        final = {
            "success": True,
            "provider_diagnostics": final_diagnostics,
            "provider_summary": {"fake": {"attempted": 1, "successful": 1, "failed": 0, "no_result": 0}},
            "provider_timing_summary": {"fake": {"attempted": 1, "timing_sample_count": 1, "total_seconds": 0.1}},
            "provider_events": [stream_event],
            "results": [],
            "elapsed_seconds": 0.1,
        }

        class _Runner:
            def run_download(self, command, **kwargs):
                kwargs["on_stderr_line"](diagnostics.DIAGNOSTIC_EVENT_PREFIX + json.dumps(stream_event))
                return final

        with mock.patch.object(main, "ProcessRunner", return_value=_Runner()), mock.patch.object(
            main, "update_provider_runtime_after_download"
        ) as update, mock.patch.object(main, "log_subprocess_stderr_line") as log_stderr:
            result = main._run_download_script_via_process_runner({
                "paths": ["/media/probe.mkv"],
                "providers": ["fake"],
                "strict_provider_selection": True,
                "mode": "manual",
            })
        self.assertEqual(1, result["provider_diagnostics"]["fake"]["search_attempts"])
        persisted = update.call_args.kwargs["provider_diagnostics"]
        self.assertEqual(1, persisted["fake"]["search_attempts"])
        log_stderr.assert_not_called()

    def test_mixed_batch_latest_success_does_not_persist_rate_limit(self):
        recorder = diagnostics.ProviderDiagnosticsRecorder(["fake"], emit_events=False)
        recorder.record_stage(
            "fake", "search", 0.1,
            error=DownloadLimitExceeded("HTTP 429 / rate limit"),
        )
        recorder.record_stage("fake", "search", 0.1, candidates=1)
        worker = recorder.summary()

        class _Runner:
            def run_download(self, command, **kwargs):
                for event in worker["provider_events"]:
                    kwargs["on_stderr_line"](diagnostics.DIAGNOSTIC_EVENT_PREFIX + json.dumps(event))
                return {
                    "success": True,
                    "provider_diagnostics": worker["provider_diagnostics"],
                    "provider_summary": worker["provider_summary"],
                    "provider_timing_summary": worker["provider_timing_summary"],
                    "provider_events": worker["provider_events"],
                    "results": [],
                }

        with mock.patch.object(main, "ProcessRunner", return_value=_Runner()), mock.patch.object(
            main, "update_provider_runtime_after_download"
        ) as update:
            result = main._run_download_script_via_process_runner({
                "paths": ["/media/probe.mkv"],
                "providers": ["fake"],
                "strict_provider_selection": True,
                "mode": "manual",
            })

        self.assertEqual("healthy", result["provider_diagnostics"]["fake"]["last_outcome"])
        self.assertEqual([], update.call_args.kwargs["rate_limited_providers"])

    def test_dns_error_supersedes_a_previous_rate_limit(self):
        state = main.default_provider_runtime_state()
        state["providers"]["fake"] = dict(main.empty_provider_runtime_entry(), rate_limited_until=time.time() + 60)
        recorder = diagnostics.ProviderDiagnosticsRecorder(["fake"], emit_events=False)
        recorder.record_stage("fake", "search", .1, error=DownloadLimitExceeded("HTTP 429"))
        recorder.record_stage("fake", "search", .1, error=socket.gaierror())

        def run_download(command, **kwargs):
            for event in recorder.events():
                kwargs["on_stderr_line"](diagnostics.DIAGNOSTIC_EVENT_PREFIX + json.dumps(event))
            return {"success": True, **recorder.summary(), "results": []}

        with mock.patch.object(main, "provider_runtime_state", state), mock.patch.object(
            main, "save_provider_runtime_state_locked"
        ), mock.patch.object(main.ProcessRunner, "run_download", side_effect=run_download):
            main._run_download_script_via_process_runner({
                "paths": ["probe.mkv"], "providers": ["fake"], "provider_cooldown_minutes": 0,
            })
            status = main.build_provider_status_payload(AppSettings(providers=["fake"]))["providers"]["fake"]
        self.assertEqual("error", status["status"])
        self.assertEqual("dns", status["last_error_kind"])
        self.assertIn("DNS", status["last_error"])

    def test_worker_stdin_only_sends_selected_credentials_and_redacts_errors(self):
        def run_download(command, **kwargs):
            self.assertEqual("-", command[-1])
            self.assertNotIn("secret", str(command))
            config = json.loads(kwargs["stdin_text"])
            self.assertEqual({"fake": {"token": "secret-value"}}, config["provider_credentials"])
            kwargs["on_stderr_line"]("failure: secret-value")
            return {
                "error": "failed secret-value",
                "provider_diagnostics": {"fake": {"last_error": "secret-value"}},
                "results": [{"status": "error", "error": "secret-value"}],
            }

        with mock.patch.object(main.ProcessRunner, "run_download", side_effect=run_download), \
             mock.patch.object(main, "apply_provider_cooldown_filter", return_value=(["fake"], {"paused": 60})), \
             mock.patch.object(main, "update_provider_runtime_after_download") as update, \
             mock.patch.object(main, "log_subprocess_stderr_line") as stderr, \
             mock.patch.object(main, "log_download") as log:
            result = main.run_download_script({
                "paths": ["movie.mkv"], "providers": ["fake", "paused"],
                "provider_credentials": {
                    "fake": {"token": "secret-value"},
                    "paused": {"token": "secret-paused"},
                    "disabled": {"token": "secret-disabled"},
                },
            })
        self.assertIn("<redacted>", result["error"])
        stderr.assert_called_once()
        for output in (result, update.call_args, stderr.call_args, log.mock_calls):
            self.assertNotIn("secret-", str(output))

    def test_prefiltered_cooldown_is_retained_in_nested_diagnostics(self):
        state = {
            "version": 2,
            "window_started_at": "2026-09-22T00:00:00",
            "strategy_used": "balanced",
            "legacy": None,
            "providers": {"fake": {"cooldown_until": time.time() + 60}},
        }

        class _Runner:
            def run_download(self, command, **kwargs):
                return {
                    "success": True,
                    "provider_summary": {},
                    "provider_timing_summary": {},
                    "provider_diagnostics": {},
                    "results": [],
                }

        with mock.patch.object(main, "provider_runtime_state", state), mock.patch.object(
            main, "ProcessRunner", return_value=_Runner()
        ), mock.patch.object(main, "update_provider_runtime_after_download"):
            result = main._run_download_script_via_process_runner({
                "paths": ["/media/probe.mkv"],
                "providers": ["fake"],
                "strict_provider_selection": True,
                "provider_cooldown_minutes": 1,
                "mode": "manual",
            })
        self.assertEqual(1, result["provider_diagnostics"]["fake"]["skipped_cooldown"])
        self.assertEqual(1, result["provider_summary"]["fake"]["skipped_cooldown"])
        self.assertEqual(state["providers"]["fake"]["cooldown_until"],
                         result["provider_diagnostics"]["fake"]["cooldown_until"])


if __name__ == "__main__":
    unittest.main()
