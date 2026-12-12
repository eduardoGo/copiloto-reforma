"""Autenticação simples para Beta Fechado (tokens de 48h assinados ou códigos estáticos)."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
import re
import time
import unicodedata
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from app.storage import Storage

COOKIE_NAME = "copiloto_beta_session"
_B36_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


class BetaAuthError(Exception):
    def __init__(self, message: str, status_code: int = 401) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


@dataclass
class BetaSession:
    owner_id: str
    label: str
    expires_at: Optional[float]
    auth_required: bool
    code_id: Optional[str] = None


def _env_truthy(name: str) -> bool:
    return (os.getenv(name) or "").strip().lower() in ("1", "true", "yes", "on")


def is_beta_auth_enabled() -> bool:
    if (os.getenv("BETA_TOKEN_SECRET") or "").strip():
        return True
    if (os.getenv("BETA_ACCESS_CODES") or "").strip():
        return True
    if _env_truthy("BETA_AUTH_REQUIRED"):
        return True
    return False


def _revoked_codes_set() -> set[str]:
    raw = os.getenv("BETA_REVOKED_CODES") or ""
    return {part.strip().upper() for part in raw.split(",") if part.strip()}


def _to_base36(value: int) -> str:
    if value < 0:
        raise ValueError("Valor base36 deve ser não-negativo.")
    if value == 0:
        return "0"
    digits: list[str] = []
    n = value
    while n > 0:
        n, rem = divmod(n, 36)
        digits.append(_B36_ALPHABET[rem])
    return "".join(reversed(digits))


def _sanitize_label(label: str) -> str:
    norm = unicodedata.normalize("NFKD", (label or "")).encode("ascii", "ignore").decode("ascii")
    cleaned = re.sub(r"[^A-Za-z0-9]", "", norm).upper()[:12]
    return cleaned or "BETA"


def generate_signed_beta_code(
    label: str,
    secret: str,
    ttl_hours: float = 48.0,
    now_ts: Optional[float] = None,
) -> tuple[str, float]:
    clean_secret = (secret or "").strip()
    if not clean_secret:
        raise ValueError("Segredo BETA_TOKEN_SECRET é obrigatório para gerar código assinado.")
    if ttl_hours <= 0:
        raise ValueError("ttl_hours deve ser positivo.")

    clean_label = _sanitize_label(label)
    base_now = float(now_ts if now_ts is not None else time.time())
    exp_ts = int(base_now + ttl_hours * 3600.0)
    exp_b36 = _to_base36(exp_ts)
    msg = f"{clean_label}:{exp_b36}".encode("utf-8")
    sig8 = hmac.new(clean_secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()[:8].upper()
    return f"{clean_label}-{exp_b36}-{sig8}", float(exp_ts)


def _parse_iso_expiry(spec: str) -> float:
    raw = spec.strip()
    if raw.endswith(("Z", "z")):
        raw = raw[:-1] + "+00:00"
    dt = datetime.fromisoformat(raw)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _parse_static_codes(raw_env: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for item in (raw_env or "").split(","):
        entry = item.strip()
        if not entry:
            continue
        if "@" in entry:
            code_part, spec = entry.split("@", 1)
            code_clean = code_part.strip().upper()
            spec_clean = spec.strip()
        else:
            code_clean = entry.upper()
            spec_clean = ""
        if code_clean:
            out.append((code_clean, spec_clean))
    return out


def verify_access_code(
    raw_code: str,
    storage: "Storage",
    now_ts: Optional[float] = None,
) -> BetaSession:
    now = float(now_ts if now_ts is not None else time.time())
    normalized = (raw_code or "").strip()
    normalized = normalized.strip("`\"'“”‘’")
    normalized = re.sub(r"[\u2010-\u2015\u2212]", "-", normalized)
    normalized = re.sub(r"\s+", "", normalized)
    code = normalized.upper()
    if not code:
        raise BetaAuthError("Informe o código de acesso para entrar.")

    revoked = _revoked_codes_set()
    if code in revoked:
        raise BetaAuthError("Este código de acesso foi revogado. Solicite um novo código.")

    token_secret = (os.getenv("BETA_TOKEN_SECRET") or "").strip()
    if token_secret and code.count("-") == 2:
        label_part, exp_b36, sig_part = code.split("-", 2)
        if label_part and exp_b36 and sig_part:
            msg = f"{label_part}:{exp_b36}".encode("utf-8")
            expected_sig8 = hmac.new(token_secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()[:8].upper()
            if hmac.compare_digest(sig_part, expected_sig8):
                try:
                    exp_ts = int(exp_b36, 36)
                except ValueError as exc:
                    raise BetaAuthError(
                        "Código de acesso inválido. Confira o código recebido ou solicite um novo."
                    ) from exc
                if exp_ts <= now:
                    raise BetaAuthError(
                        "Este código de acesso de 48h expirou. Solicite um novo código para continuar."
                    )
                return BetaSession(
                    owner_id=f"beta:{label_part.lower()}:{sig_part.lower()}",
                    label=label_part,
                    expires_at=float(exp_ts),
                    auth_required=True,
                    code_id=code,
                )

    static_raw = (os.getenv("BETA_ACCESS_CODES") or "").strip()
    if static_raw:
        for code_part, spec in _parse_static_codes(static_raw):
            if hmac.compare_digest(code, code_part):
                if code_part in revoked:
                    raise BetaAuthError("Este código de acesso foi revogado. Solicite um novo código.")
                code_hash = hashlib.sha256(code_part.encode("utf-8")).hexdigest()
                if not spec:
                    exp_ts = storage.get_or_create_code_expiry(code_hash, default_ttl_hours=48.0, now_ts=now)
                elif re.fullmatch(r"\d+(?:\.\d+)?h", spec, flags=re.IGNORECASE):
                    ttl_h = float(spec[:-1])
                    exp_ts = storage.get_or_create_code_expiry(code_hash, default_ttl_hours=ttl_h, now_ts=now)
                else:
                    try:
                        exp_ts = _parse_iso_expiry(spec)
                    except ValueError as exc:
                        raise BetaAuthError(
                            "Configuração inválida de validade para este código de acesso."
                        ) from exc

                if exp_ts <= now:
                    raise BetaAuthError(
                        "Este código de acesso de 48h expirou. Solicite um novo código para continuar."
                    )
                return BetaSession(
                    owner_id=f"beta:static:{code_hash[:12]}",
                    label=code_part,
                    expires_at=float(exp_ts),
                    auth_required=True,
                    code_id=code_part,
                )

    raise BetaAuthError("Código de acesso inválido. Confira o código recebido ou solicite um novo.")


def _cookie_signing_key() -> bytes:
    seed = (
        (os.getenv("BETA_SESSION_SECRET") or "").strip()
        or (os.getenv("BETA_TOKEN_SECRET") or "").strip()
        or (os.getenv("BETA_ACCESS_CODES") or "").strip()
        or "copiloto-reforma-beta-session-fallback"
    )
    return hashlib.sha256(seed.encode("utf-8")).digest()


def _b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64u_decode(text: str) -> bytes:
    padded = text + "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii"))


def encode_session_cookie(session: BetaSession) -> str:
    payload = {
        "owner_id": session.owner_id,
        "label": session.label,
        "exp": session.expires_at,
        "code_id": session.code_id,
    }
    raw_json = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    b64_payload = _b64u_encode(raw_json)
    sig = hmac.new(_cookie_signing_key(), b64_payload.encode("ascii"), hashlib.sha256).digest()
    return f"{b64_payload}.{_b64u_encode(sig)}"


def decode_session_cookie(token: str, now_ts: Optional[float] = None) -> BetaSession:
    now = float(now_ts if now_ts is not None else time.time())
    if not token or "." not in token:
        raise BetaAuthError("Sessão inválida. Informe seu código de acesso novamente.")

    b64_payload, b64_sig = token.split(".", 1)
    expected_sig = hmac.new(_cookie_signing_key(), b64_payload.encode("ascii"), hashlib.sha256).digest()
    try:
        actual_sig = _b64u_decode(b64_sig)
    except Exception as exc:
        raise BetaAuthError("Sessão inválida. Informe seu código de acesso novamente.") from exc

    if not hmac.compare_digest(actual_sig, expected_sig):
        raise BetaAuthError("Sessão inválida ou expirada. Informe seu código de acesso.")

    try:
        data = json.loads(_b64u_decode(b64_payload).decode("utf-8"))
        owner_id = str(data["owner_id"])
        label = str(data["label"])
        exp_val = data.get("exp")
        expires_at = float(exp_val) if exp_val is not None else None
        code_id = str(data["code_id"]) if data.get("code_id") else None
    except Exception as exc:
        raise BetaAuthError("Sessão corrompida. Informe seu código de acesso novamente.") from exc

    revoked = _revoked_codes_set()
    if code_id and code_id.upper() in revoked:
        raise BetaAuthError("Este código de acesso foi revogado. Solicite um novo código.")

    if expires_at is not None and expires_at <= now:
        raise BetaAuthError("Seu código de acesso de 48h expirou. Solicite um novo código para continuar.")

    return BetaSession(
        owner_id=owner_id,
        label=label,
        expires_at=expires_at,
        auth_required=True,
        code_id=code_id,
    )
