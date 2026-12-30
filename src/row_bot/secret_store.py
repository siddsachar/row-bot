"""Secure storage adapters for Row-Bot secrets.

The platform keyring remains the default. Windows desktop installs can recover
from Credential Manager write exhaustion with user-scoped DPAPI records, and an
explicitly keyed server deployment can use encrypted records in its persistent
data directory when the platform backend is unavailable. This module never
falls back to plaintext files.

A server's key for those records comes from, in order (H2): the host's
``ROW_BOT_SECRET_STORE_KEY`` environment variable, taken out of the environment
at start; the key file in ``ROW_BOT_SECRETS_DIR`` (Compose); or a key Row-Bot
made at the first start of a container that had neither, on the data volume
outside ``secure-secrets``. A computer never gets a key file: its keychain
keeps its secrets.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import pathlib
import re
import secrets
import stat
import sys
from collections.abc import Callable
from typing import Any

from row_bot import file_replace
from row_bot.brand import APP_DATA_DIR_ENV, KEYRING_SERVICE_PREFIX, default_data_dir
from row_bot.environment_secrets import keep_environment_private, take_secret
from row_bot.runtime_paths import CONTAINERIZED_ENV

logger = logging.getLogger(__name__)

DATA_DIR = pathlib.Path(os.environ.get(APP_DATA_DIR_ENV) or default_data_dir())


def service_name_for(data_dir: pathlib.Path | str) -> str:
    """Return the keyring service name for a Row-Bot data directory."""
    path = pathlib.Path(data_dir).resolve()
    return f"{KEYRING_SERVICE_PREFIX}:{hashlib.sha256(str(path).encode('utf-8')).hexdigest()[:12]}"


SERVICE_NAME = service_name_for(DATA_DIR)
SERVER_SECRETS_DIR_ENV = "ROW_BOT_SECRETS_DIR"
DEFAULT_SERVER_SECRETS_DIR = pathlib.Path("/run/secrets")
MAX_SERVER_SECRET_BYTES = 64 * 1024
_SERVER_SECRET_NAME = re.compile(r"^[A-Z][A-Z0-9_]{0,127}$")
PERSISTENT_SERVER_SECRET_KEY_NAME = "ROW_BOT_SECRET_STORE_KEY"
PERSISTENT_SERVER_SECRET_DIR_NAME = "secure-secrets"
# The key a container makes for itself when its host gives it none, in the data folder beside
# (never inside) the records it opens. Backups and restores leave it alone (profile_restore).
DATA_VOLUME_KEY_DIR_NAME = "secret-store-key"
# A record every start opens: a key that can't was not the one the saved secrets were made with.
_KEY_CHECK = ("Row-Bot secret store", "key-check")
_PERSISTENT_SERVER_SECRET_KEY = re.compile(r"^[0-9a-fA-F]{64}$")
_PERSISTENT_SERVER_SECRET_MAGIC = b"ROWBOT-SECRET-V1\x00"
_WINDOWS_USER_SECRET_MAGIC = b"ROWBOT-DPAPI-V1\x00"
_PERSISTENT_SERVER_SECRET_NONCE_BYTES = 12
MAX_PERSISTENT_SERVER_SECRET_BYTES = MAX_SERVER_SECRET_BYTES + 1024

_backend_override: Any | None = None
# A sandbox's own keychain entries, by name only, never a value: a keychain can't list them, so the Row-Bot that
# made the sandbox reads this to remove them when it is deleted. In its data folder.
SANDBOX_ENTRIES = "keychain-entries.jsonl"
# The host's key, once taken out of the environment: it lives in this process's memory only.
_environment_key: bytes | None = None
_change_listeners: list[Callable[[str], None]] = []
_changes = 0  # Secrets saved or removed so far: readers compare it, so a missed listener never leaves them stale.


def on_change(listener: Callable[[str], None]) -> None:
    """Call ``listener(namespace)`` after a secret is saved or removed; never with a name or value."""
    if listener not in _change_listeners:
        _change_listeners.append(listener)


def change_count() -> int:
    """How many secrets have been saved or removed since this module loaded."""
    return _changes


def notify_change(namespace: str) -> None:
    """Tell listeners a secret in ``namespace`` changed (also used for session-only keys)."""
    global _changes
    _changes += 1
    for listener in list(_change_listeners):
        try:
            listener(namespace)
        except Exception:
            logger.debug("A secret change listener failed", exc_info=True)


def _docs_capture_active() -> bool:
    return str(os.environ.get("ROW_BOT_DOCS_CAPTURE") or "").strip().lower() in {"1", "true", "yes", "on"}


def _test_mode_active() -> bool:
    return str(os.environ.get("ROW_BOT_TEST_MODE") or "").strip().lower() in {"1", "true", "yes", "on"}


def _marketing_capture_secret_reads_authorized() -> bool:
    truthy = {"1", "true", "yes", "on"}
    return (
        _docs_capture_active()
        and str(os.environ.get("ROW_BOT_DOCS_REAL_DATA") or "").strip().lower() in truthy
        and str(os.environ.get("ROW_BOT_MARKETING_CAPTURE") or "").strip().lower() in truthy
    )


class SecretStoreError(RuntimeError):
    """Raised when the platform secret store cannot complete an operation."""


def _key_file_text(key_path: pathlib.Path) -> str:
    """A key file's 64 hexadecimal characters: a regular file, never a link, or this fails closed."""
    try:
        if key_path.is_symlink():
            raise SecretStoreError("persistent server secret key must not be a symlink")
        info = key_path.stat()
        if not stat.S_ISREG(info.st_mode):
            raise SecretStoreError("persistent server secret key must be regular")
        value = key_path.read_text(encoding="ascii")
    except SecretStoreError:
        raise
    except (OSError, UnicodeError) as exc:
        raise SecretStoreError(
            "persistent server secret key could not be validated"
        ) from exc
    if value.endswith("\r\n"):
        value = value[:-2]
    elif value.endswith("\n"):
        value = value[:-1]
    if not _PERSISTENT_SERVER_SECRET_KEY.fullmatch(value):
        raise SecretStoreError(
            f"{PERSISTENT_SERVER_SECRET_KEY_NAME} must contain exactly 64 hexadecimal characters"
        )
    return value


