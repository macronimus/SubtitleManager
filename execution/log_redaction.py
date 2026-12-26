"""Download-only masking. Each export gets its own aliases and keeps media paths."""
import hmac
import ipaddress
import re
import secrets
from typing import Iterable, Iterator
from urllib.parse import quote, quote_plus

from execution.provider_diagnostics import redact_text


# Only redact lines actually served to the viewer. Otherwise an arbitrary-text
# endpoint could be used to check guesses against configured provider passwords.
_VIEW_KEY = secrets.token_bytes(32)


def _line(entry: dict) -> str:
    timestamp = entry.get("timestamp_iso") or entry.get("timestamp", "")
    return f"[{timestamp}] {entry['level']} [{entry['domain']}] {entry['message']}\n"


def _signature(line: str) -> str:
    return hmac.digest(_VIEW_KEY, line.encode(), "sha256").hex()


def sign_log_entries(entries: list) -> list:
    for entry in entries:
        entry["download_signature"] = _signature(_line(entry))
    return entries


def shown_log_lines(entries: list) -> Iterator[str]:
    for entry in entries:
        line = _line(entry)
        signature = entry.get("download_signature", "")
        if not signature.isascii() or not hmac.compare_digest(_signature(line), signature):
            raise ValueError("Refresh the log viewer before downloading.")
        yield line


_HEADER = re.compile(r"""(?i)(\b(?:proxy-authorization|authorization|(?:set-)?cookie)s?["']?\s*[:=]\s*).*""")
_FIELD = re.compile(
    r"""(?ix)(?<![\w?&-])(?P<key>user(?:name)?|login|pass(?:word|wd)?|pwd|(?:x-)?api[-_]?key|"""
    r"""(?:(?:access|refresh|id|session|(?:x-)?auth)[-_]?)?token|secret|client[-_]?secret|auth|session(?:[-_]?id)?)"""
    r"""["']?\s*[:=]\s*(?P<value>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\s,;&}\]]+)"""
)
_BEARER = re.compile(r"(?i)\b(Bearer|Basic)\s+[a-z0-9._~+/\-=]+")
_USERINFO = re.compile(r"(?i)(\b[a-z][a-z0-9+.-]*://)[^/\s@]+@")
_QUERY = re.compile(r"""([?&][^\s=?&#'"]+=)[^\s&#'"]+""")
_EMAIL = re.compile(r"(?i)(?<![\w.+%-])[\w.+%-]+@[\w.-]+\.[a-z]{2,}\b")
_IP = re.compile(
    r"(?i)(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?!\w|\.\d)"
    r"|(?<![\w:])(?:[a-f0-9]{0,4}:){2,}[a-f0-9:]*(?:\.\d{1,3}){0,3}(?!\w)"
)
_HOST = re.compile(
    r"""(?ix)(?P<prefix>(?<![\w.:\\])\\\\|(?<![\w:/])//|://|\bhost(?:name)?['"]?\s*[:=]\s*['"]?)"""
    r"""(?P<name>[\w-]+(?:\.[\w-]+)*)"""
    r"""|(?<![\w.-])(?:[\w-]+\.)+(?:local|lan|internal|home|localdomain|home\.arpa)\b"""
)


class LogRedactor:
    def __init__(self, credentials: dict):
        values = {v for fields in credentials.values() for v in fields.values() if v}
        variants = {s for v in values for s in (v, quote(v, safe=""), quote_plus(v))}
        # A short login like "en" must not rewrite "token", "Friends" or ".en.srt".
        self.secrets = sorted((s for s in variants if len(s) >= 5), key=len, reverse=True)
        short = "|".join(re.escape(s) for s in variants if len(s) < 5)
        self.short = re.compile(rf"(?<![\w.])(?:{short})(?![\w.])", re.I) if short else None
        self.aliases = {}

    def _alias(self, kind: str, value: str) -> str:
        aliases = self.aliases.setdefault(kind, {})
        number = aliases.setdefault(value.casefold(), len(aliases) + 1)
        return f"[{kind}_{number}]"

    def _field(self, match: re.Match) -> str:
        value = match["value"]
        masked = "[REDACTED]"
        if match["key"].lower() in {"user", "username", "login"}:
            masked = self._alias("USER", value.strip("'\""))
        return match[0][:-len(value)] + masked

    def _address(self, match: re.Match) -> str:
        if re.search(r"(?i)\bversion[ :=]+$", match.string[max(0, match.start() - 12):match.start()]):
            return match[0]
        if match[0].count(":") == 2 and "::" not in match[0]:
            return match[0]
        try:
            address = ipaddress.ip_address(match[0])
        except ValueError:
            return match[0]  # Timestamps and version numbers.
        return self._alias("IP", str(address))

    def _host(self, match: re.Match) -> str:
        name = match["name"] or match[0]
        prefix = match["prefix"] or ""
        if "." in name and prefix and not re.search(r"(?i)\.(local|lan|internal|home|localdomain|home\.arpa)$", name):
            return match[0]  # Keep public provider domains.
        return prefix + self._alias("HOST", name)

    def line(self, text: str) -> str:
        text = _HEADER.sub(r"\1[REDACTED]", text)
        text = _USERINFO.sub(r"\1", text)
        # Match complete saved values before splitting a field at spaces or punctuation.
        text = redact_text(text, self.secrets)
        text = _QUERY.sub(r"\1[REDACTED]", text)
        text = _BEARER.sub(r"\1 [REDACTED]", text)
        text = _FIELD.sub(self._field, text)
        text = _EMAIL.sub(lambda m: self._alias("EMAIL", m[0]), text)
        text = _IP.sub(self._address, text)
        text = _HOST.sub(self._host, text)
        if self.short:
            text = self.short.sub("[REDACTED]", text)
        return text

    def stream(self, chunks: Iterable[bytes]) -> Iterator[bytes]:
        # A credential or a UTF-8 character may straddle two file reads.
        pending = bytearray()
        for chunk in chunks:
            if b"\n" not in chunk:
                pending.extend(chunk)
                continue
            lines = chunk.split(b"\n")
            lines[0] = pending + lines[0]
            pending = bytearray(lines.pop())
            yield "".join(self.line(line.decode("utf-8", "replace")) + "\n" for line in lines).encode()
        if pending:
            yield self.line(pending.decode("utf-8", "replace")).encode()
