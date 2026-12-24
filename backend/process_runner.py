"""Subprocess lifecycle helpers for scan and subtitle download workers.

The runner owns process creation, concurrent stream draining, cancellation,
timeouts, and JSON result decoding.  It does not know about FastAPI, storage,
or application logging; callers provide callbacks at the seam when they need
domain-specific progress or diagnostics.
"""

from __future__ import annotations

import json
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence


JsonLogger = Callable[[str], None]
ProgressReader = Callable[[Path], Dict[str, Any]]
StopPredicate = Callable[[], bool]
ExpiredItem = Callable[[], Optional[int]]


@dataclass
class ProcessExecution:
    """Captured process outcome before domain-specific result mapping."""

    stdout: str
    stderr: str
    returncode: Optional[int]
    elapsed_seconds: float
    cancelled: bool = False
    timeout_reason: Optional[str] = None
    timeout_context: Optional[Dict[str, Any]] = None


def decode_json_result(output: str, default: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Decode the last non-empty JSON line emitted by a worker."""
    lines = [line.strip() for line in str(output or "").splitlines() if line.strip()]
    target = lines[-1] if lines else ""
    if not target:
        return dict(default or {})
    payload = json.loads(target)
    if not isinstance(payload, dict):
        raise ValueError("worker result must be a JSON object")
    return payload


def terminate_process(process: Any, *, wait_seconds: float = 5.0) -> None:
    """Best-effort graceful termination with a kill fallback."""
    try:
        process.terminate()
        process.wait(timeout=wait_seconds)
    except Exception:
        try:
            process.kill()
            process.wait(timeout=wait_seconds)
        except Exception:
            pass


class ProcessRunner:
    """Run one worker subprocess while preserving output and cancellation semantics."""

    def __init__(
        self,
        *,
        popen_factory: Callable[..., Any] = subprocess.Popen,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        monitor_interval_seconds: float = 0.25,
    ) -> None:
        self._popen = popen_factory
        self._monotonic = monotonic
        self._sleep = sleep
        self._monitor_interval = max(0.01, float(monitor_interval_seconds))

    def run_scan(
        self,
        command: Sequence[str],
        *,
        progress_path: Optional[Path] = None,
        max_timeout_seconds: int = 1200,
        stall_timeout_seconds: int = 480,
        progress_reader: Optional[ProgressReader] = None,
        stop_requested: Optional[StopPredicate] = None,
        on_stdout_line: Optional[JsonLogger] = None,
        on_stderr_line: Optional[JsonLogger] = None,
    ) -> Dict[str, Any]:
        try:
            execution = self._run(
                command,
                max_timeout_seconds=max(60, int(max_timeout_seconds or 1200)),
                progress_path=progress_path,
                stall_timeout_seconds=max(30, int(stall_timeout_seconds or 480)),
                progress_reader=progress_reader,
                stop_requested=stop_requested,
                on_stdout_line=on_stdout_line,
                on_stderr_line=on_stderr_line,
            )
        except Exception as exc:
            return {"error": str(exc) or "Scan process failed"}
        if execution.timeout_reason == "max":
            return {
                "error": f"Scan timed out after {max(60, int(max_timeout_seconds or 1200))} seconds",
                "elapsed_seconds": execution.elapsed_seconds,
            }
        if execution.timeout_reason == "stall":
            return {
                "error": f"Scan stalled for more than {max(30, int(stall_timeout_seconds or 480))} seconds",
                "elapsed_seconds": execution.elapsed_seconds,
            }
        if execution.cancelled and not execution.stdout.strip():
            return {"cancelled": True, "error": "Scan cancelled", "elapsed_seconds": execution.elapsed_seconds}
        try:
            result = decode_json_result(execution.stdout)
        except (TypeError, ValueError, json.JSONDecodeError):
            if execution.returncode == 0:
                return {"error": "Scan script returned invalid JSON", "elapsed_seconds": execution.elapsed_seconds}
            return {"error": execution.stderr or "Scan failed", "elapsed_seconds": execution.elapsed_seconds}
        if execution.cancelled:
            result.setdefault("cancelled", True)
        if execution.returncode not in (None, 0) and not result.get("error"):
            result["error"] = execution.stderr or "Scan failed"
        result.setdefault("elapsed_seconds", execution.elapsed_seconds)
        return result

    def run_download(
        self,
        command: Sequence[str],
        *,
        timeout_seconds: int = 600,
        stdin_text: Optional[str] = None,
        expired_item: Optional[ExpiredItem] = None,
        stop_requested: Optional[StopPredicate] = None,
        on_process: Optional[Callable[[Any], None]] = None,
        on_stdout_line: Optional[JsonLogger] = None,
        on_stderr_line: Optional[JsonLogger] = None,
    ) -> Dict[str, Any]:
        try:
            execution = self._run(
                command,
                max_timeout_seconds=max(1, int(timeout_seconds or 600)),
                stdin_text=stdin_text,
                expired_item=expired_item,
                stop_requested=stop_requested,
                on_process=on_process,
                on_stdout_line=on_stdout_line,
                on_stderr_line=on_stderr_line,
            )
        except Exception as exc:
            return {"error": str(exc) or "Download process failed"}
        if execution.cancelled:
            return {"cancelled": True, "error": "Download cancelled", "elapsed_seconds": execution.elapsed_seconds}
        if execution.timeout_reason == "item":
            return {"expired_index": execution.timeout_context["index"], "elapsed_seconds": execution.elapsed_seconds}
        if execution.timeout_reason == "max":
            return {
                "error": f"Download timed out after {max(1, int(timeout_seconds or 600))} seconds",
                "elapsed_seconds": execution.elapsed_seconds,
            }
        try:
            result = decode_json_result(execution.stdout)
        except (TypeError, ValueError, json.JSONDecodeError):
            if execution.returncode == 0:
                return {"error": "Download script returned invalid JSON", "elapsed_seconds": execution.elapsed_seconds}
            return {"error": execution.stderr or "Download failed", "elapsed_seconds": execution.elapsed_seconds}
        if execution.returncode not in (None, 0) and not result.get("error"):
            result["error"] = execution.stderr or "Download failed"
        result.setdefault("elapsed_seconds", execution.elapsed_seconds)
        return result

    def _run(
        self,
        command: Sequence[str],
        *,
        max_timeout_seconds: int,
        stdin_text: Optional[str] = None,
        expired_item: Optional[ExpiredItem] = None,
        progress_path: Optional[Path] = None,
        stall_timeout_seconds: Optional[int] = None,
        progress_reader: Optional[ProgressReader] = None,
        stop_requested: Optional[StopPredicate] = None,
        on_process: Optional[Callable[[Any], None]] = None,
        on_stdout_line: Optional[JsonLogger] = None,
        on_stderr_line: Optional[JsonLogger] = None,
    ) -> ProcessExecution:
        process: Any = None
        try:
            process = self._popen(
                list(command),
                stdin=subprocess.PIPE if stdin_text is not None else None,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
            if on_process:
                on_process(process)
        except Exception:
            if process is not None:
                terminate_process(process)
            raise
        stdout_lines: List[str] = []
        stderr_lines: List[str] = []

        def read_stream(stream: Any, bucket: List[str], callback: Optional[JsonLogger]) -> None:
            if stream is None:
                return
            try:
                for line in iter(stream.readline, ""):
                    if line == "":
                        break
                    bucket.append(line)
                    if callback:
                        callback(line)
            finally:
                try:
                    stream.close()
                except Exception:
                    pass

        stdout_thread = threading.Thread(
            target=read_stream, args=(getattr(process, "stdout", None), stdout_lines, on_stdout_line), daemon=True
        )
        stderr_thread = threading.Thread(
            target=read_stream, args=(getattr(process, "stderr", None), stderr_lines, on_stderr_line), daemon=True
        )
        stdout_thread.start()
        stderr_thread.start()

        def write_input() -> None:
            try:
                with process.stdin as stream:
                    stream.write(stdin_text)
            except OSError:
                # A cancelled or failed worker can close the pipe early.
                pass

        # A large payload can fill a pipe before the worker finishes imports.
        # Keep timeout and stop checks active while writing it.
        writer = None
        if stdin_text is not None:
            writer = threading.Thread(target=write_input, daemon=True)
            writer.start()

        started = self._monotonic()
        heartbeat = started
        previous_snapshot: Optional[tuple[Any, ...]] = None
        previous_mtime: Optional[float] = None
        timeout_reason: Optional[str] = None
        timeout_context: Dict[str, Any] = {}
        cancelled = False

        try:
            while True:
                returncode = process.poll()
                now = self._monotonic()
                elapsed = now - started
                if progress_path and progress_reader:
                    progress = progress_reader(progress_path) or {}
                    snapshot = (
                        progress.get("stage"),
                        int(progress.get("processed", 0) or 0),
                        int(progress.get("total", 0) or 0),
                        progress.get("current_path"),
                    )
                    if snapshot != previous_snapshot:
                        previous_snapshot = snapshot
                        heartbeat = now
                    timeout_context = {
                        "stage": progress.get("stage"),
                        "processed": int(progress.get("processed", 0) or 0),
                        "total": int(progress.get("total", 0) or 0),
                        "current_path": progress.get("current_path"),
                    }
                    try:
                        mtime = progress_path.stat().st_mtime
                        if previous_mtime is None:
                            previous_mtime = mtime
                        elif mtime != previous_mtime:
                            previous_mtime = mtime
                            heartbeat = now
                    except OSError:
                        pass

                if returncode is not None:
                    break
                if stop_requested and stop_requested():
                    cancelled = True
                    break
                if expired_item:
                    index = expired_item()
                    if index is not None:
                        timeout_reason = "item"
                        timeout_context = {"index": index}
                        break
                if elapsed > max_timeout_seconds:
                    timeout_reason = "max"
                    break
                if stall_timeout_seconds and progress_path and now - heartbeat > stall_timeout_seconds:
                    timeout_reason = "stall"
                    break
                self._sleep(self._monitor_interval)
        except Exception:
            # A monitor callback is application code.  Always stop and drain
            # the worker before the public adapter converts this into an error.
            terminate_process(process)
            raise
        finally:
            if cancelled or timeout_reason:
                terminate_process(process)
            if writer is not None:
                writer.join(timeout=5)
            stdout_thread.join(timeout=5)
            stderr_thread.join(timeout=5)
        elapsed_seconds = round(self._monotonic() - started, 3)
        return ProcessExecution(
            stdout="".join(stdout_lines).strip(),
            stderr="".join(stderr_lines).strip(),
            returncode=getattr(process, "returncode", None),
            elapsed_seconds=elapsed_seconds,
            cancelled=cancelled,
            timeout_reason=timeout_reason,
            timeout_context=timeout_context,
        )


def run_scan_process(command: Sequence[str], **kwargs: Any) -> Dict[str, Any]:
    """Convenience interface for callers that do not need to retain a runner."""
    return ProcessRunner().run_scan(command, **kwargs)


def run_download_process(command: Sequence[str], **kwargs: Any) -> Dict[str, Any]:
    """Convenience interface for one subtitle-download worker process."""
    return ProcessRunner().run_download(command, **kwargs)