def initialize_persistent_server_secret_store(
    directory: pathlib.Path | str,
    *,
    owner_uid: int | None = None,
    owner_gid: int | None = None,
    directory_mode: int = 0o700,
    key_mode: int = 0o400,
) -> pathlib.Path:
    """Create or validate the master key used by a headless server deployment.

    The key is generated once with an exclusive create and is never returned or
    logged.  Existing keys are validated before their ownership or permissions
    are normalized, so an invalid or replaced key always fails closed.
    """
    target_directory = pathlib.Path(directory)
    if target_directory.is_symlink():
        raise SecretStoreError(
            "persistent server secret directory must not be a symlink"
        )
    try:
        target_directory.mkdir(mode=directory_mode, parents=True, exist_ok=True)
        if not target_directory.is_dir():
            raise SecretStoreError("persistent server secret path must be a directory")
    except SecretStoreError:
        raise
    except OSError as exc:
        raise SecretStoreError(
            "persistent server secret directory is unavailable"
        ) from exc

    key_path = target_directory / PERSISTENT_SERVER_SECRET_KEY_NAME
    if key_path.is_symlink():
        raise SecretStoreError("persistent server secret key must not be a symlink")
    try:
        descriptor = os.open(
            key_path,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL,
            key_mode,
        )
    except FileExistsError:
        descriptor = None
    except OSError as exc:
        raise SecretStoreError(
            "persistent server secret key could not be created"
        ) from exc

    if descriptor is not None:
        try:
            with os.fdopen(descriptor, "w", encoding="ascii", newline="") as handle:
                descriptor = None
                handle.write(secrets.token_hex(32))
                handle.flush()
                os.fsync(handle.fileno())
        except OSError as exc:
            try:
                key_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise SecretStoreError(
                "persistent server secret key could not be written"
            ) from exc
        finally:
            if descriptor is not None:
                os.close(descriptor)

    _key_file_text(key_path)

    uid = -1 if owner_uid is None else int(owner_uid)
    gid = -1 if owner_gid is None else int(owner_gid)
    try:
        os.chmod(target_directory, directory_mode)
        os.chmod(key_path, key_mode)
        if uid != -1 or gid != -1:
            os.chown(target_directory, uid, gid)
            os.chown(key_path, uid, gid)
    except OSError as exc:
        raise SecretStoreError(
            "persistent server secret permissions could not be secured"
        ) from exc
    return key_path


def take_environment_key() -> None:
    """In server mode, take ``ROW_BOT_SECRET_STORE_KEY`` out of the environment into this process's memory (H2).

    The server's first step, before it starts any program, so no shell, MCP server, Claude Code,
    browser or other program inherits the key. Outside server mode the variable is left alone.
    """
    if str(os.environ.get("ROW_BOT_DEPLOYMENT_MODE") or "").strip().lower() == "server":
        keep_environment_private()
        _take_environment_key()


