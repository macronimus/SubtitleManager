"""Bounded offline timing analysis. Never give the engine the library subtitle."""
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile

from execution import subtitle_timing as timing, subtitle_edits as edits

ENGINE = "subsyncer-0.2.1"
POLICY = 1


def _number(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("Invalid engine measurement")
    return value


def evaluate(report):
    """Treat the engine as evidence, never as authority to write a file."""
    if report.get("dry_run") is not True or report.get("written") is not None:
        raise ValueError("Unexpected engine output")
    reference = report.get("reference")
    if not isinstance(reference, str) or not reference.startswith("audio:"):
        raise ValueError("No audio reference")
    outcome = report["outcome"]
    result = dict(reference=reference, confidence="low", status="rejected", correction="none",
                  reason="No reliable timing match", can_preview=False)
    if outcome == "already_synced":
        return dict(result, status="aligned", reason="Already aligned", confidence="high")
    if outcome != "synced":
        return result

    offset = _number(report["offset_ms"])
    ratio = _number(report["ratio"])
    before, after = _number(report["score_before"]), _number(report["score_after"])
    prominence = _number(report["prominence"])
    if (type(offset) is not int or abs(offset) > timing.MAX_SHIFT or not .9 <= ratio <= 1.1
            or not 0 <= before < after <= 1 or after < .55 or prominence < 6
            or report.get("hidden_cues") != 0):
        return result
    fps = abs(ratio - .95904) < .00001
    kind = "offset" if ratio == 1 else "frame rate" if fps else "drift"
    result.update(offset_ms=offset, ratio=ratio, correction=kind, prominence=round(prominence, 2),
                  score_before=round(before, 3), score_after=round(after, 3))
    if report.get("splits") != 0 or len(report.get("segments", [])) != 1:
        return dict(result, status="review", correction="multiple shifts",
                    reason="Possible cut or changing drift. Check timing manually.")
    if ratio == 1 and abs(offset) < 100:
        return dict(result, status="aligned", reason="Under 100 ms")
    stretches = report.get("stretches") or []
    consistent = (len(stretches) >= 3 and all(
        _number(part["cues"]) >= 8 and abs(_number(part["offset_ms"])) <= 150
        and _number(part["prominence"]) >= 6 for part in stretches))
    if (kind == "drift" or not consistent or _number(report["dialogue_cues"]) < 40
            or abs(offset) > 11000 or prominence < 9 or after < .90 or after - before < .2):
        return dict(result, status="review", reason="Check start, middle and end before applying.",
                    can_preview=True, confidence="limited")
    return dict(result, status="proposed", reason="Strong agreement across the track.",
                can_preview=True, confidence="high")


def invoke(command, timeout, cancelled, folder):
    with tempfile.TemporaryFile(dir=folder) as response:
        with subprocess.Popen(command, cwd=folder, stdout=response, stderr=subprocess.DEVNULL,
                              stdin=subprocess.DEVNULL, start_new_session=os.name == "posix") as process:
            try:
                for _ in range(max(1, int(timeout * 4))):
                    if cancelled():
                        raise InterruptedError("Analysis stopped")
                    try:
                        process.wait(timeout=.25)
                        break
                    except subprocess.TimeoutExpired:
                        continue
                else:
                    raise TimeoutError("Analysis timed out")
            finally:
                if process.poll() is None:
                    try:
                        if os.name == "posix":
                            os.killpg(process.pid, signal.SIGKILL)
                        else:
                            process.kill()
                    except ProcessLookupError:
                        pass
                    process.wait()
            if process.returncode not in (0, 2):
                raise ValueError("Audio analysis failed")
            response.seek(0)
            report = json.loads(response.read(1024 * 1024))
            if not isinstance(report, dict) or process.returncode and report.get("outcome") != "low_confidence":
                raise ValueError("Invalid audio analysis")
            return report


def analyze(row, raw, *, timeout=120, cancelled=lambda: False, duration=None):
    binary = shutil.which("subsyncer")
    if not binary:
        raise ValueError("Subsyncer unavailable. Use the supported Docker image.")
    root = Path(os.environ.get("CACHE_DIR", "cache")).resolve()
    root.mkdir(exist_ok=True, parents=True)
    fmt = Path(row["path"]).suffix.lower()[1:]
    text, _ = timing.decode(raw, row["language"])
    pairs = timing.timing_pairs(text, fmt)
    with tempfile.TemporaryDirectory(dir=root) as folder:
        source = Path(folder) / ("source." + fmt)
        source.write_bytes(text.encode("utf-8"))
        command = [binary, "sync", os.path.abspath(row["video"]), str(source), "--dry-run",
                   "--reference", "audio", "--json", "--data-dir", folder]
        report = invoke(command, timeout, cancelled, folder)
        try:
            proposal = evaluate(report)
        except (KeyError, TypeError, AttributeError) as exc:
            raise ValueError("Incomplete audio evidence") from exc
        if proposal["can_preview"]:
            if report.get("cues") != len(pairs):
                raise ValueError("Engine parsed a different cue count")
            output = timing.transform(raw, row, proposal["offset_ms"], proposal["ratio"], duration)
            staged = Path(folder) / ("corrected." + fmt)
            staged.write_bytes(output)
            proposal["output_digest"] = hashlib.sha256(staged.read_bytes()).hexdigest()
        if cancelled() or edits.source_bytes(row, settled=False) != raw:
            raise ValueError("Analysis cancelled or file changed")
        return dict(proposal, version=row["version"], engine=ENGINE, policy=POLICY, duration=duration)


def verified_output(row, raw, proposal):
    if (not proposal.get("can_preview") or proposal.get("version") != row["version"]
            or proposal.get("engine") != ENGINE or proposal.get("policy") != POLICY):
        raise ValueError("Proposal expired. Analyze again.")
    output = timing.transform(raw, row, proposal["offset_ms"], proposal["ratio"], proposal.get("duration"))
    if hashlib.sha256(output).hexdigest() != proposal["output_digest"]:
        raise ValueError("Timing proposal no longer matches")
    return output
