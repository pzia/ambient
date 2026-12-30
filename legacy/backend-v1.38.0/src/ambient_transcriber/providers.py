from __future__ import annotations

import email.utils
import http.client
import json
import mimetypes
import os
import secrets
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import AppConfig, ProviderConfig


class ProviderError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        kind: str = "unknown",
        status_code: int | None = None,
        retry_after_seconds: float | None = None,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.status_code = status_code
        self.retry_after_seconds = retry_after_seconds

    @property
    def transient(self) -> bool:
        return self.kind in {"network", "server", "rate_limit", "quota_exhausted", "circuit_open"}


@dataclass(slots=True)
class CircuitSnapshot:
    state: str
    failures: int
    next_probe_in_seconds: float | None
    last_error: str | None
    last_success_at: str | None


def _parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = email.utils.parsedate_to_datetime(value)
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return None


def _request_json(
    url: str,
    *,
    api_key: str | None,
    method: str = "GET",
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = 60,
    opener: Any | None = None,
    response_headers_sink: Any | None = None,
) -> Any:
    request_headers = {"Accept": "application/json"}
    if api_key:
        request_headers["Authorization"] = f"Bearer {api_key}"
    if headers:
        request_headers.update(headers)
    request = urllib.request.Request(url, data=body, headers=request_headers, method=method)
    try:
        open_fn = opener.open if opener is not None else urllib.request.urlopen
        with open_fn(request, timeout=timeout) as response:
            raw = response.read()
            content_type = response.headers.get_content_type()
            if response_headers_sink is not None:
                response_headers_sink(dict(response.headers.items()))
    except urllib.error.HTTPError as exc:
        if response_headers_sink is not None:
            response_headers_sink(dict(exc.headers.items()))
        detail = exc.read().decode("utf-8", errors="replace")
        retry_after = _parse_retry_after(exc.headers.get("Retry-After"))
        if exc.code == 429:
            low = detail.lower()
            hard_markers = ("requests per day exceeded", "daily quota", "quota exceeded", "remaining: 0", "remaining\":0", "remaining\": 0")
            kind = "quota_exhausted" if any(marker in low for marker in hard_markers) else "rate_limit"
        elif exc.code in {500, 502, 503, 504}:
            kind = "server"
        elif exc.code in {401, 403}:
            kind = "auth"
        else:
            kind = "client"
        raise ProviderError(
            f"Provider HTTP {exc.code}: {detail[:1000]}",
            kind=kind,
            status_code=exc.code,
            retry_after_seconds=retry_after,
        ) from exc
    except urllib.error.URLError as exc:
        raise ProviderError(f"Provider inaccessible: {exc.reason}", kind="network") from exc
    except (http.client.RemoteDisconnected, ConnectionResetError, ConnectionAbortedError, BrokenPipeError) as exc:
        raise ProviderError(f"Provider inaccessible: {exc}", kind="network") from exc
    except TimeoutError as exc:
        raise ProviderError("Provider inaccessible: timeout", kind="network") from exc
    if content_type == "application/json" or raw.lstrip().startswith((b"{", b"[")):
        return json.loads(raw.decode("utf-8"))
    return raw.decode("utf-8", errors="replace")