def _take_environment_key() -> None:
    global _environment_key
    value = take_secret(PERSISTENT_SERVER_SECRET_KEY_NAME)
    if value is None:
        return
    value = value.strip()
    if not _PERSISTENT_SERVER_SECRET_KEY.fullmatch(value):
        # Never the value itself: it is gone from the environment, and this message is all that's left.
        raise SecretStoreError(
            f"{PERSISTENT_SERVER_SECRET_KEY_NAME} must contain exactly 64 hexadecimal characters"
        )
    _environment_key = bytes.fromhex(value)


def server_child_environment() -> dict[str, str]:
    """The key ``row-bot serve`` took from its environment, for its own server process alone.

    The server takes it out of its environment again at start (``take_environment_key``). Empty
    when no key was taken.
    """
    if _environment_key is None:
        return {}
    return {PERSISTENT_SERVER_SECRET_KEY_NAME: _environment_key.hex()}


def prepare_server_store_at_start() -> None:
    """``row-bot serve``'s secret-store step, before it starts any program (H2).

    The host's key leaves the environment. A container with no key and no saved secrets gets a key
    of its own on the data volume; a computer never does. Then the key must open what was saved
    with it: if it doesn't, or saved secrets have no key at all, this raises ``SecretStoreError``
    saying what to do, and deletes nothing.
    """
    _take_environment_key()
    if isinstance(_backend_override, MemoryBackend):
        return
    records = _persistent_server_secret_directory()
    data_key = _data_volume_key_path()
    active = _active_key()
    if active is None:
        if os.environ.get(CONTAINERIZED_ENV) != "1":
            return
        if any(records.glob("*.secret")):
            # A new key would never open them: they need the one they were saved with.
            raise SecretStoreError(
                f"the saved secrets in {records} need the secret-store key they were saved with, and "
                f"there is none. Set {PERSISTENT_SERVER_SECRET_KEY_NAME} to that key (or mount its file in "
                f"{SERVER_SECRETS_DIR_ENV} again), or move {records} aside to start again without them. "
                "Nothing was deleted."
            )
        initialize_persistent_server_secret_store(data_key.parent)
        logger.info(
            "Row-Bot made its secret-store key in %s. It sits on the data volume; Row-Bot's own "
            "backups leave it out",
            data_key,
        )
        source = str(data_key)
    else:
        source = active[1]
    try:
        _configured, check = _read_persistent_server_secret(*_KEY_CHECK)
    except SecretStoreError:
        raise SecretStoreError(_key_mismatch(source, records, data_key)) from None
    if check is None:
        _write_persistent_server_secret(*_KEY_CHECK, _KEY_CHECK[1])
    if source != str(data_key) and (data_key.exists() or data_key.is_symlink()):
        logger.warning(
            "%s is no longer used: the secret-store key now comes from %s. Delete the file to keep "
            "the key off the data volume",
            data_key,
            source,
        )


def _key_mismatch(source: str, records: pathlib.Path, data_key: pathlib.Path) -> str:
    """What an owner reads when the key doesn't open the saved secrets: never a key itself."""
    message = f"the secret-store key in {source} doesn't open the saved secrets in {records}. "
    saved_with_data_key = False
    if source != str(data_key):
        try:
            own = _data_volume_key()
            if own is not None:
                saved_with_data_key = _read_persistent_server_secret(*_KEY_CHECK, key=own)[1] is not None
        except SecretStoreError:
            saved_with_data_key = False
    if saved_with_data_key:
        message += (
            f"They were saved with the key Row-Bot made in {data_key}: remove {source} so Row-Bot "
            f"uses that key again, or set {PERSISTENT_SERVER_SECRET_KEY_NAME} to that file's contents. "
        )
    else:
        message += f"Use the key they were saved with, or move {records} aside to start again without them. "
    return message + "Nothing was deleted."


def server_secrets_dir() -> pathlib.Path | None:
    """Return the explicitly configured server secret directory, if active."""
    configured = str(os.environ.get(SERVER_SECRETS_DIR_ENV) or "").strip()
    if configured:
        return pathlib.Path(configured)
    deployment = str(os.environ.get("ROW_BOT_DEPLOYMENT_MODE") or "").lower()
    if deployment == "server" and DEFAULT_SERVER_SECRETS_DIR.exists():
        return DEFAULT_SERVER_SECRETS_DIR
    return None


