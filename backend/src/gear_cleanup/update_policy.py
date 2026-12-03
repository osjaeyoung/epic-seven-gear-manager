"""Windows update policy for the equipment cleanup tool.

Set GEAR_CLEANUP_UPDATE_POLICY_URL to an owner-controlled HTTPS JSON endpoint.
HTTP is accepted only for loopback development servers. A local JSON path is
also accepted for development, and is explicitly NOT reported as remote.
There is no built-in external endpoint and no automatic download/install.

Example policy JSON (replace the example URL before use)::

    {"minimum_version": "0.1.0", "latest_version": "0.2.0",
     "download_url": "https://YOUR-OWN-DOMAIN.example/gear-cleanup/releases",
     "message": "새 버전에서 장비 인식이 개선되었습니다."}

Changing a valid minimum version above VERSION blocks start through state
``required``. A cached required policy remains required if refreshing fails.
"""
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import ipaddress
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener
from .runtime_paths import ASSET_ROOT, DATA_ROOT, PUBLIC


VERSION = "0.1.1"
POLICY_ENV = "GEAR_CLEANUP_UPDATE_POLICY_URL"
MAX_POLICY_BYTES = 64 * 1024
FETCH_TIMEOUT_SECONDS = 3
EXAMPLE_POLICY = {
    "minimum_version": "0.1.0", "latest_version": "0.2.0",
    "download_url": "https://YOUR-OWN-DOMAIN.example/gear-cleanup/releases",
    "message": "새 버전에서 장비 인식이 개선되었습니다.",
}


def _version(value):
    if not isinstance(value, str) or not re.fullmatch(r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)", value):
        raise ValueError("Expected a numeric major.minor.patch version")
    parts = tuple(int(part) for part in value.split("."))
    if any(part > 999999 for part in parts):
        raise ValueError("Version component is too large")
    return parts


def _https_url(value):
    if not isinstance(value, str) or any(ord(c) < 33 for c in value):
        return False
    try:
        parsed = urlparse(value)
        return (parsed.scheme == "https" and bool(parsed.hostname)
                and parsed.username is None and parsed.password is None
                and parsed.port != 0)
    except ValueError:
        return False


def _validate_http_url(value):
    if _https_url(value):
        return value
    if not isinstance(value, str) or any(ord(c) < 33 for c in value):
        raise ValueError("Invalid policy URL")
    try:
        parsed = urlparse(value)
        hostname = parsed.hostname
        if parsed.scheme != "http" or not hostname or parsed.username or parsed.password or parsed.port == 0:
            raise ValueError("Policy requires HTTPS or loopback HTTP")
        loopback = hostname.lower() == "localhost"
        if not loopback:
            try:
                loopback = ipaddress.ip_address(hostname).is_loopback
            except ValueError:
                pass
        if not loopback:
            raise ValueError("Plain HTTP is permitted only for a loopback address")
    except ValueError as exc:
        raise ValueError("Policy requires HTTPS or loopback HTTP") from exc
    return value


class _SafeRedirects(HTTPRedirectHandler):
    max_redirections = 3

    def redirect_request(self, request, fp, code, message, headers, new_url):
        _validate_http_url(new_url)
        return super().redirect_request(request, fp, code, message, headers, new_url)


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate policy JSON key")
        result[key] = value
    return result


def _decode(content):
    if len(content) > MAX_POLICY_BYTES:
        raise ValueError("Policy exceeds 64 KiB")
    document = json.loads(content.decode("utf-8-sig"), object_pairs_hook=_unique_keys)
    if not isinstance(document, dict):
        raise ValueError("Policy must be a JSON object")
    return document


def _validate_policy(document, current_version):
    if not isinstance(document, dict):
        raise ValueError("Invalid policy object")
    minimum = document.get("minimum_version")
    latest = document.get("latest_version")
    minimum_tuple, latest_tuple = _version(minimum), _version(latest)
    if latest_tuple < minimum_tuple:
        raise ValueError("latest_version cannot be below minimum_version")
    download = document.get("download_url", "")
    if download and not _https_url(download):
        raise ValueError("download_url must be an HTTPS URL without credentials")
    if latest_tuple > _version(current_version) and not _https_url(download):
        raise ValueError("An available update requires a valid HTTPS download_url")
    message = document.get("message", "")
    if not isinstance(message, str) or len(message) > 2000:
        raise ValueError("Invalid update message")
    return {"minimum_version": minimum, "latest_version": latest,
            "download_url": download, "message": message}


def _default_cache_path():
    if PUBLIC:
        return DATA_ROOT / "config" / "gear-update-cache.json"
    base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    return base / "EABGearCleanup" / "update-policy-cache.json"


def _locator(value):
    value = str(value).strip()
    if value.lower().startswith(("https://", "http://")):
        _validate_http_url(value)
        return value, "https" if value.lower().startswith("https://") else "loopback_http"
    if "://" in value:
        raise ValueError("Unsupported policy URI scheme")
    path = Path(value).expanduser().resolve()
    return str(path), "local_file"