class _KeepAliveHTTPMixin:
    """urllib transport that does not force ``Connection: close``.

    Python's ``urllib.request.AbstractHTTPHandler.do_open`` unconditionally
    rewrites the Connection header to ``close``. Some OpenAI-compatible
    embedded servers (notably OlliteRT) reject that header on long-running
    transcription requests. Keep the urllib routing/proxy/TLS behaviour while
    sending a normal HTTP/1.1 keep-alive request instead.
    """

    def do_open(self, http_class: Any, req: Any, **http_conn_args: Any) -> Any:
        host = req.host
        if not host:
            raise urllib.error.URLError("no host given")

        connection = http_class(host, timeout=req.timeout, **http_conn_args)
        connection.set_debuglevel(self._debuglevel)

        headers = dict(req.unredirected_hdrs)
        headers.update({key: value for key, value in req.headers.items() if key not in headers})
        headers["Connection"] = "keep-alive"
        headers = {name.title(): value for name, value in headers.items()}

        if req._tunnel_host:
            tunnel_headers: dict[str, str] = {}
            proxy_auth_header = "Proxy-Authorization"
            if proxy_auth_header in headers:
                tunnel_headers[proxy_auth_header] = headers[proxy_auth_header]
                del headers[proxy_auth_header]
            connection.set_tunnel(req._tunnel_host, headers=tunnel_headers)

        try:
            try:
                connection.request(
                    req.get_method(),
                    req.selector,
                    req.data,
                    headers,
                    encode_chunked=req.has_header("Transfer-encoding"),
                )
            except OSError as exc:
                raise urllib.error.URLError(exc) from exc
            response = connection.getresponse()
        except (OSError, http.client.HTTPException):
            connection.close()
            raise

        # HTTPResponse keeps its own buffered file object. Closing the
        # HTTPConnection socket reference here preserves urllib's one-request
        # lifecycle without advertising ``Connection: close`` to the server.
        if connection.sock:
            connection.sock.close()
            connection.sock = None

        response.url = req.get_full_url()
        response.msg = response.reason
        return response


class _KeepAliveHTTPHandler(_KeepAliveHTTPMixin, urllib.request.HTTPHandler):
    pass


class _KeepAliveHTTPSHandler(_KeepAliveHTTPMixin, urllib.request.HTTPSHandler):
    pass


def _keepalive_opener(proxy_handler: urllib.request.ProxyHandler | None = None) -> Any:
    handlers: list[Any] = []
    if proxy_handler is not None:
        handlers.append(proxy_handler)
    handlers.extend([_KeepAliveHTTPHandler(), _KeepAliveHTTPSHandler()])
    return urllib.request.build_opener(*handlers)


def _require_provider(cfg: ProviderConfig) -> tuple[str, str]:
    if cfg.type != "openai_compatible":
        raise ProviderError(f"Type de provider non supporté: {cfg.type}", kind="configuration")
    base_url = cfg.base_url.strip().rstrip("/")
    if not base_url:
        raise ProviderError("URL du provider absente dans la configuration", kind="configuration")
    key = cfg.api_key
    if not key:
        raise ProviderError(f"Variable d'environnement {cfg.api_key_env} absente", kind="configuration")
    return base_url, key


def _multipart(fields: dict[str, str], file_field: str, file_path: Path) -> tuple[bytes, str]:
    boundary = "----AmbientTranscriber" + secrets.token_hex(12)
    chunks: list[bytes] = []
    for name, value in fields.items():
        chunks.extend([
            f"--{boundary}\r\n".encode(),
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode(),
            value.encode("utf-8"), b"\r\n",
        ])
    mime = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
    chunks.extend([
        f"--{boundary}\r\n".encode(),
        f'Content-Disposition: form-data; name="{file_field}"; filename="{file_path.name}"\r\n'.encode(),
        f"Content-Type: {mime}\r\n\r\n".encode(), file_path.read_bytes(), b"\r\n",
        f"--{boundary}--\r\n".encode(),
    ])
    return b"".join(chunks), boundary


