"""Security, containment, secret scrubbing, and digest-bound ActionIntent policy."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

SAFE_ENV_KEYS = (
    "PATH",
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "PATHEXT",
    "TEMP",
    "TMP",
    "LANG",
    "LC_ALL",
    "PYTHONIOENCODING",
    "PYTHONDONTWRITEBYTECODE",
)

SECRET_KEY_MARKERS = (
    "KEY",
    "TOKEN",
    "SECRET",
    "PASSWORD",
    "PASS",
    "AUTH",
    "CREDENTIAL",
    "COOKIE",
    "SESSION",
    "PRIVATE",
    "DSN",
    "CONN",
)


class PolicyViolation(PermissionError):
    """Raised when an operation violates sandbox containment or write gating."""


@dataclass(frozen=True)
class ActionIntent:
    """Digest-bound authorization intent for state-changing twin or rollout actions."""

    action: str
    target_id: str
    params_digest: str
    issued_at: float
    expires_at: float
    nonce: str
    intent_digest: str
    dry_run: bool = False
    approved_by: str = "policy-gate"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def is_expired(self, now: float | None = None) -> bool:
        current = time.time() if now is None else now
        return current > self.expires_at


def canonical_json(data: Any) -> str:
    """Serialize data deterministically for hashing and JSON-LD export."""
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def compute_params_digest(params: dict[str, Any]) -> str:
    """Compute SHA-256 hex digest of canonicalized action parameters."""
    return hashlib.sha256(canonical_json(params).encode("utf-8")).hexdigest()


def issue_action_intent(
    action: str,
    target_id: str,
    params: dict[str, Any],
    *,
    ttl_seconds: float = 900.0,
    dry_run: bool = False,
    approved_by: str = "operator",
    signing_key: str = "parallel-universe-local-gate",
) -> ActionIntent:
    """Create a digest-bound ActionIntent for a gated operation."""
    issued_at = round(time.time(), 3)
    expires_at = round(issued_at + ttl_seconds, 3)
    nonce = secrets.token_hex(8)
    params_digest = compute_params_digest(params)
    payload = {
        "action": action,
        "target_id": target_id,
        "params_digest": params_digest,
        "issued_at": issued_at,
        "expires_at": expires_at,
        "nonce": nonce,
        "dry_run": dry_run,
        "approved_by": approved_by,
    }
    intent_digest = hmac.new(
        signing_key.encode("utf-8"),
        canonical_json(payload).encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return ActionIntent(
        action=action,
        target_id=target_id,
        params_digest=params_digest,
        issued_at=issued_at,
        expires_at=expires_at,
        nonce=nonce,
        intent_digest=intent_digest,
        dry_run=dry_run,
        approved_by=approved_by,
    )


def verify_action_intent(
    intent: ActionIntent,
    expected_action: str,
    expected_target_id: str,
    expected_params: dict[str, Any],
    *,
    signing_key: str = "parallel-universe-local-gate",
    now: float | None = None,
) -> bool:
    """Verify digest binding, action/target match, and expiration."""
    if intent.action != expected_action or intent.target_id != expected_target_id:
        return False
    if intent.is_expired(now=now):
        return False
    expected_params_digest = compute_params_digest(expected_params)
    if not hmac.compare_digest(intent.params_digest, expected_params_digest):
        return False
    payload = {
        "action": intent.action,
        "target_id": intent.target_id,
        "params_digest": intent.params_digest,
        "issued_at": intent.issued_at,
        "expires_at": intent.expires_at,
        "nonce": intent.nonce,
        "dry_run": intent.dry_run,
        "approved_by": intent.approved_by,
    }
    expected_sig = hmac.new(
        signing_key.encode("utf-8"),
        canonical_json(payload).encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(intent.intent_digest, expected_sig)


def resolve_contained_path(root: Path, relative_or_child: str | Path) -> Path:
    """Resolve a path and enforce strict containment inside root."""
    root_resolved = root.resolve()
    candidate = Path(relative_or_child)
    if candidate.is_absolute():
        resolved = candidate.resolve()
    else:
        resolved = (root_resolved / candidate).resolve()
    try:
        resolved.relative_to(root_resolved)
    except ValueError as exc:
        raise PolicyViolation(
            f"Path escapes sandbox root '{root_resolved}': {relative_or_child}"
        ) from exc
    return resolved


def scrub_env(extra_env: dict[str, str] | None = None) -> tuple[dict[str, str], list[str]]:
    """Return an isolated subprocess environment with zero inherited secrets."""
    clean: dict[str, str] = {}
    dropped_keys: list[str] = []

    for key, val in os.environ.items():
        upper = key.upper()
        if any(marker in upper for marker in SECRET_KEY_MARKERS):
            dropped_keys.append(key)
            continue
        if upper in SAFE_ENV_KEYS:
            clean[key] = val

    clean["PYTHONUNBUFFERED"] = "1"
    clean["PARALLEL_UNIVERSE_SANDBOX"] = "1"

    if extra_env:
        for key, val in extra_env.items():
            upper = key.upper()
            if any(marker in upper for marker in SECRET_KEY_MARKERS):
                raise PolicyViolation(
                    f"Refused to inject secret-like variable '{key}' into twin environment."
                )
            clean[key] = str(val)

    return clean, sorted(dropped_keys)


@dataclass
class SandboxPolicy:
    """Execution and containment policy for Parallel Universe operations."""

    read_only_source: bool = True
    allow_live_promotion: bool = False
    max_file_bytes: int = 2 * 1024 * 1024
    max_mirror_files: int = 500
    process_timeout_seconds: float = 15.0
    min_fidelity_score: float = 0.80
    max_stub_ratio: float = 0.35
    ignored_dirs: tuple[str, ...] = (
        ".git",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        "node_modules",
        ".venv",
        "venv",
    )
    excluded_secret_files: tuple[str, ...] = (
        ".env",
        ".env.local",
        ".env.production",
        "secrets.json",
        "credentials.json",
        "id_rsa",
        "id_ed25519",
    )

    def validate_source_file(self, path: Path) -> tuple[bool, str]:
        """Check whether a source file may be copied into a twin mirror."""
        name_lower = path.name.lower()
        if name_lower in self.excluded_secret_files or name_lower.endswith(".pem") or name_lower.endswith(".key"):
            return False, "excluded_secret_file"
        try:
            size = path.stat().st_size
        except OSError:
            return False, "unreadable"
        if size > self.max_file_bytes:
            return False, "exceeds_max_file_bytes"
        return True, "ok"

    def assert_rollout_never_auto_promotes(self, auto_promote: bool = False) -> None:
        """Guarantee that Parallel Universe never auto-promotes to live systems."""
        if auto_promote or self.allow_live_promotion:
            raise PolicyViolation(
                "Auto-promotion to live systems is disabled by policy. "
                "Generate a gated rollout checklist with `propose-rollout` instead."
            )
