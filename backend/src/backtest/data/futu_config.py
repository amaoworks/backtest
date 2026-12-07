import base64
import secrets
import threading
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal
from urllib.parse import urlsplit

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ed25519, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from backtest.clock import isoformat
from backtest.config import Settings
from backtest.data.errors import DataError
from backtest.data.futu_client import (
    FutuQuoteClient,
    Quota,
    Sender,
    SignAlg,
    SymbolInfo,
)
from backtest.data.normalize import TimeSemantics
from backtest.db.models import FutuSetting
from backtest.db.session import session_scope
from backtest.strategies.schemas import Period

_CIPHER_PREFIX = "v1:"
_HKDF_SALT = b"backtest-futu-key-v1"
_HKDF_INFO = b"futu-private-key"
_AAD = b"futu_settings:1"
_NONCE_BYTES = 12


@dataclass(frozen=True, slots=True)
class EffectiveFutuConfig:
    source: Literal["database", "env"]
    version: int
    api_base: str
    api_key: str
    private_key_pem: str
    private_key_file: str
    sign_alg: SignAlg
    rate_limit_per_30s: int
    time_key_semantics: TimeSemantics
    has_private_key: bool
    private_key_source: Literal["database", "env_file", "env_inline", "none"]
    updated_at: datetime | None
    updated_by: str | None
    decrypt_error: str | None = None


def encryption_secret(settings: Settings) -> str:
    return settings.config_encryption_key.strip() or settings.session_secret.strip()


def can_encrypt_private_key(settings: Settings) -> bool:
    return len(encryption_secret(settings).encode("utf-8")) >= 32


def _derive_aes_key(settings: Settings) -> bytes:
    secret = encryption_secret(settings).encode("utf-8")
    if len(secret) < 32:
        raise DataError(
            "VALIDATION_ERROR",
            "保存私钥前请在环境变量配置至少 32 字节的 CONFIG_ENCRYPTION_KEY 或 SESSION_SECRET。",
        )
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=_HKDF_SALT,
        info=_HKDF_INFO,
    ).derive(secret)


def encrypt_private_key(pem: str, settings: Settings) -> str:
    key = _derive_aes_key(settings)
    nonce = secrets.token_bytes(_NONCE_BYTES)
    ciphertext = AESGCM(key).encrypt(nonce, pem.encode("utf-8"), _AAD)
    encoded = base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii")
    return f"{_CIPHER_PREFIX}{encoded}"


def decrypt_private_key(token: str, settings: Settings) -> str:
    if not token.startswith(_CIPHER_PREFIX):
        raise DataError(
            "DATA_SOURCE_UNAVAILABLE", "富途私钥密文格式无效，请在后台重新保存私钥。"
        )
    try:
        key = _derive_aes_key(settings)
        raw = base64.urlsafe_b64decode(
            token.removeprefix(_CIPHER_PREFIX).encode("ascii")
        )
        if len(raw) <= _NONCE_BYTES:
            raise ValueError("truncated ciphertext")
        nonce, ciphertext = raw[:_NONCE_BYTES], raw[_NONCE_BYTES:]
        plain = AESGCM(key).decrypt(nonce, ciphertext, _AAD)
        return plain.decode("utf-8")
    except (InvalidTag, ValueError, DataError) as error:
        raise DataError(
            "DATA_SOURCE_UNAVAILABLE",
            "富途私钥解密失败（可能更改了加密密钥或 SESSION_SECRET），请在后台重新保存私钥。",
        ) from error


def normalize_pem(raw: str) -> str:
    pem = raw.strip()
    if "\n" not in pem and "\\n" in pem:
        pem = pem.replace("\\r\\n", "\n").replace("\\n", "\n")
    return pem