class OpenAICompatibleClient:
    def __init__(self, cfg: ProviderConfig, *, quota_reporter: Any | None = None) -> None:
        self.cfg = cfg
        self._quota_reporter = quota_reporter
        self._route = "system"
        self._route_until = 0.0

    def _proxy_url(self) -> str | None:
        return os.environ.get(self.cfg.proxy_url_env) if self.cfg.proxy_url_env else None

    def _opener(self, route: str):
        if route == "direct":
            return _keepalive_opener(urllib.request.ProxyHandler({}))
        if route == "proxy":
            proxy = self._proxy_url()
            if not proxy:
                raise ProviderError(f"Variable d'environnement {self.cfg.proxy_url_env} absente", kind="configuration")
            return _keepalive_opener(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
        return _keepalive_opener()

    def _routes(self) -> list[str]:
        mode = str(self.cfg.proxy_mode or "system").lower()
        if mode not in {"system", "direct", "proxy", "auto"}:
            raise ProviderError(f"proxy_mode invalide: {mode}", kind="configuration")
        if mode != "auto":
            return [mode]
        now = time.monotonic()
        preferred = self._route if self._route in {"proxy", "direct"} and now < self._route_until else ("proxy" if self._proxy_url() else "direct")
        routes = [preferred]
        if preferred == "proxy" and self.cfg.allow_direct_fallback:
            routes.append("direct")
        return routes

    def _request(self, url: str, **kwargs: Any) -> Any:
        quota_service = kwargs.pop("quota_service", None)
        def header_sink(headers: dict[str,str]) -> None:
            if self._quota_reporter is not None and quota_service:
                try: self._quota_reporter(str(quota_service), headers)
                except Exception: pass
        kwargs["response_headers_sink"] = header_sink
        last: ProviderError | None = None
        for i, route in enumerate(self._routes()):
            try:
                result = _request_json(url, opener=self._opener(route), **kwargs)
                if str(self.cfg.proxy_mode).lower() == "auto":
                    self._route = route
                    self._route_until = time.monotonic() + max(1, int(self.cfg.route_cache_seconds))
                return result
            except ProviderError as exc:
                last = exc
                # Direct fallback is permitted only when the proxy transport itself failed.
                if not (route == "proxy" and exc.kind == "network" and i + 1 < len(self._routes())):
                    raise
        assert last is not None
        raise last

    def network_route_snapshot(self) -> dict[str, Any]:
        mode = str(self.cfg.proxy_mode or "system").lower()
        return {"mode": mode, "active_route": self._route if mode == "auto" else mode,
                "proxy_configured": bool(self._proxy_url()),
                "cache_remaining_seconds": max(0, round(self._route_until-time.monotonic(),1)) if mode == "auto" else None}

    def list_models(self) -> Any:
        base_url, key = _require_provider(self.cfg)
        return self._request(
            base_url + "/v1/models",
            api_key=key,
            timeout=min(self.cfg.timeout_seconds, 60),
        )

    def probe(self) -> Any:
        base_url, key = _require_provider(self.cfg)
        path = self.cfg.health_path or "/v1/models"
        if not path.startswith("/"):
            path = "/" + path
        return self._request(
            base_url + path,
            api_key=key,
            timeout=min(self.cfg.timeout_seconds, 30),
        )

    def transcribe(
        self,
        audio_path: Path,
        *,
        model: str,
        language: str,
        response_format: str,
    ) -> Any:
        if not audio_path.is_file():
            raise FileNotFoundError(audio_path)
        if audio_path.suffix.lower() not in {".wav", ".mp3"}:
            raise ProviderError("Le client STT envoie des fichiers WAV ou MP3 normalisés", kind="client")
        if not model.strip():
            raise ProviderError("Modèle STT absent dans la configuration", kind="configuration")
        base_url, key = _require_provider(self.cfg)
        fields = {
            "model": model,
            "language": language,
            "response_format": response_format,
            "temperature": "0",
        }
        body, boundary = _multipart(fields, "file", audio_path)
        return self._request(
            base_url + "/v1/audio/transcriptions",
            api_key=key,
            method="POST",
            body=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            timeout=self.cfg.timeout_seconds,
            quota_service="stt",
        )

    def chat_completion(
        self,
        *,
        model: str,
        messages: list[dict[str, str]],
        temperature: float = 0.0,
        max_completion_tokens: int = 2500,
        response_format: dict[str, Any] | None = None,
    ) -> Any:
        if not model.strip():
            raise ProviderError("Modèle texte absent dans la configuration", kind="configuration")
        base_url, key = _require_provider(self.cfg)
        request_payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_completion_tokens": max_completion_tokens,
            "stream": False,
        }
        if response_format is not None:
            request_payload["response_format"] = response_format
        payload = json.dumps(request_payload, ensure_ascii=False).encode("utf-8")
        return self._request(
            base_url + "/v1/chat/completions",
            api_key=key,
            method="POST",
            body=payload,
            headers={"Content-Type": "application/json"},
            timeout=self.cfg.timeout_seconds,
            quota_service="llm",
        )


