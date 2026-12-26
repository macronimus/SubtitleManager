"""
Helpers for external subtitle language normalization and rename templates.
"""
from __future__ import annotations

import os
import re
import unicodedata
from functools import lru_cache
from typing import Any, Dict, List, Optional, Sequence, Tuple

try:
    from execution.subtitle_paths import normalize_fs_path
except ImportError:  # Running this module through a standalone worker script.
    from subtitle_paths import normalize_fs_path

try:
    from babelfish import Language, language_converters
    from babelfish.exceptions import LanguageReverseError
except ImportError:  # pragma: no cover
    Language = None  # type: ignore[assignment]
    language_converters = None  # type: ignore[assignment]

FLAG_TOKEN_MAP = {
    "forced": "forced",
    "forc": "forced",
    "fo": "forced",
    "foreign": "forced",
    "hi": "hi",
    "sdh": "hi",
    "cc": "hi",
}

UNRESOLVED_LANGUAGE_TOKENS = {
    "",
    "und",
    "unknown",
    "none",
    "null",
    "na",
    "n/a",
    "?",
    "??",
    "???",
}

LANGUAGE_ALIASES = {
    "en": ("en", "English"),
    "eng": ("en", "English"),
    "english": ("en", "English"),
    "sl": ("sl", "Slovenian"),
    "slv": ("sl", "Slovenian"),
    "slovenski": ("sl", "Slovenian"),
    "slovene": ("sl", "Slovenian"),
    "slovenian": ("sl", "Slovenian"),
    "slovenscina": ("sl", "Slovenian"),
    "slovenina": ("sl", "Slovenian"),
    "slovenscinae": ("sl", "Slovenian"),
}


normalize_path = normalize_fs_path


def _strip_accents(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value)
    return "".join(ch for ch in normalized if not unicodedata.combining(ch))


def _normalize_token(value: str) -> str:
    stripped = _strip_accents(value).lower().strip()
    return re.sub(r"[^a-z0-9]+", "", stripped)


def normalize_language_code_for_template(language_code: Optional[str]) -> Optional[str]:
    if not language_code:
        return None

    token = str(language_code).strip().lower()
    if token in LANGUAGE_ALIASES:
        return LANGUAGE_ALIASES[token][0]

    if Language is None:
        return token[:2] if len(token) >= 2 else None

    if len(token) == 3:
        try:
            return str(Language.fromalpha3b(token))
        except (LanguageReverseError, ValueError, KeyError):
            # ISO 639-3 codes outside the bibliographic table still need the general lookup.
            pass

    for probe in (token, token.replace("_", "-")):
        try:
            language = Language(probe)  # type: ignore[operator]
            return str(language)
        except Exception:
            try:
                language = Language.fromietf(probe)  # type: ignore[operator]
                return str(language)
            except Exception:
                continue
    return None


def is_unresolved_language(value: Optional[str]) -> bool:
    if value is None:
        return True
    token = _normalize_token(str(value))
    return token in UNRESOLVED_LANGUAGE_TOKENS