def validate_private_key_pem(raw: str, sign_alg: SignAlg) -> str:
    pem = normalize_pem(raw)
    if not pem:
        raise DataError("VALIDATION_ERROR", "请输入有效的私钥 PEM 内容。")
    try:
        loaded = serialization.load_pem_private_key(pem.encode("utf-8"), password=None)
    except (ValueError, TypeError) as error:
        raise DataError(
            "VALIDATION_ERROR", "私钥 PEM 无法解析，请检查格式。"
        ) from error
    if sign_alg == "Ed25519" and isinstance(loaded, ed25519.Ed25519PrivateKey):
        return pem
    if sign_alg == "RSA-SHA256" and isinstance(loaded, rsa.RSAPrivateKey):
        return pem
    raise DataError(
        "VALIDATION_ERROR",
        f"签名算法（{sign_alg}）与私钥类型不一致。",
    )


def normalize_api_base(raw: str) -> str:
    value = raw.strip().rstrip("/")
    try:
        parsed = urlsplit(value)
        _ = parsed.port
    except ValueError:
        raise DataError(
            "VALIDATION_ERROR", "API 地址必须是有效的 HTTP(S) 地址。"
        ) from None
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.query
        or parsed.fragment
    ):
        raise DataError(
            "VALIDATION_ERROR",
            "API 地址必须是有效的 HTTP(S) 地址，例如 https://webapi.futunn.com。",
        )
    return value


