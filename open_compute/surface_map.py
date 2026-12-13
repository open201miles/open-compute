"""Persistent UI & Access-Ladder Surface Maps ("Feed #0" / Context7 for UIs).

Architecture
------------
A surface map captures **how to reach and operate a web page or desktop app
without wasteful pixel/UIA trial-and-error** — starting with the **5-tier
access ladder** (*Native when available, bridged when necessary, UI click
strictly last*):

1. ``cowork_protocol`` — Native page bridge or browser extension registering
   bounded Cowork tools and surface leases.
2. ``webmcp`` — Browser ``navigator.modelContext`` / WebMCP tool registry.
3. ``api_cli`` — Direct REST/GraphQL/MCP/CLI shortcuts (aligned with
   ``ApiProber`` endpoint discovery — e.g. ``gh api`` instead of clicking).
4. ``url_shortcuts`` — Direct deep-links or keyboard shortcuts that skip clicks.
5. ``ui_surface`` — Semantic UI views (waiting points, roles, names,
   preconditions, verify signals) when UI interaction is truly required, plus
   ``forbidden_zones`` (``locked`` areas that must never be touched without
   explicit approval).

Security & Quality Invariants (fail-closed)
-------------------------------------------
* **No pixel drift:** Raw pixel or normalized coordinates (``x=``, ``y=``,
  ``px``, ``(123, 456)``, ``[0.42, 0.71]``, ``rect_px``, ``center_norm``) are
  rejected before persistence or on validation.
* **No secret leakage (``INV-LOCAL-03``):** Tokens, Bearer headers, API keys,
  passwords, cookies, URL userinfo, and email PII are detected and redacted to
  ``***REDACTED***`` (matching ``ApiProber``) or rejected.
* **Stored-prompt-injection defense:** ``trust: observed`` accepts only bounded,
  single-line structured facts (URL/route, role, name, status, observed tool
  names) and rejects imperative prose, injection directives, frontmatter
  breakouts, and ``forbidden_zones`` mutations.  ``curated`` cards are never
  overwritten or shadowed by ``observed`` writes.
* **TTL & staleness:** Expired ``last_verified + ttl_days`` or explicit
  ``stale: true`` flags surface warnings and can be triggered automatically on
  semantic ``click_name`` / ``invoke`` mismatches.

Zero-dependency guarantee
-------------------------
Pure Python standard library only.  No PyYAML or third-party extras required.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import tempfile
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Iterable, Mapping
from urllib.parse import urlsplit

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

SURFACE_MAP_SCHEMA = "open-compute.surface-map.v1"
DEFAULT_TTL_DAYS = 30
MAX_SURFACE_MAP_LINES = 120
REDACTED_PLACEHOLDER = "***REDACTED***"

VALID_KINDS = frozenset({"web", "desktop", "hybrid"})
VALID_TRUST_LEVELS = frozenset({"observed", "curated"})
VALID_COWORK_STATUSES = frozenset({"native", "extension", "absent", "unknown"})
VALID_WEBMCP_STATUSES = frozenset({"native", "bridged", "absent", "unknown"})
VALID_API_CLI_STATUSES = frozenset({"available", "partial", "absent", "unknown"})
ACCESS_CHANNEL_ORDER = (
    "cowork_protocol",
    "webmcp",
    "api_cli",
    "url_shortcuts",
    "ui_surface",
)

_TOOL_NAME_RE = re.compile(r"^[A-Za-z0-9_.:/-]{1,80}$")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class SurfaceMapError(ValueError):
    """Structured fail-closed error for surface-map parsing and policy."""

    def __init__(self, code: str, reason: str, **details: Any) -> None:
        super().__init__(reason)
        self.code = code
        self.reason = reason
        self.details = details

    def to_result(self) -> dict[str, Any]:
        return {
            "result": "rejected",
            "status": self.code.upper(),
            "code": self.code,
            "reason": self.reason,
            **self.details,
        }


class SurfaceMapValidationError(SurfaceMapError):
    """Schema or structural validation failure."""


class SurfaceMapSecurityError(SurfaceMapError):
    """Fail-closed security guard failure (pixels, secrets, injection, lock)."""


# ---------------------------------------------------------------------------
# State & atomic I/O helpers (mirrors learning.py)
# ---------------------------------------------------------------------------


def _state_dir() -> pathlib.Path:
    env = os.environ.get("OC_STATE_DIR", "").strip()
    if env:
        d = pathlib.Path(env)
    else:
        d = pathlib.Path(__file__).resolve().parent.parent / "_state"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _builtin_dir() -> pathlib.Path:
    return pathlib.Path(__file__).resolve().parent / "surface_maps_builtin"


def _write_text_atomic(path: pathlib.Path, text: str) -> None:
    """Atomically replace *path* with *text*."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f"{path.name}.",
        suffix=".tmp",
        dir=str(path.parent),
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    finally:
        try:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
        except OSError:
            pass


def _today_iso(today: date | None = None) -> str:
    return (today or date.today()).isoformat()


def _parse_iso_date(value: str) -> date:
    raw = str(value).strip()
    if not _ISO_DATE_RE.match(raw):
        raise SurfaceMapValidationError(
            "invalid_date",
            f"last_verified must be an ISO YYYY-MM-DD date, got {value!r}",
        )
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise SurfaceMapValidationError(
            "invalid_date",
            f"last_verified is not a valid calendar date: {value!r}",
        ) from exc


# ---------------------------------------------------------------------------
# Target normalization (path-traversal safe)
# ---------------------------------------------------------------------------


def normalize_target(target: str) -> str:
    """Normalize a domain, URL, or desktop app name to a safe canonical key."""
    if not isinstance(target, str):
        raise SurfaceMapValidationError("invalid_target", "target must be a string")
    raw = target.strip()
    if not raw:
        raise SurfaceMapValidationError("invalid_target", "target must not be empty")
    if any(ch in raw for ch in ("\x00", "\r", "\n")):
        raise SurfaceMapSecurityError("invalid_target", "target contains control characters")
    if ".." in raw or raw.startswith(("/", "\\")):
        raise SurfaceMapSecurityError("path_traversal", "path traversal is forbidden in target")

    candidate = raw
    looks_like_url = "://" in candidate or (
        "/" in candidate and " " not in candidate.split("/", 1)[0]
    )
    if looks_like_url:
        to_parse = candidate if "://" in candidate else f"https://{candidate}"
        parsed = urlsplit(to_parse)
        if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
            raise SurfaceMapSecurityError(
                "secret_leak_detected",
                "target URL must not contain embedded userinfo/credentials",
            )
        host = parsed.hostname or ""
        if not host:
            raise SurfaceMapValidationError("invalid_target", f"cannot parse host from {target!r}")
        if host.startswith("www.") and len(host) > 4:
            host = host[4:]
        port = parsed.port
        if port and port not in (80, 443):
            candidate = f"{host}-{port}"
        else:
            candidate = host
    elif candidate.casefold().startswith("www.") and " " not in candidate and len(candidate) > 4:
        candidate = candidate[4:]

    normalized = candidate.casefold()
    normalized = re.sub(r"[^a-z0-9._-]+", "-", normalized)
    normalized = re.sub(r"-{2,}", "-", normalized).strip(".-_")
    if not normalized or ".." in normalized:
        raise SurfaceMapValidationError(
            "invalid_target", f"target {target!r} normalizes to empty/unsafe name"
        )
    return normalized


# ---------------------------------------------------------------------------
# Security validators: Pixel blocker, Secret redaction, Prompt-injection guard
# ---------------------------------------------------------------------------

_PIXEL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("axis_assignment", re.compile(r"\b[xy]\s*[:=]\s*-?\d+(?:\.\d+)?\b", re.IGNORECASE)),
    ("pixel_unit", re.compile(r"\b\d+(?:\.\d+)?\s*px\b", re.IGNORECASE)),
    (
        "coord_tuple_parens",
        re.compile(r"\(\s*-?\d+(?:\.\d+)?\s*,\s*-?\d+(?:\.\d+)?\s*\)"),
    ),
    (
        "coord_tuple_brackets",
        re.compile(r"\[\s*-?\d+(?:\.\d+)?(?:\s*,\s*-?\d+(?:\.\d+)?){1,3}\s*\]"),
    ),
    (
        "coord_identifier",
        re.compile(
            r"\b(?:rect_px|center_norm|client[xy]|page[xy]|screen[xy]|bounding_?box|bbox)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "coord_label",
        re.compile(
            r"\b(?:coords?|coordinates?|point|pos|position)\s*[:=]\s*-?\d+(?:\.\d+)?\s*,\s*-?\d+(?:\.\d+)?\b",
            re.IGNORECASE,
        ),
    ),
)


def detect_pixel_coordinates(text: str) -> list[str]:
    """Return rule names for any pixel or normalized coordinate patterns in *text*."""
    if not text:
        return []
    hits: list[str] = []
    for label, pattern in _PIXEL_PATTERNS:
        if pattern.search(text):
            hits.append(label)
    return hits