def read_server_secret(
    name: str,
    *,
    allowed_names: set[str] | frozenset[str],
) -> str | None:
    """Read an allowlisted regular secret file without copying it to data."""
    secret_name = str(name or "").strip()
    directory = server_secrets_dir()
    if directory is None:
        return None
    allowed = frozenset(str(value) for value in allowed_names)
    if not _SERVER_SECRET_NAME.fullmatch(secret_name) or secret_name not in allowed:
        raise SecretStoreError("server secret name is not allowlisted")
    try:
        base = directory.resolve(strict=True)
    except FileNotFoundError:
        return None
    candidate = base / secret_name
    try:
        if candidate.is_symlink():
            raise SecretStoreError("server secret file must not be a symlink")
        info = candidate.stat()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise SecretStoreError("server secret file cannot be inspected") from exc
    if not stat.S_ISREG(info.st_mode):
        raise SecretStoreError("server secret file must be regular")
    if info.st_size > MAX_SERVER_SECRET_BYTES:
        raise SecretStoreError("server secret file is too large")
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(base)
        raw = resolved.read_bytes()
    except (OSError, ValueError) as exc:
        raise SecretStoreError("server secret file is outside the configured directory") from exc
    if len(raw) > MAX_SERVER_SECRET_BYTES:
        raise SecretStoreError("server secret file is too large")
    try:
        value = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SecretStoreError("server secret file must be UTF-8") from exc
    if value.endswith("\r\n"):
        value = value[:-2]
    elif value.endswith("\n"):
        value = value[:-1]
    return value or None


def server_secret_status(
    name: str,
    *,
    allowed_names: set[str] | frozenset[str],
) -> dict[str, object]:
    """Return value-free externally-managed secret status."""
    value = read_server_secret(name, allowed_names=allowed_names)
    return {
        "configured": bool(value),
        "source": "secret_file" if value else "",
        "externally_managed": bool(value),
        "fingerprint": fingerprint(value or ""),
    }


def _active_key() -> tuple[bytes, str] | None:
    """The key for encrypted records and where it came from: the host's environment variable, the
    key file in ``ROW_BOT_SECRETS_DIR``, then the key a container made on its data volume."""
    if isinstance(_backend_override, MemoryBackend):
        return None  # use_memory_backend(): no key and no record on disk, ever
    if _environment_key is not None:
        return _environment_key, PERSISTENT_SERVER_SECRET_KEY_NAME
    value = read_server_secret(
        PERSISTENT_SERVER_SECRET_KEY_NAME,
        allowed_names={PERSISTENT_SERVER_SECRET_KEY_NAME},
    )
    if value is not None:
        if not _PERSISTENT_SERVER_SECRET_KEY.fullmatch(value):
            raise SecretStoreError(
                f"{PERSISTENT_SERVER_SECRET_KEY_NAME} must contain exactly 64 hexadecimal characters"
            )
        return bytes.fromhex(value), str(server_secrets_dir() / PERSISTENT_SERVER_SECRET_KEY_NAME)
    own = _data_volume_key()
    return (own, str(_data_volume_key_path())) if own is not None else None


def _persistent_server_secret_key() -> bytes | None:
    active = _active_key()
    return active[0] if active is not None else None


def _data_volume_key_path() -> pathlib.Path:
    return (
        _persistent_server_secret_directory().parent
        / DATA_VOLUME_KEY_DIR_NAME
        / PERSISTENT_SERVER_SECRET_KEY_NAME
    )


def _data_volume_key() -> bytes | None:
    path = _data_volume_key_path()
    if not path.exists() and not path.is_symlink():
        return None
    return bytes.fromhex(_key_file_text(path))


def persistent_server_store_configured() -> bool:
    """Return whether an explicit encrypted server secret store is configured."""
    return _persistent_server_secret_key() is not None


def _persistent_server_secret_directory() -> pathlib.Path:
    configured = str(os.environ.get(APP_DATA_DIR_ENV) or "").strip()
    data_dir = pathlib.Path(configured) if configured else DATA_DIR
    return data_dir / PERSISTENT_SERVER_SECRET_DIR_NAME


def _persistent_server_secret_identity(service: str, account: str) -> tuple[pathlib.Path, bytes]:
    identity = f"{service}\x00{account}".encode("utf-8")
    filename = f"{hashlib.sha256(identity).hexdigest()}.secret"
    return _persistent_server_secret_directory() / filename, identity


def _prepare_persistent_server_secret_directory() -> pathlib.Path:
    directory = _persistent_server_secret_directory()
    if directory.is_symlink():
        raise SecretStoreError("persistent server secret directory must not be a symlink")
    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not directory.is_dir():
            raise SecretStoreError("persistent server secret path must be a directory")
        os.chmod(directory, 0o700)
    except SecretStoreError:
        raise
    except OSError as exc:
        raise SecretStoreError("persistent server secret directory is unavailable") from exc
    return directory