def mask_api_key(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        return ""
    if len(cleaned) <= 8:
        return "*" * len(cleaned)
    return f"{cleaned[:4]}…{cleaned[-4:]}"


def _as_sign_alg(value: str) -> SignAlg:
    return "RSA-SHA256" if value == "RSA-SHA256" else "Ed25519"


def _as_time_semantics(value: str) -> TimeSemantics:
    return "bar_end" if value == "bar_end" else "bar_start"


def load_effective_futu_config(
    session: Session, settings: Settings
) -> EffectiveFutuConfig:
    row = session.get(FutuSetting, 1)
    if row is not None:
        pem = ""
        decrypt_error: str | None = None
        has_key = bool(row.encrypted_private_key)
        if row.encrypted_private_key:
            try:
                pem = decrypt_private_key(row.encrypted_private_key, settings)
            except DataError as error:
                decrypt_error = str(error)
        return EffectiveFutuConfig(
            source="database",
            version=row.version,
            api_base=row.api_base,
            api_key=row.api_key,
            private_key_pem=pem,
            private_key_file="",
            sign_alg=_as_sign_alg(row.sign_alg),
            rate_limit_per_30s=row.rate_limit_per_30s,
            time_key_semantics=_as_time_semantics(row.time_key_semantics),
            has_private_key=has_key,
            private_key_source="database" if has_key else "none",
            updated_at=row.updated_at,
            updated_by=row.updated_by,
            decrypt_error=decrypt_error,
        )

    inline_pem = settings.futu_api_private_key.strip()
    key_file = settings.futu_api_private_key_file.strip()
    if inline_pem:
        key_source: Literal["database", "env_file", "env_inline", "none"] = "env_inline"
    elif key_file:
        key_source = "env_file"
    else:
        key_source = "none"
    return EffectiveFutuConfig(
        source="env",
        version=0,
        api_base=settings.futu_api_base,
        api_key=settings.futu_api_key.strip(),
        private_key_pem=inline_pem,
        private_key_file=key_file,
        sign_alg=settings.futu_api_sign_alg,
        rate_limit_per_30s=settings.futu_rate_limit_per_30s,
        time_key_semantics=settings.futu_time_key_semantics,
        has_private_key=key_source != "none",
        private_key_source=key_source,
        updated_at=None,
        updated_by=None,
        decrypt_error=None,
    )


def public_futu_config(
    effective: EffectiveFutuConfig, settings: Settings
) -> dict[str, object]:
    return {
        "source": effective.source,
        "api_base": effective.api_base,
        "api_key_masked": mask_api_key(effective.api_key),
        "has_api_key": bool(effective.api_key),
        "has_private_key": effective.has_private_key,
        "private_key_source": effective.private_key_source,
        "sign_alg": effective.sign_alg,
        "rate_limit_per_30s": effective.rate_limit_per_30s,
        "time_key_semantics": effective.time_key_semantics,
        "can_save_private_key": can_encrypt_private_key(settings),
        "decrypt_error": effective.decrypt_error,
        "updated_at": isoformat(effective.updated_at),
        "updated_by": effective.updated_by,
    }


def build_futu_client(
    effective: EffectiveFutuConfig,
    *,
    sender: Sender | None = None,
    sync_clock: bool | None = None,
) -> FutuQuoteClient:
    return FutuQuoteClient(
        api_base=effective.api_base,
        api_key=effective.api_key,
        private_key_pem=effective.private_key_pem,
        private_key_file=effective.private_key_file,
        sign_alg=effective.sign_alg,
        rate_limit=effective.rate_limit_per_30s,
        sender=sender,
        sync_clock=sync_clock,
    )


class ManagedFutuClient:
    """Database-backed FutuQuoteClient that hot-reloads on config version changes."""

    def __init__(
        self,
        factory: sessionmaker[Session],
        settings: Settings,
        *,
        sender: Sender | None = None,
        sync_clock: bool | None = None,
    ) -> None:
        self._factory = factory
        self._settings = settings
        self._sender = sender
        self._sync_clock = sync_clock
        self._lock = threading.Lock()
        self._version: int | None = None
        self._inner: FutuQuoteClient | None = None
        self._time_semantics: TimeSemantics = settings.futu_time_key_semantics
        self._decrypt_error: str | None = None

    def config_version(self) -> int:
        with session_scope(self._factory) as session:
            version = session.scalar(
                select(FutuSetting.version).where(FutuSetting.id == 1)
            )
            return int(version) if version is not None else 0

    def _current(self) -> tuple[FutuQuoteClient, str | None]:
        version = self.config_version()
        with self._lock:
            if self._inner is not None and self._version == version:
                return self._inner, self._decrypt_error
        with session_scope(self._factory) as session:
            effective = load_effective_futu_config(session, self._settings)
        fresh = build_futu_client(
            effective, sender=self._sender, sync_clock=self._sync_clock
        )
        old: FutuQuoteClient | None = None
        with self._lock:
            old = self._inner
            self._inner = fresh
            self._version = effective.version
            self._time_semantics = effective.time_key_semantics
            self._decrypt_error = effective.decrypt_error
            client = self._inner
            decrypt_error = self._decrypt_error
        if old is not None:
            old.close()
        return client, decrypt_error

    @property
    def configured(self) -> bool:
        client, decrypt_error = self._current()
        if decrypt_error:
            return True
        return client.configured

    def supports(self, period: str, adjustment: str) -> bool:
        return period in {"1d", "5m"} and adjustment in {"none", "qfq"}

    @property
    def time_semantics(self) -> TimeSemantics:
        self._current()
        with self._lock:
            return self._time_semantics

    def history_rows(
        self,
        code: str,
        start: date,
        end: date,
        period: Period,
        adjustment: str,
        *,
        stop: threading.Event | None = None,
    ) -> list[dict[str, object]]:
        client, decrypt_error = self._current()
        if decrypt_error:
            raise DataError("DATA_SOURCE_UNAVAILABLE", decrypt_error)
        return client.history_rows(code, start, end, period, adjustment, stop=stop)

    def quota(self, *, stop: threading.Event | None = None) -> Quota:
        client, decrypt_error = self._current()
        if decrypt_error:
            raise DataError("DATA_SOURCE_UNAVAILABLE", decrypt_error)
        return client.quota(stop=stop)

    def ensure_quota(
        self, code: str, known_symbols: set[str], *, stop: threading.Event | None = None
    ) -> None:
        client, decrypt_error = self._current()
        if decrypt_error:
            raise DataError("DATA_SOURCE_UNAVAILABLE", decrypt_error)
        client.ensure_quota(code, known_symbols, stop=stop)

    def symbol(self, code: str) -> SymbolInfo:
        client, decrypt_error = self._current()
        if decrypt_error:
            raise DataError("DATA_SOURCE_UNAVAILABLE", decrypt_error)
        return client.symbol(code)

    def close(self) -> None:
        with self._lock:
            inner = self._inner
            self._inner = None
            self._version = None
        if inner is not None:
            inner.close()