def provider_client(cfg: AppConfig, provider_name: str) -> OpenAICompatibleClient:
    from .provider_quotas import persist_quota_headers
    return OpenAICompatibleClient(cfg.provider(provider_name), quota_reporter=lambda service,headers: persist_quota_headers(cfg,provider_name,service,headers))


def list_models(cfg: AppConfig, provider_name: str) -> Any:
    return provider_client(cfg, provider_name).list_models()


def _models_of_type(payload: Any, model_type: str) -> list[dict[str, Any]]:
    entries = payload.get("data", []) if isinstance(payload, dict) else payload
    if not isinstance(entries, list):
        return []
    return [item for item in entries if isinstance(item, dict) and str(item.get("type", "")) == model_type]


def find_asr_models(payload: Any) -> list[dict[str, Any]]:
    typed = _models_of_type(payload, "automatic-speech-recognition")
    if typed:
        return typed
    entries = payload.get("data", []) if isinstance(payload, dict) else payload
    if not isinstance(entries, list):
        return []
    found = []
    for item in entries:
        if not isinstance(item, dict):
            continue
        haystack = json.dumps(item, ensure_ascii=False).lower()
        if "whisper" in haystack or "speech" in haystack:
            found.append(item)
    return found


def find_text_models(payload: Any) -> list[dict[str, Any]]:
    return _models_of_type(payload, "text-generation")


def chat_text(payload: Any) -> str:
    if not isinstance(payload, dict):
        raise ProviderError("Réponse chat inattendue", kind="client")
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        raise ProviderError("Réponse chat sans choices", kind="client")
    message = choices[0].get("message") if isinstance(choices[0], dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str):
        raise ProviderError("Réponse chat sans contenu texte", kind="client")
    return content


def chat_finish_reason(payload: Any) -> str | None:
    if not isinstance(payload, dict):
        return None
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return None
    value = choices[0].get("finish_reason")
    return str(value) if value is not None else None