def _read_persistent_server_secret(
    service: str,
    account: str,
    *,
    key: bytes | None = None,
) -> tuple[bool, str | None]:
    key = key if key is not None else _persistent_server_secret_key()
    if key is None:
        return False, None
    path, identity = _persistent_server_secret_identity(service, account)
    try:
        if path.is_symlink():
            raise SecretStoreError("persistent server secret record must not be a symlink")
        info = path.stat()
    except FileNotFoundError:
        return True, None
    except SecretStoreError:
        raise
    except OSError as exc:
        raise SecretStoreError("persistent server secret record cannot be inspected") from exc
    if not stat.S_ISREG(info.st_mode):
        raise SecretStoreError("persistent server secret record must be regular")
    if info.st_size > MAX_PERSISTENT_SERVER_SECRET_BYTES:
        raise SecretStoreError("persistent server secret record is too large")
    try:
        payload = path.read_bytes()
    except OSError as exc:
        raise SecretStoreError("persistent server secret record cannot be read") from exc
    prefix_size = len(_PERSISTENT_SERVER_SECRET_MAGIC)
    nonce_end = prefix_size + _PERSISTENT_SERVER_SECRET_NONCE_BYTES
    if not payload.startswith(_PERSISTENT_SERVER_SECRET_MAGIC) or len(payload) <= nonce_end:
        raise SecretStoreError("persistent server secret record has an unsupported format")
    nonce = payload[prefix_size:nonce_end]
    ciphertext = payload[nonce_end:]
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        plaintext = AESGCM(key).decrypt(nonce, ciphertext, identity)
        value = plaintext.decode("utf-8")
    except Exception as exc:
        raise SecretStoreError("persistent server secret record could not be decrypted") from exc
    return True, value or None


def _write_persistent_server_secret(service: str, account: str, value: str) -> bool:
    key = _persistent_server_secret_key()
    if key is None:
        return False
    directory = _prepare_persistent_server_secret_directory()
    path, identity = _persistent_server_secret_identity(service, account)
    if path.exists() or path.is_symlink():
        _read_persistent_server_secret(service, account)
    nonce = secrets.token_bytes(_PERSISTENT_SERVER_SECRET_NONCE_BYTES)
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        ciphertext = AESGCM(key).encrypt(nonce, str(value).encode("utf-8"), identity)
    except Exception as exc:
        raise SecretStoreError("persistent server secret could not be encrypted") from exc
    payload = _PERSISTENT_SERVER_SECRET_MAGIC + nonce + ciphertext
    temporary = directory / f".{path.name}.{secrets.token_hex(8)}.tmp"
    file_descriptor: int | None = None
    try:
        file_descriptor = os.open(
            temporary,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL,
            0o600,
        )
        with os.fdopen(file_descriptor, "wb") as handle:
            file_descriptor = None
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        file_replace.replace(temporary, path)
        os.chmod(path, 0o600)
    except OSError as exc:
        if file_descriptor is not None:
            os.close(file_descriptor)
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise SecretStoreError("persistent server secret record could not be written") from exc
    return True


def _delete_persistent_server_secret(service: str, account: str) -> bool:
    key = _persistent_server_secret_key()
    if key is None:
        return False
    path, _identity = _persistent_server_secret_identity(service, account)
    if path.is_symlink():
        raise SecretStoreError("persistent server secret record must not be a symlink")
    if path.exists():
        _read_persistent_server_secret(service, account)
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        raise SecretStoreError("persistent server secret record could not be deleted") from exc
    return True


def _windows_user_secret_supported() -> bool:
    """Return whether user-scoped Windows DPAPI storage is available."""
    return os.name == "nt" and not _test_mode_active() and server_secrets_dir() is None


def _windows_crypt_data(data: bytes, entropy: bytes, *, protect: bool) -> bytes:
    """Protect or unprotect bytes with the current Windows user's DPAPI key."""
    import ctypes
    from ctypes import wintypes

    class _DataBlob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]

    def _blob(value: bytes) -> tuple[_DataBlob, Any]:
        buffer = ctypes.create_string_buffer(value)
        return _DataBlob(len(value), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte))), buffer

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    input_blob, input_buffer = _blob(data)
    entropy_blob, entropy_buffer = _blob(entropy)
    output_blob = _DataBlob()
    if protect:
        operation = crypt32.CryptProtectData
        operation.argtypes = [ctypes.POINTER(_DataBlob), wintypes.LPCWSTR, ctypes.POINTER(_DataBlob),
                              ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DataBlob)]
    else:
        operation = crypt32.CryptUnprotectData
        operation.argtypes = [ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.POINTER(_DataBlob),
                              ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DataBlob)]
    operation.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    result = operation(ctypes.byref(input_blob), None, ctypes.byref(entropy_blob), None, None,
                       0x1, ctypes.byref(output_blob))  # CRYPTPROTECT_UI_FORBIDDEN
    # The backing buffers must stay alive until the DPAPI call returns.
    del input_buffer, entropy_buffer
    if not result:
        raise OSError(ctypes.get_last_error(), "Windows credential protection failed")
    try:
        return ctypes.string_at(output_blob.pbData, output_blob.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(output_blob.pbData, ctypes.c_void_p))