def resolve_language_input(value: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    if not value:
        return None, None

    raw = str(value).strip()
    if not raw:
        return None, None

    normalized_token = _normalize_token(raw)
    if not normalized_token or normalized_token in UNRESOLVED_LANGUAGE_TOKENS:
        return None, None

    if normalized_token in LANGUAGE_ALIASES:
        lang, name = LANGUAGE_ALIASES[normalized_token]
        return lang, name

    if Language is None:
        return None, None

    raw_no_region = re.sub(r"\(.*?\)", "", raw).strip()
    probes = [raw, raw.lower(), raw.replace(" ", "-"), raw_no_region, normalized_token]
    for probe in probes:
        if not probe:
            continue
        for resolver in (Language, Language.fromietf):
            try:
                language = resolver(probe)  # type: ignore[operator]
                lang_code = str(language)
                return lang_code, language_display_name(lang_code, lang_code.upper())
            except Exception:
                continue

    if len(normalized_token) == 2:
        try:
            language = Language.fromalpha2(normalized_token)  # type: ignore[operator]
            lang_code = str(language)
            return lang_code, language_display_name(lang_code, lang_code.upper())
        except Exception:
            pass

    for lang in get_supported_languages():
        normalized_name = _normalize_token(lang["name"])
        if normalized_name == normalized_token:
            return lang["code"], lang["name"]
        if normalized_name and (normalized_name.startswith(normalized_token) or normalized_token.startswith(normalized_name)):
            return lang["code"], lang["name"]

    return None, None


@lru_cache(maxsize=1)
def get_supported_languages() -> List[Dict[str, str]]:
    if Language is None:
        fallback = {}
        for _, (code, name) in LANGUAGE_ALIASES.items():
            fallback[code] = {"code": code, "name": name}
        return sorted(fallback.values(), key=lambda item: item["name"].lower())

    try:
        alpha2_converter = language_converters["alpha2"]  # type: ignore[index]
        codes = sorted(alpha2_converter.codes)
    except Exception:
        codes = []

    items: List[Dict[str, str]] = []
    for code in codes:
        try:
            language = Language.fromalpha2(code)  # type: ignore[operator]
            name = getattr(language, "name", code.upper())
            items.append({"code": str(language), "name": str(name)})
        except Exception:
            continue

    return sorted(items, key=lambda item: item["name"].lower())


def language_display_name(language_code: Optional[str], fallback: Optional[str] = None) -> Optional[str]:
    alpha2 = normalize_language_code_for_template(language_code)
    if not alpha2:
        return fallback
    if Language is None:
        return fallback or alpha2.upper()
    try:
        language = Language(alpha2)  # type: ignore[operator]
        return getattr(language, "name", fallback or alpha2.upper())
    except Exception:
        return fallback or alpha2.upper()


def sanitize_language_label(label: Optional[str]) -> Optional[str]:
    if not label:
        return None
    collapsed = re.sub(r"\s+", " ", str(label)).strip()
    if not collapsed:
        return None
    cleaned = re.sub(r"[^A-Za-z0-9 ]+", "", collapsed)
    cleaned = re.sub(r"\s+", "", cleaned)
    return cleaned[:32] if cleaned else None


def _extract_language_from_tokens(tokens: Sequence[str]) -> Tuple[Optional[str], Optional[str]]:
    best: Tuple[int, Optional[str], Optional[str]] = (-1, None, None)
    for token in tokens:
        normalized = _normalize_token(token)
        if not normalized:
            continue

        if normalized in LANGUAGE_ALIASES:
            lang, name = LANGUAGE_ALIASES[normalized]
            score = 120 if len(normalized) <= 3 else 100
            if score > best[0]:
                best = (score, lang, name)
            continue

        if Language is None:
            continue

        for candidate in (token.strip(), normalized):
            if not candidate:
                continue
            try:
                language = Language(candidate)  # type: ignore[operator]
            except Exception:
                try:
                    language = Language.fromietf(candidate)  # type: ignore[operator]
                except Exception:
                    continue
            lang = str(language)
            name = getattr(language, "name", lang.upper())
            score = 90 if len(normalized) <= 3 else 70
            if score > best[0]:
                best = (score, lang, name)
            break

    return best[1], best[2]


def detect_normalized_language(
    suffix: str,
    current_language: Optional[str] = None,
) -> Dict[str, Any]:
    raw_tokens = [token for token in re.split(r"[._\-\s\[\]\(\)]+", suffix or "") if token]
    flags: List[str] = []
    for token in raw_tokens:
        mapped = FLAG_TOKEN_MAP.get(_normalize_token(token))
        if mapped and mapped not in flags:
            flags.append(mapped)

    normalized_lang, normalized_name = _extract_language_from_tokens(raw_tokens)

    current_alpha2 = normalize_language_code_for_template(current_language)
    detected_by_normalization = False
    if normalized_lang:
        detected_by_normalization = current_alpha2 in (None, "", "und")
    elif current_alpha2 and current_alpha2 != "und":
        normalized_lang = current_alpha2
        normalized_name = language_display_name(current_alpha2, current_alpha2.upper())

    return {
        "normalized_lang": normalized_lang,
        "normalized_language_name": normalized_name,
        "normalized_flags": flags,
        "detected_by_normalization": detected_by_normalization,
    }


def build_renamed_subtitle_path(
    video_path: str,
    subtitle_path: str,
    normalized_lang: Optional[str],
    normalized_language_name: Optional[str] = None,
    normalized_flags: Optional[Sequence[str]] = None,
) -> Tuple[Optional[str], bool]:
    """Build target subtitle path using template <video>.<lang>[.<flags>|.<index>_<label>].ext."""
    lang = normalize_language_code_for_template(normalized_lang)
    if not lang:
        return None, False

    subtitle_ext = os.path.splitext(subtitle_path)[1] or ".srt"
    video_root = os.path.splitext(video_path)[0]
    flags: List[str] = []
    for flag in normalized_flags or []:
        normalized_flag = str(flag).strip().lower()
        if normalized_flag in ("forced", "hi") and normalized_flag not in flags:
            flags.append(normalized_flag)

    suffix_parts = [lang] + flags
    base_target = f"{video_root}.{'.'.join(suffix_parts)}{subtitle_ext}"
    if normalize_path(base_target) == normalize_path(subtitle_path):
        return base_target, False
    if not os.path.exists(base_target):
        return base_target, False

    label_token = (
        sanitize_language_label(normalized_language_name)
        or sanitize_language_label(language_display_name(lang, lang.upper()))
        or lang.upper()
    )

    for index in range(2, 1000):
        if flags:
            indexed_parts = [lang] + flags[:-1] + [f"{index}_{flags[-1]}"]
            candidate = f"{video_root}.{'.'.join(indexed_parts)}{subtitle_ext}"
        else:
            candidate = f"{video_root}.{lang}.{index}_{label_token}{subtitle_ext}"
        if normalize_path(candidate) == normalize_path(subtitle_path):
            return candidate, True
        if not os.path.exists(candidate):
            return candidate, True

    return None, True


def analyze_external_subtitle(
    video_path: str,
    subtitle_path: str,
    current_language: Optional[str],
) -> Dict[str, Any]:
    """Return normalized language metadata for an external subtitle."""
    video_name = os.path.basename(video_path)
    subtitle_name = os.path.basename(subtitle_path)
    video_root = os.path.splitext(video_name)[0]
    subtitle_root = os.path.splitext(subtitle_name)[0]

    suffix = ""
    if subtitle_root.startswith(video_root):
        suffix = subtitle_root[len(video_root) :].lstrip("._-")

    detection = detect_normalized_language(suffix, current_language=current_language)
    preview_path = None
    if detection["detected_by_normalization"] and detection["normalized_lang"]:
        normalized_lang = normalize_language_code_for_template(detection["normalized_lang"])
        # Subdir-copy v2 names commonly use numbered source labels:
        # <video>.<lang>.<index>_<label>.<ext>
        # Treat this format as already acceptable to avoid normalize action churn.
        if normalized_lang:
            expected_prefix = f"{video_root}.{normalized_lang}.".lower()
            subtitle_lower = subtitle_root.lower()
            if subtitle_lower.startswith(expected_prefix):
                suffix_token = subtitle_root[len(expected_prefix):]
                if re.match(r"^\d+_.+$", suffix_token):
                    detection["rename_preview_path"] = None
                    return detection
        preview_path, _ = build_renamed_subtitle_path(
            video_path=video_path,
            subtitle_path=subtitle_path,
            normalized_lang=detection["normalized_lang"],
            normalized_language_name=detection["normalized_language_name"],
            normalized_flags=detection["normalized_flags"],
        )
        if preview_path and normalize_path(preview_path) == normalize_path(subtitle_path):
            preview_path = None

    detection["rename_preview_path"] = preview_path
    return detection