def _fetch(locator, transport):
    if transport == "local_file":
        with Path(locator).open("rb") as stream:
            return _decode(stream.read(MAX_POLICY_BYTES + 1))
    request = Request(locator, headers={"User-Agent": "GearCleanup/" + VERSION,
                                       "Accept": "application/json"})
    with build_opener(_SafeRedirects()).open(request, timeout=FETCH_TIMEOUT_SECONDS) as response:
        # The redirect handler checks each hop; check the final URL as well.
        _validate_http_url(response.geturl())
        return _decode(response.read(MAX_POLICY_BYTES + 1))


def _read_cache(path, current_version, locator_hash=None):
    try:
        with path.open("rb") as stream:
            cached = _decode(stream.read(MAX_POLICY_BYTES + 1))
        if cached.get("schema_version") != 1:
            return None
        if locator_hash is not None and cached.get("locator_sha256") != locator_hash:
            return None
        cached["policy"] = _validate_policy(cached.get("policy"), current_version)
        return cached
    except (OSError, ValueError, TypeError, UnicodeError):
        return None


def _write_cache(path, policy, locator_hash, transport):
    path.parent.mkdir(parents=True, exist_ok=True)
    content = {"schema_version": 1, "locator_sha256": locator_hash,
               "transport": transport, "policy": policy,
               "fetched_at": datetime.now(timezone.utc).isoformat()}
    temp_name = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix="update-policy-", suffix=".tmp", delete=False) as stream:
            temp_name = stream.name
            json.dump(content, stream, ensure_ascii=False, indent=2)
        os.replace(temp_name, path)
    finally:
        if temp_name is not None and Path(temp_name).exists():
            Path(temp_name).unlink()


def _result(policy, *, current_version, source, configured, transport, reason):
    current = _version(current_version)
    if current < _version(policy["minimum_version"]):
        state = "required"
        fallback_message = "필수 업데이트가 필요합니다. 새 버전을 설치한 뒤 실행해 주세요."
    elif current < _version(policy["latest_version"]):
        state = "recommended"
        fallback_message = "새 버전을 사용할 수 있습니다. 현재 버전으로도 실행할 수 있습니다."
    else:
        state = "current"
        fallback_message = "현재 버전으로 실행할 수 있습니다."
    result = {**policy, "state": state, "current_version": current_version,
              "message": policy["message"] or fallback_message,
              "source": source, "configured": configured, "transport": transport,
              "remote_operational": source == "remote", "reason": reason,
              "start_allowed": state != "required"}
    return result


def check_policy(config_url=None, cache_path=None, *, current_version=VERSION):
    """Return a policy decision; required means the caller MUST block start.

    Call on startup, every five minutes, and again before starting a run.
    No URL configured means a clearly labelled development default, unless a
    valid prior cache exists. Refresh failure cannot erase a cached minimum.
    Cache records for a different configured endpoint are not silently used.
    """
    _version(current_version)
    path = Path(cache_path) if cache_path is not None else _default_cache_path()
    configured_value = (os.environ.get(POLICY_ENV, os.environ.get("EAB_GEAR_UPDATE_POLICY_URL", ""))
                        if config_url is None else str(config_url))
    if PUBLIC and config_url is None and not configured_value.strip():
        try:
            configured_value = (ASSET_ROOT / "runtime" / "policy-url.txt").read_text(encoding="utf-8-sig").strip()
        except FileNotFoundError:
            pass
    configured = bool(configured_value.strip())
    locator_hash, transport, refresh_error = None, "none", None
    if configured:
        try:
            locator, transport = _locator(configured_value)
            locator_hash = sha256(locator.encode("utf-8")).hexdigest()
            policy = _validate_policy(_fetch(locator, transport), current_version)
            result = _result(policy, current_version=current_version,
                             source="development_default" if transport == "local_file" else "remote",
                             configured=True, transport=transport,
                             reason="local_policy_loaded" if transport == "local_file" else "remote_policy_loaded")
            try:
                _write_cache(path, policy, locator_hash, transport)
            except OSError as exc:
                result["cache_warning"] = type(exc).__name__
            return result
        except (OSError, ValueError, TypeError, UnicodeError) as exc:
            refresh_error = type(exc).__name__
    cached = _read_cache(path, current_version, locator_hash)
    if cached is not None:
        result = _result(cached["policy"], current_version=current_version,
                         source="cache", configured=configured,
                         transport=cached.get("transport", "unknown"),
                         reason="refresh_failed_using_cache" if configured else "not_configured_using_cache")
    else:
        policy = {"minimum_version": current_version, "latest_version": current_version,
                  "download_url": "", "message": "개발 실행 모드입니다. 원격 업데이트 정책은 아직 확인되지 않았습니다."}
        result = _result(policy, current_version=current_version, source="development_default",
                         configured=configured, transport=transport,
                         reason="refresh_failed_no_cache" if configured else "not_configured")
    if refresh_error:
        result["refresh_error"] = refresh_error
    return result