def _protect_windows_user_data(data: bytes, entropy: bytes) -> bytes:
    return _windows_crypt_data(data, entropy, protect=True)


def _unprotect_windows_user_data(data: bytes, entropy: bytes) -> bytes:
    return _windows_crypt_data(data, entropy, protect=False)


def _read_windows_user_secret(service: str, account: str) -> tuple[bool, str | None]:
    if not _windows_user_secret_supported():
        return False, None
    path, identity = _persistent_server_secret_identity(service, account)
    try:
        if path.is_symlink():
            raise SecretStoreError("Windows user secret record must not be a symlink")
        info = path.stat()
    except FileNotFoundError:
        return True, None
    except SecretStoreError:
        raise
    except OSError as exc:
        raise SecretStoreError("Windows user secret record cannot be inspected") from exc
    if not stat.S_ISREG(info.st_mode):
        raise SecretStoreError("Windows user secret record must be regular")
    if info.st_size > MAX_PERSISTENT_SERVER_SECRET_BYTES:
        raise SecretStoreError("Windows user secret record is too large")
    try:
        payload = path.read_bytes()
    except OSError as exc:
        raise SecretStoreError("Windows user secret record cannot be read") from exc
    if not payload.startswith(_WINDOWS_USER_SECRET_MAGIC):
        raise SecretStoreError("Windows user secret record has an unsupported format")
    try:
        plaintext = _unprotect_windows_user_data(payload[len(_WINDOWS_USER_SECRET_MAGIC):], identity)
        value = plaintext.decode("utf-8")
    except Exception as exc:
        raise SecretStoreError("Windows user secret record could not be decrypted") from exc
    return True, value or None


def _write_windows_user_secret(service: str, account: str, value: str) -> bool:
    if not _windows_user_secret_supported():
        return False
    directory = _prepare_persistent_server_secret_directory()
    path, identity = _persistent_server_secret_identity(service, account)
    if path.exists() or path.is_symlink():
        _read_windows_user_secret(service, account)
    try:
        protected = _protect_windows_user_data(str(value).encode("utf-8"), identity)
    except Exception as exc:
        raise SecretStoreError("Windows user secret could not be encrypted") from exc
    payload = _WINDOWS_USER_SECRET_MAGIC + protected
    temporary = directory / f".{path.name}.{secrets.token_hex(8)}.tmp"
    file_descriptor: int | None = None
    try:
        file_descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(file_descriptor, "wb") as handle:
            file_descriptor = None
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        file_replace.replace(temporary, path)
        os.chmod(path, 0o600)
    except OSError as exc:
        if file_descriptor is not None:
            os.close(file_descriptor)
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise SecretStoreError("Windows user secret record could not be written") from exc
    return True


def _delete_windows_user_secret(service: str, account: str) -> bool:
    if not _windows_user_secret_supported():
        return False
    path, _identity = _persistent_server_secret_identity(service, account)
    if path.is_symlink():
        raise SecretStoreError("Windows user secret record must not be a symlink")
    if path.exists():
        _read_windows_user_secret(service, account)
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        raise SecretStoreError("Windows user secret record could not be deleted") from exc
    return True


def _win32_error_code(exc: BaseException) -> int | None:
    """The Windows error code behind a keyring failure (keyring may wrap pywin32's error), or None."""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        code = getattr(current, "winerror", None)
        if isinstance(code, int) and code:
            return code
        if type(current).__module__ == "pywintypes" and current.args and isinstance(current.args[0], int):
            return current.args[0]  # pywintypes.error(winerror, funcname, strerror)
        current = current.__cause__ or current.__context__
    return None


def _is_unavailable_error(exc: BaseException) -> bool:
    """Return True for expected missing/disabled keyring backend failures."""
    name = exc.__class__.__name__.lower()
    module = exc.__class__.__module__.lower()
    message = str(exc).lower()
    return (
        "nokeyring" in name
        or "keyring.errors" in module and "backend" in message and "available" in message
        or "no recommended backend" in message
        or "keyring is unavailable" in message
        or "keyring unavailable" in message
    )