class ProviderManager:
    """Circuit breaker partagé entre workers pour un provider.

    Le premier appel métier est tenté directement. Après suffisamment d'échecs
    transitoires, le circuit s'ouvre. Pendant l'ouverture, aucun chunk métier
    n'est envoyé. À l'expiration du cooldown, une seule sonde légère est faite
    sur health_path avant de rouvrir le flux métier.
    """

    def __init__(self, cfg: AppConfig, provider_name: str) -> None:
        self.app_cfg = cfg
        self.provider_name = provider_name
        self.provider_cfg = cfg.provider(provider_name)
        self.client = provider_client(cfg, provider_name)
        self._lock = threading.Lock()
        self._probe_lock = threading.Lock()
        self._state = "closed"
        self._failures = 0
        self._next_probe_monotonic = 0.0
        self._cooldown = max(1.0, float(self.provider_cfg.cooldown_seconds))
        self._last_error: str | None = None
        self._last_success_at: str | None = None

    def _now_iso(self) -> str:
        return datetime.now().astimezone().isoformat(timespec="seconds")

    def _quota_reset_iso(self) -> str:
        # Sans Retry-After explicite, un quota journalier est protégé jusqu'au
        # prochain minuit local + 5 minutes. `stt-resume --force-provider` peut
        # lever manuellement ce bloc avant cette échéance.
        from datetime import timedelta
        now = datetime.now().astimezone()
        tomorrow = (now + timedelta(days=1)).date()
        reset = datetime.combine(tomorrow, datetime.min.time(), tzinfo=now.tzinfo) + timedelta(minutes=5)
        return reset.isoformat(timespec="seconds")

    def _persistent_block(self) -> dict[str, Any] | None:
        from .storage import get_provider_block
        return get_provider_block(self.app_cfg.storage.database_path, self.provider_name)

    def _open(self, error: ProviderError) -> None:
        if error.kind == "quota_exhausted":
            from .storage import set_provider_block
            blocked_until = self._quota_reset_iso()
            set_provider_block(
                self.app_cfg.storage.database_path, self.provider_name, kind="quota_exhausted",
                reason=str(error), blocked_until=blocked_until,
                detail={"status_code": error.status_code, "retry_after_seconds": error.retry_after_seconds},
            )
            with self._lock:
                self._last_error = str(error)
                self._state = "quota_exhausted"
                self._failures += 1
                self._next_probe_monotonic = float("inf")
            return
        with self._lock:
            self._last_error = str(error)
            if error.kind in {"auth", "configuration"}:
                self._state = "blocked"
                delay = max(self._cooldown, 60.0)
            else:
                self._failures += 1
                # Un rate-limit explicite doit suspendre immédiatement les appels
                # métier; pour les erreurs réseau/5xx, le seuil absorbe un incident isolé.
                if error.kind != "rate_limit" and self._failures < max(1, self.provider_cfg.failure_threshold):
                    return
                self._state = "open"
                delay = error.retry_after_seconds or self._cooldown
                self._cooldown = min(
                    max(self._cooldown, delay) * 2,
                    max(self._cooldown, float(self.provider_cfg.max_cooldown_seconds)),
                )
            self._next_probe_monotonic = time.monotonic() + delay

    def _success(self) -> None:
        with self._lock:
            self._state = "closed"
            self._failures = 0
            self._next_probe_monotonic = 0.0
            self._cooldown = max(1.0, float(self.provider_cfg.cooldown_seconds))
            self._last_error = None
            self._last_success_at = self._now_iso()

    def ready(self) -> bool:
        block = self._persistent_block()
        if block:
            with self._lock:
                self._state = str(block.get("kind") or "blocked")
                self._last_error = str(block.get("reason") or "provider blocked")
                self._next_probe_monotonic = float("inf")
            return False
        with self._lock:
            if self._state == "quota_exhausted":
                self._state = "closed"
                self._next_probe_monotonic = 0.0
            state = self._state
            next_probe = self._next_probe_monotonic
        if state == "closed":
            return True
        if time.monotonic() < next_probe:
            return False
        if not self._probe_lock.acquire(blocking=False):
            return False
        try:
            with self._lock:
                if self._state == "closed":
                    return True
                if time.monotonic() < self._next_probe_monotonic:
                    return False
                self._state = "probing"
            try:
                self.client.probe()
            except ProviderError as exc:
                self._open(exc)
                return False
            self._success()
            return True
        finally:
            self._probe_lock.release()

    def transcribe(self, audio_path: Path, *, model: str, language: str, response_format: str) -> Any:
        if not self.ready():
            raise ProviderError("Circuit provider ouvert; requête différée", kind="circuit_open")
        try:
            payload = self.client.transcribe(
                audio_path,
                model=model,
                language=language,
                response_format=response_format,
            )
        except ProviderError as exc:
            if exc.kind in {"network", "server", "rate_limit", "quota_exhausted", "auth", "configuration"}:
                self._open(exc)
            raise
        self._success()
        return payload

    def snapshot(self) -> dict[str, Any]:
        block = self._persistent_block()
        with self._lock:
            remaining = None
            if self._state != "closed" and self._next_probe_monotonic != float("inf"):
                remaining = max(0.0, self._next_probe_monotonic - time.monotonic())
            snap = CircuitSnapshot(
                state=self._state,
                failures=self._failures,
                next_probe_in_seconds=round(remaining, 1) if remaining is not None else None,
                last_error=self._last_error,
                last_success_at=self._last_success_at,
            )
        return {
            "name": self.provider_name,
            "type": self.provider_cfg.type,
            "base_url_configured": bool(self.provider_cfg.base_url.strip()),
            "credentials_present": bool(self.provider_cfg.api_key),
            "state": snap.state,
            "failures": snap.failures,
            "next_probe_in_seconds": snap.next_probe_in_seconds,
            "last_error": snap.last_error,
            "last_success_at": snap.last_success_at,
            "blocked_until": block.get("blocked_until") if block else None,
            "block_kind": block.get("kind") if block else None,
            "network_route": self.client.network_route_snapshot(),
        }