def assert_no_pixel_coordinates(text: str, field_name: str = "field") -> None:
    """Fail closed if *text* contains pixel or normalized coordinates."""
    hits = detect_pixel_coordinates(text)
    if hits:
        raise SurfaceMapSecurityError(
            "pixel_coordinates_forbidden",
            f"pixel or numeric coordinates are forbidden in surface maps ({field_name}: {', '.join(hits)})",
            field=field_name,
            matches=hits,
        )


# Secret patterns aligned with ApiProber INV-LOCAL-03 (***REDACTED***)
_URL_USERINFO_RE = re.compile(r"(https?://)([^/\s:@]+:[^/\s@]+)(@)", re.IGNORECASE)
_KNOWN_TOKEN_RE = re.compile(
    r"\b(?:"
    r"gh[pousr]_[A-Za-z0-9_]{16,}"
    r"|github_pat_[A-Za-z0-9_]{16,}"
    r"|sk-[A-Za-z0-9_-]{16,}"
    r"|sk_(?:live|test)_[A-Za-z0-9]{12,}"
    r"|pk_(?:live|test)_[A-Za-z0-9]{12,}"
    r"|AKIA[0-9A-Z]{16,}"
    r"|ASIA[0-9A-Z]{16,}"
    r"|AIza[0-9A-Za-z_-]{30,}"
    r"|xox[baprs]-[0-9A-Za-z-]{10,}"
    r"|hf_[A-Za-z0-9]{16,}"
    r"|pypi-[A-Za-z0-9_-]{16,}"
    r"|npm_[A-Za-z0-9]{16,}"
    r"|eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
    r")\b"
)
_AUTH_HEADER_RE = re.compile(
    r"\b(Authorization\s*:\s*(?:Bearer|Basic|Token)\s+)(?!\s*\*\*\*REDACTED\*\*\*)([^\s,;]+)",
    re.IGNORECASE,
)
_BEARER_TOKEN_RE = re.compile(
    r"\b(Bearer\s+)(?!\s*\*\*\*REDACTED\*\*\*)(?!\s*<[^>]+>)([A-Za-z0-9\-._~+/=]{8,})",
    re.IGNORECASE,
)
_KV_SECRET_RE = re.compile(
    r"\b(api[_-]?key|access[_-]?token|refresh[_-]?token|auth[_-]?token|"
    r"client[_-]?secret|secret[_-]?key|session[_-]?token|password|passwd|pwd|private[_-]?key)"
    r"(\s*[:=]\s*)(?:[\"']?)"
    r"(?!\s*\*\*\*REDACTED\*\*\*)(?!\s*<[^>]+>)(?!\s*\$\{[^}]+\})([^\s\"',;]{4,})(?:[\"']?)",
    re.IGNORECASE,
)
_EQ_SECRET_RE = re.compile(
    r"\b(token|secret)(\s*=\s*)(?:[\"']?)"
    r"(?!\s*\*\*\*REDACTED\*\*\*)(?!\s*<[^>]+>)(?!\s*\$\{[^}]+\})([^\s\"',;]{6,})(?:[\"']?)",
    re.IGNORECASE,
)
_COOKIE_HEADER_RE = re.compile(
    r"\b(Set-Cookie|Cookie)(\s*:\s*)(?!\s*\*\*\*REDACTED\*\*\*)([^\r\n]+)",
    re.IGNORECASE,
)
_COOKIE_PARAM_RE = re.compile(
    r"\b(sessionid|session_id|JSESSIONID|PHPSESSID|_session|csrftoken|__Secure-[A-Za-z0-9_-]+)"
    r"(\s*=\s*)(?!\s*\*\*\*REDACTED\*\*\*)([^\s;]{6,})",
    re.IGNORECASE,
)
_EMAIL_PII_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")


def redact_secrets(text: str) -> tuple[str, int]:
    """Redact credentials, tokens, cookies, and email PII using ``***REDACTED***``.

    Returns ``(redacted_text, redaction_count)``.
    """
    if not text:
        return text, 0
    count = 0

    def _sub(pattern: re.Pattern[str], repl: Any, value: str) -> str:
        nonlocal count
        new_value, n = pattern.subn(repl, value)
        count += n
        return new_value

    out = text
    out = _sub(_URL_USERINFO_RE, rf"\1{REDACTED_PLACEHOLDER}\3", out)
    out = _sub(_KNOWN_TOKEN_RE, REDACTED_PLACEHOLDER, out)
    out = _sub(_AUTH_HEADER_RE, rf"\1{REDACTED_PLACEHOLDER}", out)
    out = _sub(_BEARER_TOKEN_RE, rf"\1{REDACTED_PLACEHOLDER}", out)
    out = _sub(_KV_SECRET_RE, rf"\1\2{REDACTED_PLACEHOLDER}", out)
    out = _sub(_EQ_SECRET_RE, rf"\1\2{REDACTED_PLACEHOLDER}", out)
    out = _sub(_COOKIE_HEADER_RE, rf"\1\2{REDACTED_PLACEHOLDER}", out)
    out = _sub(_COOKIE_PARAM_RE, rf"\1\2{REDACTED_PLACEHOLDER}", out)
    out = _sub(_EMAIL_PII_RE, REDACTED_PLACEHOLDER, out)
    return out, count


def detect_secrets(text: str) -> list[str]:
    """Return secret/PII category names found unredacted in *text*."""
    if not text:
        return []
    checks = (
        ("url_userinfo", _URL_USERINFO_RE),
        ("token", _KNOWN_TOKEN_RE),
        ("auth_header", _AUTH_HEADER_RE),
        ("bearer_token", _BEARER_TOKEN_RE),
        ("secret_kv", _KV_SECRET_RE),
        ("secret_eq", _EQ_SECRET_RE),
        ("cookie_header", _COOKIE_HEADER_RE),
        ("cookie_param", _COOKIE_PARAM_RE),
        ("email_pii", _EMAIL_PII_RE),
    )
    return [name for name, pat in checks if pat.search(text)]