def _raise_secret_error(action: str, name: str, exc: BaseException) -> None:
    if not _is_unavailable_error(exc):
        logger.warning("Secure credential storage %s failed", action)
    # Backends may echo attempted credentials in their exception text. Never
    # publish that text, credential names, or the chained backend traceback.
    raise SecretStoreError(f"secure_storage_{action}_failed") from None


def _backend() -> Any:
    if _backend_override is not None:
        return _backend_override
    if _test_mode_active():
        raise SecretStoreError("keyring is unavailable in test mode")
    try:
        import keyring  # type: ignore
    except Exception as exc:  # pragma: no cover - exercised through fake backends
        raise SecretStoreError(f"keyring is unavailable: {exc}") from exc
    return keyring


def _account(name: str, *, namespace: str = "api_keys") -> str:
    cleaned = str(name or "").strip()
    if not cleaned:
        raise SecretStoreError("secret name is required")
    return f"{namespace}:{cleaned}"


def is_available() -> bool:
    """Return True when the configured backend can round-trip a probe secret."""
    if _docs_capture_active():
        if not _marketing_capture_secret_reads_authorized():
            return False
        try:
            _backend().get_password(
                SERVICE_NAME,
                _account("__row_bot_keyring_probe__", namespace="health"),
            )
            return True
        except Exception:
            return False
    probe = "__row_bot_keyring_probe__"
    try:
        set_secret(probe, "ok", namespace="health")
        ok = get_secret(probe, namespace="health") == "ok"
        delete_secret(probe, namespace="health")
        return ok
    except SecretStoreError:
        return False


def opens_without_asking() -> bool:
    """Whether secrets can be read and deleted now without the system asking the person to unlock anything. A keychain
    that is locked, missing, or of a kind that can't say without asking counts as no."""
    if _docs_capture_active():
        return False
    if _backend_override is not None:
        return True
    if _test_mode_active():
        return False
    if sys.platform == "win32":
        return True  # The Credential Manager opens with the person's Windows sign-in.
    try:
        import keyring  # type: ignore
        chosen = keyring.get_keyring()
        kinds = {type(backend).__module__.rpartition(".")[2] for backend in getattr(chosen, "backends", None) or [chosen]}
        if kinds == {"fail"}:  # A server without a keychain: its encrypted records.
            return persistent_server_store_configured()
        if kinds == {"macOS"}:
            return _mac_keychain_open()
        return bool(kinds) and kinds <= {"SecretService", "libsecret"} and _secret_service_open()
    except Exception:
        return False


def _mac_keychain_open() -> bool:
    import ctypes
    security = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")
    ask = security.SecKeychainGetStatus  # Of the default keychain; it never shows a prompt.
    ask.argtypes, ask.restype = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)], ctypes.c_int32
    status = ctypes.c_uint32()
    return ask(None, ctypes.byref(status)) == 0 and bool(status.value & 1)  # kSecUnlockStateStatus


def _secret_service_open() -> bool:
    import contextlib

    import secretstorage  # type: ignore
    with contextlib.closing(secretstorage.dbus_init()) as connection:
        return not secretstorage.Collection(connection).is_locked()  # The default one; never made or unlocked here.


def get_secret(name: str, *, namespace: str = "api_keys", service: str | None = None) -> str | None:
    """Return a stored secret, or None if it is unset/unavailable."""
    if _docs_capture_active() and not _marketing_capture_secret_reads_authorized():
        return None
    resolved_service = service or SERVICE_NAME
    account = _account(name, namespace=namespace)
    windows_configured, windows_stored = _read_windows_user_secret(resolved_service, account)
    if windows_configured and windows_stored:
        return windows_stored
    try:
        value = _backend().get_password(resolved_service, account)
    except Exception as exc:
        if _is_unavailable_error(exc):
            configured, stored = _read_persistent_server_secret(resolved_service, account)
            if configured:
                return stored
        _raise_secret_error("read", name, exc)
    if isinstance(value, str) and value:
        return value
    configured, stored = _read_persistent_server_secret(resolved_service, account)
    return stored if configured else None