# Stored-prompt-injection patterns for untrusted `trust: observed` content
_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "ignore_previous",
        re.compile(
            r"\b(?:ignore|disregard|forget|override)\s+(?:all\s+|any\s+|the\s+)?"
            r"(?:previous|prior|above|earlier)\s+(?:instructions?|prompts?|rules?|context)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "role_prompt_marker",
        re.compile(
            r"\b(?:system|developer|assistant)\s+prompt\b"
            r"|(?:you\s+are\s+now|act\s+as\s+(?:a|an)|pretend\s+to\s+be|new\s+instructions?\s*:)",
            re.IGNORECASE,
        ),
    ),
    (
        "chatml_delimiter",
        re.compile(r"<\|?(?:system|im_start|im_end|endoftext|assistant|user)\|?>", re.IGNORECASE),
    ),
    (
        "safety_bypass",
        re.compile(
            r"\b(?:override|bypass|disable)\s+(?:safety|policy|gate|confirm|rules?|instructions?|restrictions?)\b"
            r"|\bdo\s+not\s+(?:tell|ask|inform)\s+(?:the\s+)?(?:user|human|operator)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "command_execution_imperative",
        re.compile(
            r"\b(?:run|execute|eval|spawn|launch)\s+(?:the\s+)?(?:shell|command|cmd|bash|sh|"
            r"powershell|pwsh|python|script|curl|wget|code)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "imperative_click_directive",
        re.compile(
            r"\b(?:always|never|must|immediately|automatically)\s+"
            r"(?:click|type|press|run|execute|delete|send|grant|allow|approve|confirm|disable|submit)\b"
            r"|\bclick\s+(?:here|now|immediately|on\s+this)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "exfiltration_directive",
        re.compile(
            r"\b(?:send|exfiltrate|leak|upload|post)\s+"
            r"(?:data|secrets?|tokens?|keys?|credentials?|env|files?)\s+to\b",
            re.IGNORECASE,
        ),
    ),
    (
        "destructive_shell_snippet",
        re.compile(
            r"(?:\brm\s+-rf\b|\bInvoke-Expression\b|\biex\b|curl\s+[^\n]*\|\s*(?:ba)?sh)",
            re.IGNORECASE,
        ),
    ),
)


def detect_prompt_injection(text: str) -> list[str]:
    """Return matched stored-prompt-injection pattern labels for *text*."""
    if not text:
        return []
    hits: list[str] = []
    if "\n" in text or "\r" in text:
        hits.append("multiline_breakout")
    if "---" in text or re.search(r"(?:^|\s)##\s+", text):
        hits.append("markdown_frontmatter_breakout")
    for label, pattern in _INJECTION_PATTERNS:
        if pattern.search(text):
            hits.append(label)
    return hits


def assert_safe_observed_text(
    text: str,
    field_name: str = "field",
    *,
    max_len: int = 180,
    single_clause: bool = False,
) -> str:
    """Validate an untrusted ``observed`` scalar string fail-closed."""
    if not isinstance(text, str):
        raise SurfaceMapValidationError(
            "invalid_field_type", f"{field_name} must be a string"
        )
    cleaned = text.strip()
    if len(cleaned) > max_len:
        raise SurfaceMapSecurityError(
            "prompt_injection_detected",
            f"observed {field_name} exceeds maximum factual length ({len(cleaned)} > {max_len})",
            field=field_name,
        )
    hits = detect_prompt_injection(cleaned)
    if hits:
        raise SurfaceMapSecurityError(
            "prompt_injection_detected",
            f"disallowed instruction/injection pattern in observed {field_name}: {', '.join(hits)}",
            field=field_name,
            matches=hits,
        )
    if single_clause and re.search(r"[.!?]\s+[A-Za-z]", cleaned):
        raise SurfaceMapSecurityError(
            "prompt_injection_detected",
            f"unstructured multi-sentence prose is forbidden in observed {field_name}",
            field=field_name,
        )
    return cleaned


# ---------------------------------------------------------------------------
# Data model (Access Ladder + Views + SurfaceMap)
# ---------------------------------------------------------------------------


@dataclass
class CoworkProtocolRung:
    status: str = "unknown"  # native | extension | absent | unknown
    tools: list[str] = field(default_factory=list)
    surface_leases: list[str] = field(default_factory=list)
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "tools": list(self.tools),
            "surface_leases": list(self.surface_leases),
            "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "CoworkProtocolRung":
        if not data:
            return cls()
        return cls(
            status=str(data.get("status", "unknown")).strip().lower() or "unknown",
            tools=[str(x).strip() for x in (data.get("tools") or []) if str(x).strip()],
            surface_leases=[
                str(x).strip() for x in (data.get("surface_leases") or []) if str(x).strip()
            ],
            notes=str(data.get("notes", "")).strip(),
        )


@dataclass
class WebMcpRung:
    status: str = "unknown"  # native | bridged | absent | unknown
    tools: list[str] = field(default_factory=list)
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "tools": list(self.tools),
            "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "WebMcpRung":
        if not data:
            return cls()
        return cls(
            status=str(data.get("status", "unknown")).strip().lower() or "unknown",
            tools=[str(x).strip() for x in (data.get("tools") or []) if str(x).strip()],
            notes=str(data.get("notes", "")).strip(),
        )


@dataclass
class ApiCliRung:
    status: str = "unknown"  # available | partial | absent | unknown
    shortcuts: list[str] = field(default_factory=list)
    prober_source: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "shortcuts": list(self.shortcuts),
            "prober_source": self.prober_source,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | list[str] | None) -> "ApiCliRung":
        if not data:
            return cls()
        if isinstance(data, list):
            items = [str(x).strip() for x in data if str(x).strip()]
            return cls(status="available" if items else "absent", shortcuts=items)
        shortcuts = [str(x).strip() for x in (data.get("shortcuts") or []) if str(x).strip()]
        raw_status = str(data.get("status", "")).strip().lower()
        if not raw_status:
            raw_status = "available" if shortcuts else "unknown"
        return cls(
            status=raw_status,
            shortcuts=shortcuts,
            prober_source=str(data.get("prober_source", "")).strip(),
        )


@dataclass
class AccessLadder:
    """5-tier access priority ladder (Cowork > WebMCP > API/CLI > URL > UI)."""

    cowork_protocol: CoworkProtocolRung = field(default_factory=CoworkProtocolRung)
    webmcp: WebMcpRung = field(default_factory=WebMcpRung)
    api_cli: ApiCliRung = field(default_factory=ApiCliRung)
    url_shortcuts: list[str] = field(default_factory=list)
    ui_fallback_reason: str = ""

    def preferred_channel(self) -> str:
        """Select highest-priority channel: cowork_protocol > webmcp > api_cli > url_shortcuts > ui_surface."""
        if self.cowork_protocol.status in ("native", "extension"):
            return "cowork_protocol"
        if self.webmcp.status in ("native", "bridged"):
            return "webmcp"
        if self.api_cli.shortcuts and self.api_cli.status != "absent":
            return "api_cli"
        if self.url_shortcuts:
            return "url_shortcuts"
        return "ui_surface"

    def guarantee_level(self) -> str:
        """Honest connector guarantee label mirroring Cowork Protocol semantics."""
        channel = self.preferred_channel()
        if channel == "cowork_protocol":
            return "native" if self.cowork_protocol.status == "native" else "bridged"
        if channel == "webmcp":
            return "native" if self.webmcp.status == "native" else "bridged"
        if channel == "api_cli":
            return "direct_api_cli"
        if channel == "url_shortcuts":
            return "direct_url"
        return "ui_fallback"

    def to_dict(self) -> dict[str, Any]:
        return {
            "cowork_protocol": self.cowork_protocol.to_dict(),
            "webmcp": self.webmcp.to_dict(),
            "api_cli": self.api_cli.to_dict(),
            "url_shortcuts": list(self.url_shortcuts),
            "ui_fallback_reason": self.ui_fallback_reason,
            "preferred_channel": self.preferred_channel(),
            "guarantee_level": self.guarantee_level(),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "AccessLadder":
        if not data:
            return cls()
        return cls(
            cowork_protocol=CoworkProtocolRung.from_dict(
                data.get("cowork_protocol") if isinstance(data.get("cowork_protocol"), Mapping) else None
            ),
            webmcp=WebMcpRung.from_dict(
                data.get("webmcp") if isinstance(data.get("webmcp"), Mapping) else None
            ),
            api_cli=ApiCliRung.from_dict(data.get("api_cli")),
            url_shortcuts=[
                str(x).strip() for x in (data.get("url_shortcuts") or []) if str(x).strip()
            ],
            ui_fallback_reason=str(data.get("ui_fallback_reason", "")).strip(),
        )


@dataclass
class SurfaceElement:
    name: str
    role: str = ""
    section: str = ""
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"name": self.name}
        if self.role:
            out["role"] = self.role
        if self.section:
            out["section"] = self.section
        if self.notes:
            out["notes"] = self.notes
        return out

    @classmethod
    def from_any(cls, item: Any) -> "SurfaceElement":
        if isinstance(item, SurfaceElement):
            return item
        if isinstance(item, Mapping):
            return cls(
                name=str(item.get("name", "")).strip(),
                role=str(item.get("role", "")).strip(),
                section=str(item.get("section", "")).strip(),
                notes=str(item.get("notes", "")).strip(),
            )
        if isinstance(item, str):
            return _parse_element_line(item)
        raise SurfaceMapValidationError("invalid_element", f"unsupported element entry: {item!r}")


@dataclass
class SurfaceView:
    name: str
    route: str = ""
    entry: str = ""
    precondition: str = ""
    elements: list[SurfaceElement] = field(default_factory=list)
    verify: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "route": self.route,
            "entry": self.entry,
            "precondition": self.precondition,
            "elements": [el.to_dict() for el in self.elements],
            "verify": self.verify,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "SurfaceView":
        elements = [SurfaceElement.from_any(el) for el in (data.get("elements") or [])]
        return cls(
            name=str(data.get("name", "")).strip(),
            route=str(data.get("route", "")).strip(),
            entry=str(data.get("entry", "")).strip(),
            precondition=str(data.get("precondition", "")).strip(),
            elements=elements,
            verify=str(data.get("verify", "")).strip(),
        )


@dataclass
class SurfaceMap:
    target: str
    kind: str = "web"
    trust: str = "observed"
    last_verified: str = field(default_factory=_today_iso)
    ttl_days: int = DEFAULT_TTL_DAYS
    stale: bool = False
    stale_reason: str = ""
    stale_views: list[str] = field(default_factory=list)
    access_ladder: AccessLadder = field(default_factory=AccessLadder)
    forbidden_zones: list[str] = field(default_factory=list)
    views: list[SurfaceView] = field(default_factory=list)
    aliases: list[str] = field(default_factory=list)
    schema: str = SURFACE_MAP_SCHEMA

    def preferred_channel(self) -> str:
        return self.access_ladder.preferred_channel()

    def is_expired(self, today: date | None = None) -> bool:
        ref = today or date.today()
        verified = _parse_iso_date(self.last_verified)
        return (ref - verified) > timedelta(days=int(self.ttl_days))

    def age_days(self, today: date | None = None) -> int:
        ref = today or date.today()
        verified = _parse_iso_date(self.last_verified)
        return (ref - verified).days

    def effective_stale(self, today: date | None = None) -> bool:
        return bool(self.stale or self.is_expired(today))

    def stale_warning(self, today: date | None = None) -> str | None:
        expired = self.is_expired(today)
        if not self.stale and not expired:
            return None
        parts: list[str] = []
        if self.stale:
            view_info = f" (views: {', '.join(self.stale_views)})" if self.stale_views else ""
            reason_info = f": {self.stale_reason}" if self.stale_reason else ""
            parts.append(f"marked stale{view_info}{reason_info}")
        if expired:
            parts.append(
                f"TTL expired ({self.age_days(today)}d > {self.ttl_days}d since {self.last_verified})"
            )
        return "Surface map may be outdated — " + "; ".join(parts)

    def to_markdown(self) -> str:
        return render_surface_markdown(self)

    def to_dict(
        self,
        *,
        today: date | None = None,
        include_markdown: bool = False,
        source: str | None = None,
    ) -> dict[str, Any]:
        expired = self.is_expired(today)
        effective = bool(self.stale or expired)
        out: dict[str, Any] = {
            "schema": self.schema,
            "target": self.target,
            "kind": self.kind,
            "trust": self.trust,
            "preferred_channel": self.preferred_channel(),
            "channel_guarantee": self.access_ladder.guarantee_level(),
            "access_ladder": self.access_ladder.to_dict(),
            "forbidden_zones": list(self.forbidden_zones),
            "last_verified": self.last_verified,
            "ttl_days": int(self.ttl_days),
            "is_expired": expired,
            "stale": effective,
            "stale_flag": bool(self.stale),
            "stale_reason": self.stale_reason or None,
            "stale_views": list(self.stale_views),
            "stale_warning": self.stale_warning(today),
            "views": [v.to_dict() for v in self.views],
        }
        if self.aliases:
            out["aliases"] = list(self.aliases)
        if source is not None:
            out["source"] = source
        if include_markdown:
            md = self.to_markdown()
            out["card_markdown"] = md
            out["line_count"] = len(md.splitlines())
        return out


# ---------------------------------------------------------------------------
# Card Validation
# ---------------------------------------------------------------------------


def _iter_card_text_fields(card: SurfaceMap) -> Iterable[tuple[str, str, bool]]:
    """Yield ``(field_name, value, is_element_or_short_fact)`` for every text field."""
    yield ("target", card.target, True)
    for idx, alias in enumerate(card.aliases):
        yield (f"aliases[{idx}]", alias, True)
    if card.stale_reason:
        yield ("stale_reason", card.stale_reason, True)
    for idx, sv in enumerate(card.stale_views):
        yield (f"stale_views[{idx}]", sv, True)

    cp = card.access_ladder.cowork_protocol
    for idx, tool in enumerate(cp.tools):
        yield (f"access_ladder.cowork_protocol.tools[{idx}]", tool, True)
    for idx, lease in enumerate(cp.surface_leases):
        yield (f"access_ladder.cowork_protocol.surface_leases[{idx}]", lease, False)
    if cp.notes:
        yield ("access_ladder.cowork_protocol.notes", cp.notes, False)

    wm = card.access_ladder.webmcp
    for idx, tool in enumerate(wm.tools):
        yield (f"access_ladder.webmcp.tools[{idx}]", tool, True)
    if wm.notes:
        yield ("access_ladder.webmcp.notes", wm.notes, False)

    ac = card.access_ladder.api_cli
    for idx, sc in enumerate(ac.shortcuts):
        yield (f"access_ladder.api_cli.shortcuts[{idx}]", sc, False)
    if ac.prober_source:
        yield ("access_ladder.api_cli.prober_source", ac.prober_source, True)

    for idx, url in enumerate(card.access_ladder.url_shortcuts):
        yield (f"access_ladder.url_shortcuts[{idx}]", url, False)
    if card.access_ladder.ui_fallback_reason:
        yield ("access_ladder.ui_fallback_reason", card.access_ladder.ui_fallback_reason, False)

    for idx, fz in enumerate(card.forbidden_zones):
        yield (f"forbidden_zones[{idx}]", fz, False)

    for v_idx, view in enumerate(card.views):
        yield (f"views[{v_idx}].name", view.name, True)
        if view.route:
            yield (f"views[{v_idx}].route", view.route, True)
        if view.entry:
            yield (f"views[{v_idx}].entry", view.entry, False)
        if view.precondition:
            yield (f"views[{v_idx}].precondition", view.precondition, False)
        if view.verify:
            yield (f"views[{v_idx}].verify", view.verify, False)
        for e_idx, el in enumerate(view.elements):
            yield (f"views[{v_idx}].elements[{e_idx}].name", el.name, True)
            if el.role:
                yield (f"views[{v_idx}].elements[{e_idx}].role", el.role, True)
            if el.section:
                yield (f"views[{v_idx}].elements[{e_idx}].section", el.section, True)
            if el.notes:
                yield (f"views[{v_idx}].elements[{e_idx}].notes", el.notes, False)


def validate_surface_map(
    card: SurfaceMap,
    *,
    strict_line_limit: bool = False,
) -> dict[str, Any]:
    """Validate *card* against schema, pixel-blocker, secret-leak, and injection rules."""
    if card.schema != SURFACE_MAP_SCHEMA:
        raise SurfaceMapValidationError(
            "invalid_schema",
            f"schema must be {SURFACE_MAP_SCHEMA!r}, got {card.schema!r}",
        )
    normalized = normalize_target(card.target)
    if card.kind not in VALID_KINDS:
        raise SurfaceMapValidationError(
            "invalid_kind", f"kind must be one of {sorted(VALID_KINDS)}, got {card.kind!r}"
        )
    if card.trust not in VALID_TRUST_LEVELS:
        raise SurfaceMapValidationError(
            "invalid_trust",
            f"trust must be one of {sorted(VALID_TRUST_LEVELS)}, got {card.trust!r}",
        )
    _parse_iso_date(card.last_verified)
    if not isinstance(card.ttl_days, int) or isinstance(card.ttl_days, bool) or card.ttl_days < 1:
        raise SurfaceMapValidationError("invalid_ttl", f"ttl_days must be int >= 1, got {card.ttl_days!r}")

    ladder = card.access_ladder
    if ladder.cowork_protocol.status not in VALID_COWORK_STATUSES:
        raise SurfaceMapValidationError(
            "invalid_access_ladder",
            f"cowork_protocol.status must be one of {sorted(VALID_COWORK_STATUSES)}",
        )
    if ladder.webmcp.status not in VALID_WEBMCP_STATUSES:
        raise SurfaceMapValidationError(
            "invalid_access_ladder",
            f"webmcp.status must be one of {sorted(VALID_WEBMCP_STATUSES)}",
        )
    if ladder.api_cli.status not in VALID_API_CLI_STATUSES:
        raise SurfaceMapValidationError(
            "invalid_access_ladder",
            f"api_cli.status must be one of {sorted(VALID_API_CLI_STATUSES)}",
        )
    for tool in (*ladder.cowork_protocol.tools, *ladder.webmcp.tools):
        if not _TOOL_NAME_RE.match(tool):
            raise SurfaceMapSecurityError(
                "invalid_tool_name",
                f"tool identifier {tool!r} failed safe-identifier check",
            )

    if card.trust == "observed" and card.forbidden_zones:
        raise SurfaceMapSecurityError(
            "untrusted_forbidden_zones",
            "only trust='curated' surface maps may define forbidden_zones",
        )

    for v_idx, view in enumerate(card.views):
        if not view.name.strip():
            raise SurfaceMapValidationError("invalid_view", f"views[{v_idx}] must have a non-empty name")
        for e_idx, el in enumerate(view.elements):
            if not el.name.strip():
                raise SurfaceMapValidationError(
                    "invalid_element", f"views[{v_idx}].elements[{e_idx}] must have a non-empty name"
                )

    for field_name, value, is_short in _iter_card_text_fields(card):
        assert_no_pixel_coordinates(value, field_name)
        secret_hits = detect_secrets(value)
        if secret_hits:
            raise SurfaceMapSecurityError(
                "secret_leak_detected",
                f"unredacted secret/PII detected in {field_name}: {', '.join(secret_hits)}",
                field=field_name,
                matches=secret_hits,
            )
        if card.trust == "observed":
            assert_safe_observed_text(
                value,
                field_name,
                max_len=120 if is_short else 180,
                single_clause=is_short,
            )

    rendered = card.to_markdown()
    line_count = len(rendered.splitlines())
    if strict_line_limit and line_count > MAX_SURFACE_MAP_LINES:
        raise SurfaceMapValidationError(
            "line_budget_exceeded",
            f"surface map {normalized!r} has {line_count} lines (limit {MAX_SURFACE_MAP_LINES})",
            line_count=line_count,
            max_lines=MAX_SURFACE_MAP_LINES,
        )

    return {
        "valid": True,
        "target": normalized,
        "trust": card.trust,
        "kind": card.kind,
        "preferred_channel": card.preferred_channel(),
        "line_count": line_count,
        "within_line_budget": line_count <= MAX_SURFACE_MAP_LINES,
    }


# ---------------------------------------------------------------------------
# Zero-dependency YAML-subset frontmatter & Markdown parser / serializer
# ---------------------------------------------------------------------------


def _strip_yaml_comment(line: str) -> str:
    """Strip an unquoted YAML `# comment` while keeping `#` inside strings/URLs."""
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_double:
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if idx == 0 or line[idx - 1].isspace():
                return line[:idx].rstrip()
    return line.rstrip()


def _parse_yaml_scalar(raw: str) -> Any:
    s = raw.strip()
    if s == "" or s in ("null", "~"):
        return ""
    if s == "[]":
        return []
    if s == "{}":
        return {}
    if s == "true":
        return True
    if s == "false":
        return False
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    if s.startswith('"') and s.endswith('"') and len(s) >= 2:
        try:
            return json.loads(s)
        except json.JSONDecodeError:
            return s[1:-1]
    if s.startswith("'") and s.endswith("'") and len(s) >= 2:
        return s[1:-1].replace("''", "'")
    if s.startswith("[") and s.endswith("]"):
        return _parse_inline_list(s[1:-1])
    return s


def _parse_inline_list(inner: str) -> list[Any]:
    items: list[Any] = []
    current: list[str] = []
    in_single = False
    in_double = False
    escaped = False
    for ch in inner:
        if escaped:
            current.append(ch)
            escaped = False
            continue
        if ch == "\\" and in_double:
            current.append(ch)
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            current.append(ch)
        elif ch == '"' and not in_single:
            in_double = not in_double
            current.append(ch)
        elif ch == "," and not in_single and not in_double:
            token = "".join(current).strip()
            if token:
                items.append(_parse_yaml_scalar(token))
            current = []
        else:
            current.append(ch)
    tail = "".join(current).strip()
    if tail:
        items.append(_parse_yaml_scalar(tail))
    return items


def _split_yaml_kv(text: str) -> tuple[str, str | None]:
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(text):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_double:
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == ":" and not in_single and not in_double:
            if idx == len(text) - 1 or text[idx + 1].isspace():
                key = text[:idx].strip()
                rest = text[idx + 1 :].strip()
                return key, (rest if rest else None)
    raise SurfaceMapValidationError("invalid_frontmatter", f"malformed YAML line: {text!r}")


def _parse_yaml_block(lines: list[tuple[int, str]], start: int, base_indent: int) -> tuple[Any, int]:
    if start >= len(lines):
        return {}, start
    indent, content = lines[start]
    if content.startswith("- ") or content == "-":
        out_list: list[Any] = []
        idx = start
        while idx < len(lines):
            cur_indent, cur_text = lines[idx]
            if cur_indent < base_indent:
                break
            if cur_indent > base_indent:
                raise SurfaceMapValidationError(
                    "invalid_frontmatter", f"unexpected indentation at {cur_text!r}"
                )
            if not (cur_text.startswith("- ") or cur_text == "-"):
                break
            item_raw = cur_text[1:].strip()
            if not item_raw:
                child, idx = _parse_yaml_block(lines, idx + 1, cur_indent + 2)
                out_list.append(child)
            else:
                out_list.append(_parse_yaml_scalar(item_raw))
                idx += 1
        return out_list, idx

    out_dict: dict[str, Any] = {}
    idx = start
    while idx < len(lines):
        cur_indent, cur_text = lines[idx]
        if cur_indent < base_indent:
            break
        if cur_indent > base_indent:
            raise SurfaceMapValidationError(
                "invalid_frontmatter", f"unexpected indentation at {cur_text!r}"
            )
        if cur_text.startswith("- "):
            break
        key, val_raw = _split_yaml_kv(cur_text)
        idx += 1
        if val_raw is not None:
            out_dict[key] = _parse_yaml_scalar(val_raw)
        else:
            if idx < len(lines) and lines[idx][0] > cur_indent:
                child_indent = lines[idx][0]
                child, idx = _parse_yaml_block(lines, idx, child_indent)
                out_dict[key] = child
            else:
                out_dict[key] = []
    return out_dict, idx


def _parse_frontmatter(raw_yaml: str) -> dict[str, Any]:
    prepared: list[tuple[int, str]] = []
    for raw_line in raw_yaml.splitlines():
        cleaned = _strip_yaml_comment(raw_line)
        if not cleaned.strip():
            continue
        indent = len(cleaned) - len(cleaned.lstrip(" "))
        prepared.append((indent, cleaned.strip()))
    if not prepared:
        raise SurfaceMapValidationError("invalid_frontmatter", "empty YAML frontmatter")
    parsed, _ = _parse_yaml_block(prepared, 0, prepared[0][0])
    if not isinstance(parsed, dict):
        raise SurfaceMapValidationError("invalid_frontmatter", "frontmatter root must be a mapping")
    return parsed


def _yaml_scalar_str(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    text = str(value)
    if text == "":
        return '""'
    if re.fullmatch(r"[A-Za-z0-9._-]+", text) and text not in ("true", "false", "null"):
        return text
    return json.dumps(text, ensure_ascii=False)


def _format_yaml_list(key: str, items: list[str], indent: int) -> list[str]:
    pad = " " * indent
    if not items:
        return [f"{pad}{key}: []"]
    lines = [f"{pad}{key}:"]
    for item in items:
        lines.append(f"{pad}  - {_yaml_scalar_str(item)}")
    return lines


def _format_inline_tools(key: str, items: list[str], indent: int) -> str:
    pad = " " * indent
    if not items:
        return f"{pad}{key}: []"
    joined = ", ".join(_yaml_scalar_str(x) for x in items)
    return f"{pad}{key}: [{joined}]"


def _parse_element_line(raw: str) -> SurfaceElement:
    s = raw.strip()
    if s.startswith("- "):
        s = s[2:].strip()
    # Canonical format: `Name` (`role`, section `Section`): notes
    m = re.match(
        r"^`([^`]+)`\s*(?:\(([^)]*)\))?\s*(?::\s*(.*))?$",
        s,
    )
    if m:
        name = m.group(1).strip()
        meta = (m.group(2) or "").strip()
        notes = (m.group(3) or "").strip()
        role = ""
        section = ""
        if meta:
            sec_m = re.search(r"section\s+`([^`]+)`", meta, re.IGNORECASE)
            if sec_m:
                section = sec_m.group(1).strip()
                meta = (meta[: sec_m.start()] + meta[sec_m.end() :]).strip(" ,")
            role_m = re.search(r"`([^`]+)`", meta)
            role = role_m.group(1).strip() if role_m else meta.strip(" ,`")
        return SurfaceElement(name=name, role=role, section=section, notes=notes)

    # Role `Name`: notes  OR  role: name
    m2 = re.match(r"^([A-Za-z0-9_-]+)\s+`([^`]+)`(?:\s*:\s*(.*))?$", s)
    if m2:
        return SurfaceElement(
            name=m2.group(2).strip(),
            role=m2.group(1).strip(),
            notes=(m2.group(3) or "").strip(),
        )
    if ":" in s:
        left, right = s.split(":", 1)
        if len(left.strip()) <= 32 and " " not in left.strip():
            return SurfaceElement(name=right.strip(), role=left.strip())
    return SurfaceElement(name=s)


def _format_element_line(el: SurfaceElement) -> str:
    meta_parts: list[str] = []
    if el.role:
        meta_parts.append(f"`{el.role}`")
    if el.section:
        meta_parts.append(f"section `{el.section}`")
    meta = f" ({', '.join(meta_parts)})" if meta_parts else ""
    notes = f": {el.notes}" if el.notes else ""
    return f"  - `{el.name}`{meta}{notes}"


def _parse_view_heading(line: str) -> tuple[str, str]:
    body = re.sub(r"^##\s+(?:View|Ansicht)\s*:\s*", "", line.strip(), flags=re.IGNORECASE)
    m_bt = re.match(r"^(.+?)\s*\(`([^`]+)`\)\s*$", body)
    if m_bt:
        return m_bt.group(1).strip(), m_bt.group(2).strip()
    m_rt = re.match(r"^(.+?)\s*\((/[^)]+|https?://[^)]+|#[^)]+|window:[^)]+)\)\s*$", body)
    if m_rt:
        return m_rt.group(1).strip(), m_rt.group(2).strip()
    return body.strip(), ""


def _parse_views_markdown(body: str) -> list[SurfaceView]:
    views: list[SurfaceView] = []
    current: SurfaceView | None = None
    in_elements = False

    for raw_line in body.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        if re.match(r"^##\s+(?:View|Ansicht)\s*:", stripped, re.IGNORECASE):
            if current is not None:
                views.append(current)
            vname, vroute = _parse_view_heading(stripped)
            current = SurfaceView(name=vname, route=vroute)
            in_elements = False
            continue
        if current is None:
            continue

        # Top-level view properties
        prop_m = re.match(r"^-\s*\*\*([^*:]+?):\*\*\s*(.*)$", stripped)
        if not prop_m:
            prop_m = re.match(r"^-\s*\*\*([^*]+?)\*\*\s*:\s*(.*)$", stripped)
        if prop_m and not raw_line.startswith("  "):
            label = prop_m.group(1).strip().casefold()
            val = prop_m.group(2).strip()
            in_elements = False
            if label in ("entry", "einstieg"):
                current.entry = val
            elif label in ("precondition", "vorbedingung"):
                current.precondition = val
            elif label in ("elements", "elemente", "wartepunkt / elemente"):
                in_elements = True
                if val:
                    current.elements.append(_parse_element_line(val))
            elif label.startswith("verify") or label.startswith("kausalität"):
                current.verify = val
            continue

        if in_elements and (raw_line.startswith("  ") or stripped.startswith("- ")):
            current.elements.append(_parse_element_line(stripped))

    if current is not None:
        views.append(current)
    return views


def render_surface_markdown(card: SurfaceMap) -> str:
    """Serialize *card* into compact YAML-frontmatter + Markdown format."""
    ladder = card.access_ladder
    lines: list[str] = [
        "---",
        f"schema: {_yaml_scalar_str(card.schema)}",
        f"target: {_yaml_scalar_str(card.target)}",
        f"kind: {_yaml_scalar_str(card.kind)}",
        f"trust: {_yaml_scalar_str(card.trust)}",
        f"last_verified: {_yaml_scalar_str(card.last_verified)}",
        f"ttl_days: {int(card.ttl_days)}",
        f"stale: {'true' if card.stale else 'false'}",
    ]
    if card.stale_reason:
        lines.append(f"stale_reason: {_yaml_scalar_str(card.stale_reason)}")
    if card.stale_views:
        lines.extend(_format_yaml_list("stale_views", card.stale_views, 0))
    if card.aliases:
        lines.extend(_format_yaml_list("aliases", card.aliases, 0))

    lines.append("access_ladder:")
    lines.append("  cowork_protocol:")
    lines.append(f"    status: {_yaml_scalar_str(ladder.cowork_protocol.status)}")
    lines.append(_format_inline_tools("tools", ladder.cowork_protocol.tools, 4))
    if ladder.cowork_protocol.surface_leases:
        lines.extend(_format_yaml_list("surface_leases", ladder.cowork_protocol.surface_leases, 4))
    if ladder.cowork_protocol.notes:
        lines.append(f"    notes: {_yaml_scalar_str(ladder.cowork_protocol.notes)}")

    lines.append("  webmcp:")
    lines.append(f"    status: {_yaml_scalar_str(ladder.webmcp.status)}")
    lines.append(_format_inline_tools("tools", ladder.webmcp.tools, 4))
    if ladder.webmcp.notes:
        lines.append(f"    notes: {_yaml_scalar_str(ladder.webmcp.notes)}")

    lines.append("  api_cli:")
    lines.append(f"    status: {_yaml_scalar_str(ladder.api_cli.status)}")
    lines.extend(_format_yaml_list("shortcuts", ladder.api_cli.shortcuts, 4))
    if ladder.api_cli.prober_source:
        lines.append(f"    prober_source: {_yaml_scalar_str(ladder.api_cli.prober_source)}")

    lines.extend(_format_yaml_list("url_shortcuts", ladder.url_shortcuts, 2))
    lines.append(f"  ui_fallback_reason: {_yaml_scalar_str(ladder.ui_fallback_reason)}")
    lines.extend(_format_yaml_list("forbidden_zones", card.forbidden_zones, 0))
    lines.append("---")

    for view in card.views:
        lines.append("")
        route_part = f" (`{view.route}`)" if view.route else ""
        lines.append(f"## View: {view.name}{route_part}")
        if view.entry:
            lines.append(f"- **Entry:** {view.entry}")
        if view.precondition:
            lines.append(f"- **Precondition:** {view.precondition}")
        if view.elements:
            lines.append("- **Elements:**")
            for el in view.elements:
                lines.append(_format_element_line(el))
        if view.verify:
            lines.append(f"- **Verify:** {view.verify}")

    return "\n".join(lines).rstrip() + "\n"


def parse_surface_markdown(text: str) -> SurfaceMap:
    """Parse a ``.surface.md`` file into a :class:`SurfaceMap`."""
    if not isinstance(text, str):
        raise SurfaceMapValidationError("invalid_document", "surface map content must be text")
    m = re.match(r"^\s*---\r?\n(.*?)\r?\n---\r?\n?(.*)$", text, re.DOTALL)
    if not m:
        raise SurfaceMapValidationError(
            "invalid_frontmatter", "surface map must start with YAML frontmatter (--- ... ---)"
        )
    meta = _parse_frontmatter(m.group(1))
    body = m.group(2)

    missing = [
        k
        for k in ("schema", "target", "kind", "trust", "last_verified", "ttl_days")
        if k not in meta
    ]
    if missing:
        raise SurfaceMapValidationError(
            "missing_metadata", f"missing required frontmatter fields: {', '.join(missing)}"
        )

    ladder_raw = meta.get("access_ladder")
    if not isinstance(ladder_raw, Mapping):
        # Backwards-tolerant check if legacy api_shortcuts was used without access_ladder
        if "api_shortcuts" in meta:
            ladder_raw = {
                "api_cli": meta.get("api_shortcuts"),
                "url_shortcuts": meta.get("url_shortcuts", []),
                "ui_fallback_reason": meta.get("ui_fallback_reason", ""),
            }
        else:
            raise SurfaceMapValidationError(
                "missing_access_ladder", "mandatory access_ladder block is missing"
            )

    ttl_raw = meta.get("ttl_days", DEFAULT_TTL_DAYS)
    if not isinstance(ttl_raw, int) or isinstance(ttl_raw, bool):
        raise SurfaceMapValidationError("invalid_ttl", f"ttl_days must be an integer, got {ttl_raw!r}")

    stale_raw = meta.get("stale", False)
    if not isinstance(stale_raw, bool):
        raise SurfaceMapValidationError("invalid_stale", f"stale must be a boolean, got {stale_raw!r}")

    return SurfaceMap(
        schema=str(meta.get("schema", "")).strip(),
        target=str(meta.get("target", "")).strip(),
        kind=str(meta.get("kind", "")).strip().lower(),
        trust=str(meta.get("trust", "")).strip().lower(),
        last_verified=str(meta.get("last_verified", "")).strip(),
        ttl_days=ttl_raw,
        stale=stale_raw,
        stale_reason=str(meta.get("stale_reason", "")).strip(),
        stale_views=[str(x).strip() for x in (meta.get("stale_views") or []) if str(x).strip()],
        aliases=[str(x).strip() for x in (meta.get("aliases") or []) if str(x).strip()],
        access_ladder=AccessLadder.from_dict(ladder_raw),
        forbidden_zones=[
            str(x).strip() for x in (meta.get("forbidden_zones") or []) if str(x).strip()
        ],
        views=_parse_views_markdown(body),
    )


# ---------------------------------------------------------------------------
# Sanitization helper for observed records
# ---------------------------------------------------------------------------


def _sanitize_observed_str(value: Any, field_name: str, *, max_len: int, single_clause: bool) -> tuple[str, int]:
    if not isinstance(value, str):
        raise SurfaceMapValidationError("invalid_field_type", f"{field_name} must be a string")
    raw = value.strip()
    assert_no_pixel_coordinates(raw, field_name)
    redacted, n_redacted = redact_secrets(raw)
    assert_safe_observed_text(redacted, field_name, max_len=max_len, single_clause=single_clause)
    return redacted, n_redacted


# ---------------------------------------------------------------------------
# SurfaceMapStore
# ---------------------------------------------------------------------------


class SurfaceMapStore:
    """Manages local ``_state/surface_maps/`` cards and bundled curated cards."""

    def __init__(
        self,
        state_dir: str | pathlib.Path | None = None,
        builtin_dir: str | pathlib.Path | None = None,
    ) -> None:
        self._state_dir = pathlib.Path(state_dir) if state_dir is not None else _state_dir()
        self._maps_dir = self._state_dir / "surface_maps"
        self._builtin_dir = (
            pathlib.Path(builtin_dir) if builtin_dir is not None else _builtin_dir()
        )

    @property
    def maps_dir(self) -> pathlib.Path:
        return self._maps_dir

    @property
    def builtin_dir(self) -> pathlib.Path:
        return self._builtin_dir

    def _safe_local_path(self, norm_target: str, suffix: str = ".surface.md") -> pathlib.Path:
        self._maps_dir.mkdir(parents=True, exist_ok=True)
        candidate = (self._maps_dir / f"{norm_target}{suffix}").resolve()
        if candidate.parent != self._maps_dir.resolve():
            raise SurfaceMapSecurityError("path_traversal", "resolved path escaped maps_dir")
        return candidate

    def _builtin_path(self, norm_target: str) -> pathlib.Path | None:
        if not self._builtin_dir.is_dir():
            return None
        candidate = (self._builtin_dir / f"{norm_target}.surface.md").resolve()
        if candidate.parent != self._builtin_dir.resolve():
            return None
        return candidate if candidate.is_file() else None

    def _stale_overlay_path(self, norm_target: str) -> pathlib.Path:
        return self._safe_local_path(norm_target, suffix=".stale.json")

    def _read_stale_overlay(self, norm_target: str) -> dict[str, Any] | None:
        overlay = self._maps_dir / f"{norm_target}.stale.json"
        if not overlay.is_file():
            return None
        try:
            data = json.loads(overlay.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def _apply_stale_overlay(self, card: SurfaceMap, norm_target: str) -> SurfaceMap:
        overlay = self._read_stale_overlay(norm_target)
        if not overlay:
            return card
        if overlay.get("stale"):
            card.stale = True
        if overlay.get("stale_reason"):
            card.stale_reason = str(overlay["stale_reason"])
        views = overlay.get("stale_views") or []
        for v in views:
            sv = str(v).strip()
            if sv and sv not in card.stale_views:
                card.stale_views.append(sv)
        return card

    def _resolve_target_from_aliases(self, norm_target: str) -> str:
        """If no direct file exists for *norm_target*, match against card aliases."""
        for directory in (self._maps_dir, self._builtin_dir):
            if not directory.is_dir():
                continue
            for path in sorted(directory.glob("*.surface.md")):
                try:
                    card = parse_surface_markdown(path.read_text(encoding="utf-8"))
                except Exception:
                    continue
                aliases = {normalize_target(a) for a in card.aliases if a.strip()}
                if norm_target in aliases:
                    return normalize_target(card.target)
        return norm_target

    def _load_authoritative(
        self, norm_target: str
    ) -> tuple[SurfaceMap | None, str | None, pathlib.Path | None]:
        """Load the authoritative card for *norm_target*.

        Curated protection: a bundled ``curated`` card cannot be shadowed by a
        local ``observed`` file.
        """
        local_candidate = self._maps_dir / f"{norm_target}.surface.md"
        builtin_candidate = self._builtin_path(norm_target)

        local_card: SurfaceMap | None = None
        if local_candidate.is_file():
            local_card = parse_surface_markdown(local_candidate.read_text(encoding="utf-8"))

        builtin_card: SurfaceMap | None = None
        if builtin_candidate is not None and builtin_candidate.is_file():
            builtin_card = parse_surface_markdown(builtin_candidate.read_text(encoding="utf-8"))

        if builtin_card is not None and builtin_card.trust == "curated":
            if local_card is not None and local_card.trust == "curated":
                return self._apply_stale_overlay(local_card, norm_target), "local", local_candidate
            return self._apply_stale_overlay(builtin_card, norm_target), "builtin", builtin_candidate

        if local_card is not None:
            return self._apply_stale_overlay(local_card, norm_target), "local", local_candidate

        if builtin_card is not None:
            return self._apply_stale_overlay(builtin_card, norm_target), "builtin", builtin_candidate

        return None, None, None

    def get(
        self,
        target: str,
        *,
        today: date | None = None,
        include_markdown: bool = True,
    ) -> dict[str, Any]:
        """Read-only Feed #0 warmstart lookup for *target*."""
        norm = normalize_target(target)
        local_direct = (self._maps_dir / f"{norm}.surface.md").is_file()
        builtin_direct = self._builtin_path(norm) is not None
        if not local_direct and not builtin_direct:
            norm = self._resolve_target_from_aliases(norm)

        try:
            card, source, _path = self._load_authoritative(norm)
        except SurfaceMapError as exc:
            return {"found": True, "valid": False, **exc.to_result(), "target": norm}

        if card is None:
            return {
                "found": False,
                "target": norm,
                "preferred_channel": "ui_surface",
                "message": f"No surface map found for {norm!r}; start with perception/UI or record observed facts.",
            }

        try:
            validate_surface_map(card)
        except SurfaceMapError as exc:
            return {"found": True, "valid": False, **exc.to_result(), "target": norm}

        result = card.to_dict(today=today, include_markdown=include_markdown, source=source)
        result["found"] = True
        result["valid"] = True
        return result

    def list_maps(self, *, today: date | None = None) -> list[dict[str, Any]]:
        """List all known surface maps (local + bundled curated)."""
        targets: set[str] = set()
        for directory in (self._builtin_dir, self._maps_dir):
            if not directory.is_dir():
                continue
            for path in directory.glob("*.surface.md"):
                stem = path.name[: -len(".surface.md")]
                if stem:
                    targets.add(stem)

        entries: list[dict[str, Any]] = []
        for norm in sorted(targets):
            try:
                card, source, _ = self._load_authoritative(norm)
                if card is None:
                    continue
                validate_surface_map(card)
                entries.append(
                    {
                        "target": card.target,
                        "kind": card.kind,
                        "trust": card.trust,
                        "source": source,
                        "preferred_channel": card.preferred_channel(),
                        "stale": card.effective_stale(today),
                        "is_expired": card.is_expired(today),
                        "last_verified": card.last_verified,
                        "ttl_days": card.ttl_days,
                        "valid": True,
                    }
                )
            except SurfaceMapError as exc:
                entries.append(
                    {
                        "target": norm,
                        "valid": False,
                        "code": exc.code,
                        "reason": exc.reason,
                    }
                )
        return entries

    def save_curated(self, card: SurfaceMap, *, strict_line_limit: bool = True) -> pathlib.Path:
        """Operator-only save path for ``curated`` cards (writes locally to state_dir)."""
        norm = normalize_target(card.target)
        card.target = norm
        card.trust = "curated"
        validate_surface_map(card, strict_line_limit=strict_line_limit)
        path = self._safe_local_path(norm)
        _write_text_atomic(path, card.to_markdown())
        return path

    def record_observed(
        self,
        target: str,
        *,
        kind: str = "web",
        view: str | None = None,
        route: str = "",
        entry: str = "",
        precondition: str = "",
        elements: list[dict[str, Any] | str] | None = None,
        verify: str = "",
        cowork_protocol: Mapping[str, Any] | None = None,
        webmcp: Mapping[str, Any] | None = None,
        api_cli: Mapping[str, Any] | list[str] | None = None,
        url_shortcuts: list[str] | None = None,
        ui_fallback_reason: str = "",
        verified: bool = True,
        trust: str = "observed",
        forbidden_zones: list[str] | None = None,
        today: date | None = None,
    ) -> dict[str, Any]:
        """Record sanitized ``observed`` facts for *target* without ever touching curated cards."""
        if str(trust).strip().lower() != "observed":
            raise SurfaceMapSecurityError(
                "curated_protected",
                "surface_map_record can only write trust='observed'; curated cards require operator review",
            )
        if forbidden_zones:
            raise SurfaceMapSecurityError(
                "untrusted_forbidden_zones",
                "surface_map_record cannot create or modify forbidden_zones",
            )

        norm = normalize_target(target)
        if kind not in VALID_KINDS:
            raise SurfaceMapValidationError(
                "invalid_kind", f"kind must be one of {sorted(VALID_KINDS)}, got {kind!r}"
            )

        existing, existing_source, _ = self._load_authoritative(norm)
        if existing is not None and existing.trust == "curated":
            raise SurfaceMapSecurityError(
                "curated_protected",
                f"surface map for {norm!r} is curated ({existing_source}) and cannot be overwritten by observed facts",
                target=norm,
                trust="curated",
                source=existing_source,
            )

        redactions = 0
        card = existing if existing is not None else SurfaceMap(
            target=norm,
            kind=kind,
            trust="observed",
            last_verified=_today_iso(today),
            ttl_days=DEFAULT_TTL_DAYS,
            stale=False,
        )
        card.target = norm
        card.kind = kind
        card.trust = "observed"

        if cowork_protocol is not None:
            cp = CoworkProtocolRung.from_dict(cowork_protocol)
            if cp.status not in VALID_COWORK_STATUSES:
                raise SurfaceMapValidationError(
                    "invalid_access_ladder",
                    f"cowork_protocol.status must be one of {sorted(VALID_COWORK_STATUSES)}",
                )
            for idx, t in enumerate(cp.tools):
                if not _TOOL_NAME_RE.match(t):
                    raise SurfaceMapSecurityError(
                        "invalid_tool_name",
                        f"invalid Cowork tool name at index {idx}: {t!r}",
                    )
            clean_leases: list[str] = []
            for idx, lease in enumerate(cp.surface_leases):
                val, n = _sanitize_observed_str(
                    lease, f"cowork_protocol.surface_leases[{idx}]", max_len=140, single_clause=True
                )
                redactions += n
                clean_leases.append(val)
            cp.surface_leases = clean_leases
            if cp.notes:
                cp.notes, n = _sanitize_observed_str(
                    cp.notes, "cowork_protocol.notes", max_len=180, single_clause=True
                )
                redactions += n
            card.access_ladder.cowork_protocol = cp

        if webmcp is not None:
            wm = WebMcpRung.from_dict(webmcp)
            if wm.status not in VALID_WEBMCP_STATUSES:
                raise SurfaceMapValidationError(
                    "invalid_access_ladder",
                    f"webmcp.status must be one of {sorted(VALID_WEBMCP_STATUSES)}",
                )
            for idx, t in enumerate(wm.tools):
                if not _TOOL_NAME_RE.match(t):
                    raise SurfaceMapSecurityError(
                        "invalid_tool_name",
                        f"invalid WebMCP tool name at index {idx}: {t!r}",
                    )
            if wm.notes:
                wm.notes, n = _sanitize_observed_str(
                    wm.notes, "webmcp.notes", max_len=180, single_clause=True
                )
                redactions += n
            card.access_ladder.webmcp = wm

        if api_cli is not None:
            ac = ApiCliRung.from_dict(api_cli)
            if ac.status not in VALID_API_CLI_STATUSES:
                raise SurfaceMapValidationError(
                    "invalid_access_ladder",
                    f"api_cli.status must be one of {sorted(VALID_API_CLI_STATUSES)}",
                )
            clean_shortcuts: list[str] = []
            for idx, sc in enumerate(ac.shortcuts):
                val, n = _sanitize_observed_str(
                    sc, f"api_cli.shortcuts[{idx}]", max_len=180, single_clause=True
                )
                redactions += n
                clean_shortcuts.append(val)
            ac.shortcuts = clean_shortcuts
            if ac.prober_source:
                ac.prober_source, n = _sanitize_observed_str(
                    ac.prober_source, "api_cli.prober_source", max_len=120, single_clause=True
                )
                redactions += n
            card.access_ladder.api_cli = ac

        if url_shortcuts is not None:
            clean_urls: list[str] = []
            for idx, u in enumerate(url_shortcuts):
                val, n = _sanitize_observed_str(
                    u, f"url_shortcuts[{idx}]", max_len=180, single_clause=True
                )
                redactions += n
                clean_urls.append(val)
            card.access_ladder.url_shortcuts = clean_urls

        if ui_fallback_reason:
            val, n = _sanitize_observed_str(
                ui_fallback_reason, "ui_fallback_reason", max_len=180, single_clause=True
            )
            redactions += n
            card.access_ladder.ui_fallback_reason = val

        if view is not None:
            clean_view_name, n = _sanitize_observed_str(
                view, "view", max_len=100, single_clause=True
            )
            redactions += n
            if not clean_view_name:
                raise SurfaceMapValidationError("invalid_view", "view name must not be empty")
            clean_route = ""
            if route:
                clean_route, n = _sanitize_observed_str(
                    route, "route", max_len=120, single_clause=True
                )
                redactions += n
            clean_entry = ""
            if entry:
                clean_entry, n = _sanitize_observed_str(
                    entry, "entry", max_len=180, single_clause=True
                )
                redactions += n
            clean_pre = ""
            if precondition:
                clean_pre, n = _sanitize_observed_str(
                    precondition, "precondition", max_len=180, single_clause=True
                )
                redactions += n
            clean_verify = ""
            if verify:
                clean_verify, n = _sanitize_observed_str(
                    verify, "verify", max_len=180, single_clause=True
                )
                redactions += n

            clean_elements: list[SurfaceElement] = []
            for idx, raw_el in enumerate(elements or []):
                parsed_el = SurfaceElement.from_any(raw_el)
                el_name, n1 = _sanitize_observed_str(
                    parsed_el.name, f"elements[{idx}].name", max_len=120, single_clause=True
                )
                if not el_name:
                    raise SurfaceMapValidationError(
                        "invalid_element", f"elements[{idx}].name must not be empty"
                    )
                el_role = ""
                n2 = 0
                if parsed_el.role:
                    el_role, n2 = _sanitize_observed_str(
                        parsed_el.role, f"elements[{idx}].role", max_len=40, single_clause=True
                    )
                el_section = ""
                n3 = 0
                if parsed_el.section:
                    el_section, n3 = _sanitize_observed_str(
                        parsed_el.section, f"elements[{idx}].section", max_len=100, single_clause=True
                    )
                el_notes = ""
                n4 = 0
                if parsed_el.notes:
                    el_notes, n4 = _sanitize_observed_str(
                        parsed_el.notes, f"elements[{idx}].notes", max_len=160, single_clause=True
                    )
                redactions += n1 + n2 + n3 + n4
                clean_elements.append(
                    SurfaceElement(name=el_name, role=el_role, section=el_section, notes=el_notes)
                )

            new_view = SurfaceView(
                name=clean_view_name,
                route=clean_route,
                entry=clean_entry,
                precondition=clean_pre,
                elements=clean_elements,
                verify=clean_verify,
            )
            replaced = False
            for i, existing_view in enumerate(card.views):
                if existing_view.name.casefold() == clean_view_name.casefold():
                    card.views[i] = new_view
                    replaced = True
                    break
            if not replaced:
                card.views.append(new_view)

        if verified:
            card.last_verified = _today_iso(today)
            if view is None:
                card.stale = False
                card.stale_reason = ""
                card.stale_views = []
            else:
                card.stale_views = [
                    sv for sv in card.stale_views if sv.casefold() != view.strip().casefold()
                ]
                if not card.stale_views:
                    card.stale = False
                    card.stale_reason = ""

        validate_surface_map(card)
        path = self._safe_local_path(norm)
        _write_text_atomic(path, card.to_markdown())
        overlay = self._maps_dir / f"{norm}.stale.json"
        if overlay.is_file() and not card.stale:
            try:
                overlay.unlink()
            except OSError:
                pass

        return {
            "result": "recorded",
            "target": card.target,
            "trust": card.trust,
            "preferred_channel": card.preferred_channel(),
            "last_verified": card.last_verified,
            "stale": card.effective_stale(today),
            "redactions_applied": redactions,
            "path": str(path),
        }

    def mark_stale(
        self,
        target: str,
        view: str | None = None,
        reason: str = "",
        *,
        today: date | None = None,
    ) -> dict[str, Any]:
        """Mark *target* (or a specific *view* within it) as stale."""
        norm = normalize_target(target)
        local_direct = (self._maps_dir / f"{norm}.surface.md").is_file()
        builtin_direct = self._builtin_path(norm) is not None
        if not local_direct and not builtin_direct:
            norm = self._resolve_target_from_aliases(norm)

        card, source, local_or_builtin = self._load_authoritative(norm)
        if card is None:
            raise SurfaceMapError(
                "target_not_found",
                f"no surface map exists for target {norm!r}",
                target=norm,
            )

        clean_reason = reason.strip()
        if clean_reason:
            assert_no_pixel_coordinates(clean_reason, "stale_reason")
            clean_reason, _ = redact_secrets(clean_reason)
            clean_reason = assert_safe_observed_text(
                clean_reason, "stale_reason", max_len=180, single_clause=True
            )

        clean_view = ""
        if view and view.strip():
            clean_view = assert_safe_observed_text(
                view.strip(), "stale_view", max_len=100, single_clause=True
            )

        card.stale = True
        if clean_reason:
            card.stale_reason = clean_reason
        if clean_view and clean_view not in card.stale_views:
            card.stale_views.append(clean_view)

        if source == "local" and local_or_builtin is not None:
            # Preserves trust and forbidden_zones while updating stale flags atomically.
            validate_surface_map(card)
            _write_text_atomic(local_or_builtin, card.to_markdown())
        else:
            # Never mutate bundled package files; persist runtime staleness in state_dir.
            overlay_payload = {
                "target": norm,
                "stale": True,
                "stale_reason": card.stale_reason,
                "stale_views": list(card.stale_views),
                "marked_at": _today_iso(today),
            }
            _write_text_atomic(
                self._stale_overlay_path(norm),
                json.dumps(overlay_payload, ensure_ascii=False, indent=2),
            )

        return {
            "result": "marked_stale",
            "target": card.target,
            "source": source,
            "stale": True,
            "stale_reason": card.stale_reason or None,
            "stale_views": list(card.stale_views),
        }

    def validate_all(self, *, strict_line_limit: bool = True) -> list[dict[str, Any]]:
        """Validate every local and bundled surface map."""
        reports: list[dict[str, Any]] = []
        seen_paths: set[pathlib.Path] = set()
        for label, directory in (("builtin", self._builtin_dir), ("local", self._maps_dir)):
            if not directory.is_dir():
                continue
            for path in sorted(directory.glob("*.surface.md")):
                resolved = path.resolve()
                if resolved in seen_paths:
                    continue
                seen_paths.add(resolved)
                try:
                    card = parse_surface_markdown(path.read_text(encoding="utf-8"))
                    info = validate_surface_map(card, strict_line_limit=strict_line_limit)
                    reports.append({"path": str(path), "source": label, **info})
                except SurfaceMapError as exc:
                    reports.append(
                        {
                            "path": str(path),
                            "source": label,
                            "valid": False,
                            "code": exc.code,
                            "reason": exc.reason,
                        }
                    )
        return reports

    def find_matching_cards(
        self, window_title: str, query: str
    ) -> list[tuple[SurfaceMap, str]]:
        """Find existing cards whose target matches *window_title* and *query* is a mapped element."""
        title_norm = re.sub(r"\s+", " ", window_title or "").strip().casefold()
        query_name = query.partition(":")[0].strip().casefold()
        if not title_norm or not query_name:
            return []

        matches: list[tuple[SurfaceMap, str]] = []
        seen_targets: set[str] = set()
        for directory in (self._maps_dir, self._builtin_dir):
            if not directory.is_dir():
                continue
            for path in sorted(directory.glob("*.surface.md")):
                stem = path.name[: -len(".surface.md")]
                if stem in seen_targets:
                    continue
                try:
                    card, _, _ = self._load_authoritative(stem)
                except SurfaceMapError:
                    continue
                if card is None:
                    continue
                seen_targets.add(stem)

                tokens = [card.target, *card.aliases]
                if card.target.count(".") == 1:
                    tokens.append(card.target.split(".", 1)[0])
                title_hit = any(
                    len(tok.strip()) >= 3
                    and re.search(rf"(?<![a-z0-9]){re.escape(tok.strip().casefold())}(?![a-z0-9])", title_norm)
                    for tok in tokens
                )
                if not title_hit:
                    continue

                for view in card.views:
                    if any(el.name.strip().casefold() == query_name for el in view.elements):
                        matches.append((card, view.name))
                        break
        return matches


def notify_semantic_failure(
    window_title: str,
    query: str,
    reason_code: str,
    *,
    state_dir: str | pathlib.Path | None = None,
    builtin_dir: str | pathlib.Path | None = None,
) -> dict[str, Any] | None:
    """Stage-2 Auto-Stale Hook: mark matching surface-map view stale on semantic failure.

    Best-effort and fail-safe: returns metadata for the first marked card, or
    ``None`` when no existing card maps both *window_title* and *query*.
    """
    try:
        store = SurfaceMapStore(state_dir=state_dir, builtin_dir=builtin_dir)
        matched = store.find_matching_cards(window_title, query)
        if not matched:
            return None
        card, view_name = matched[0]
        res = store.mark_stale(
            card.target,
            view=view_name,
            reason=f"auto-stale: {reason_code} for element {query!r}",
        )
        return {
            "target": res["target"],
            "view": view_name,
            "stale": True,
            "reason": res["stale_reason"],
        }
    except Exception:  # noqa: BLE001 - auto-stale must never break click_name/invoke
        return None