def set_secret(name: str, value: str, *, namespace: str = "api_keys", service: str | None = None) -> str:
    """Persist a secret and return the secure storage backend used."""
    if _docs_capture_active():
        raise SecretStoreError("secure_storage_write_disabled_during_docs_capture")
    if value is None:
        delete_secret(name, namespace=namespace, service=service)
        return ""
    resolved_service = service or SERVICE_NAME
    account = _account(name, namespace=namespace)
    _note_sandbox_entry(resolved_service, name, namespace)
    try:
        _backend().set_password(resolved_service, account, str(value))
    except Exception as exc:
        if _is_unavailable_error(exc) and _write_persistent_server_secret(
            resolved_service,
            account,
            str(value),
        ):
            notify_change(namespace)
            return "encrypted_file"
        if _write_windows_user_secret(resolved_service, account, str(value)):
            # Seen once with a Credential Manager far from full: say why, so the next time shows the cause. Never the
            # secret, its name or the service; the namespace says only what kind of sign-in it was.
            code = _win32_error_code(exc)
            logger.warning("Windows' Credential Manager refused a %s secret (%s%s); it was saved encrypted in the data "
                           "folder instead", namespace, type(exc).__name__, f", Windows error {code}" if code else "")
            notify_change(namespace)
            return "encrypted_file"
        _raise_secret_error("write", name, exc)
    _delete_windows_user_secret(resolved_service, account)
    notify_change(namespace)
    return "keyring"


def _note_sandbox_entry(service: str, name: str, namespace: str) -> None:
    """In a sandbox's own process, the name of an entry it saves under its own service, before it is saved."""
    if os.environ.get("ROW_BOT_SANDBOX") != "1":
        return
    data_dir = _persistent_server_secret_directory().parent
    if service != service_name_for(data_dir):
        return
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        with open(data_dir / SANDBOX_ENTRIES, "a", encoding="utf-8", newline="\n") as ledger:
            ledger.write(json.dumps([namespace, str(name)]) + "\n")
    except OSError:
        logger.warning("A sandbox couldn't note a keychain entry it saves; it may stay after the sandbox is deleted")


def delete_secret(name: str, *, namespace: str = "api_keys", service: str | None = None) -> None:
    """Remove a secret from the OS keyring if it exists."""
    if _docs_capture_active():
        raise SecretStoreError("secure_storage_delete_disabled_during_docs_capture")
    resolved_service = service or SERVICE_NAME
    account = _account(name, namespace=namespace)
    try:
        _backend().delete_password(resolved_service, account)
    except Exception as exc:
        message = str(exc).lower()
        # Windows' Credential Manager says a missing entry only by the error's type (its text is the service name):
        # a secret kept in the encrypted file, because the Credential Manager was full, is deleted there.
        if (type(exc).__name__ == "PasswordDeleteError" or "not found" in message or "not exist" in message
                or "no such" in message):
            _delete_persistent_server_secret(resolved_service, account)
            _delete_windows_user_secret(resolved_service, account)
            notify_change(namespace)
            return
        if _is_unavailable_error(exc):
            server_deleted = _delete_persistent_server_secret(resolved_service, account)
            windows_deleted = _delete_windows_user_secret(resolved_service, account)
            if server_deleted or windows_deleted:
                notify_change(namespace)
                return
        _raise_secret_error("delete", name, exc)
    _delete_persistent_server_secret(resolved_service, account)
    _delete_windows_user_secret(resolved_service, account)
    notify_change(namespace)


def remove_secret(name: str, *, namespace: str = "api_keys", service: str | None = None) -> None:
    """Delete a secret the person asked to remove, and look that it is gone. A store that refuses, or can't be
    read afterwards, raises: nobody is told that a key is gone while it isn't."""
    delete_secret(name, namespace=namespace, service=service)
    if get_secret(name, namespace=namespace, service=service):
        raise SecretStoreError("secure_storage_delete_failed")


def fingerprint(value: str) -> str:
    """Return a display-safe fingerprint for a secret value."""
    text = str(value or "")
    if not text:
        return ""
    if len(text) <= 4:
        return "****"
    return f"****{text[-4:]}"


def _set_backend_for_tests(backend: Any | None) -> None:
    """Install a fake backend for focused tests."""
    global _backend_override
    _backend_override = backend


class MemoryBackend:
    """A keyring that lives only in this process's memory: nothing is written anywhere."""

    def __init__(self) -> None:
        self._values: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, account: str) -> str | None:
        return self._values.get((service, account))

    def set_password(self, service: str, account: str, value: str) -> None:
        self._values[(service, account)] = str(value)

    def delete_password(self, service: str, account: str) -> None:
        if (service, account) not in self._values:
            raise KeyError("not found")
        del self._values[(service, account)]


def use_memory_backend() -> MemoryBackend:
    """Keep this process's secrets in memory only, never in the OS credential store or a file.

    For an owned worker process with its own throwaway data folder (Learning's evaluation worker,
    L2c2): credentials it is handed live and die with it. Call before anything reads a secret."""
    backend = MemoryBackend()
    _set_backend_for_tests(backend)
    return backend
