"""
EMT Translator - Standart Kütüphane Tabanlı Thread-Safe HTTP/HTTPS Keep-Alive Bağlantı Havuzu
Her API çağrısında ve web kazıma işleminde tekrar tekrar TCP + TLS el sıkışması (handshake)
yapılmasını önler; mevcut açık TLS soketlerini yeniden kullanarak gecikmeyi düşürür.
"""

import http.client
import json
import select
import threading
import time
import urllib.parse
from typing import Dict, List, Optional, Tuple

from .tls import create_verified_context

_POOL_LOCK = threading.Lock()
_CONN_POOL: Dict[Tuple[str, int], List[http.client.HTTPSConnection]] = {}
_CONN_RELEASED_AT: Dict[int, float] = {}
_MAX_CONNS_PER_HOST = 4
_MAX_IDLE_SECONDS = 30.0


def _is_idle_socket_usable(conn: http.client.HTTPSConnection) -> bool:
    sock = conn.sock
    if sock is None:
        return False
    try:
        fileno = sock.fileno()
        if not isinstance(fileno, int):
            return True
        if fileno < 0:
            return False
        if hasattr(select, "poll"):
            poller = select.poll()
            poller.register(fileno, select.POLLIN | select.POLLERR | select.POLLHUP)
            return not poller.poll(0)
        readable, _, errored = select.select([sock], [], [sock], 0.0)
        return not readable and not errored
    except (OSError, ValueError, TypeError):
        return False


def _acquire_conn(host: str, port: int, timeout: float) -> http.client.HTTPSConnection:
    key = (host, port)
    now = time.monotonic()
    stale: List[http.client.HTTPSConnection] = []
    chosen: Optional[http.client.HTTPSConnection] = None
    with _POOL_LOCK:
        bucket = _CONN_POOL.get(key)
        while bucket:
            conn = bucket.pop()
            released_at = _CONN_RELEASED_AT.pop(id(conn), None)
            if (
                conn.sock is None
                or (released_at is not None and (now - released_at) > _MAX_IDLE_SECONDS)
                or not _is_idle_socket_usable(conn)
            ):
                stale.append(conn)
                continue
            chosen = conn
            break
    for old in stale:
        try:
            old.close()
        except Exception:
            pass
    if chosen is not None:
        chosen.timeout = timeout
        if chosen.sock is not None:
            chosen.sock.settimeout(timeout)
        return chosen
    return http.client.HTTPSConnection(
        host,
        port,
        timeout=timeout,
        context=create_verified_context(),
    )


def close_all():
    """Havuzdaki tüm boşta bekleyen HTTP/HTTPS bağlantılarını kapatır."""
    conns: List[http.client.HTTPSConnection] = []
    with _POOL_LOCK:
        for bucket in _CONN_POOL.values():
            conns.extend(bucket)
        _CONN_POOL.clear()
        _CONN_RELEASED_AT.clear()
    for conn in conns:
        try:
            conn.close()
        except Exception:
            pass


def _release_conn(host: str, port: int, conn: http.client.HTTPSConnection):
    if conn.sock is None:
        return
    key = (host, port)
    now = time.monotonic()
    with _POOL_LOCK:
        bucket = _CONN_POOL.setdefault(key, [])
        if len(bucket) < _MAX_CONNS_PER_HOST:
            bucket.append(conn)
            _CONN_RELEASED_AT[id(conn)] = now
            return
    try:
        conn.close()
    except Exception:
        pass


def pooled_request_bytes(
    method: str,
    url: str,
    headers: Dict[str, str],
    body: Optional[bytes] = None,
    timeout: float = 30.0,
    max_bytes: int = 8 * 1024 * 1024,
) -> Tuple[int, Dict[str, str], bytes]:
    """Keep-Alive destekli hızlı HTTPS isteği gönderir; soket koptuysa otomatik yeniler."""
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Geçerli bir HTTPS URL gerekli")
    if max_bytes < 0:
        raise ValueError("max_bytes negatif olamaz")
    host = parsed.hostname or ""
    port = parsed.port or 443
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"

    req_headers = dict(headers)
    req_headers.setdefault("Connection", "keep-alive")
    if body is not None:
        req_headers["Content-Length"] = str(len(body))

    # POST may already have been processed when reading the response fails.
    attempts = 2 if method.upper() in {"GET", "HEAD", "OPTIONS"} else 1
    for attempt in range(attempts):
        conn = _acquire_conn(host, port, timeout)
        try:
            conn.request(method, path, body=body, headers=req_headers)
            resp = conn.getresponse()
            status = resp.status
            resp_headers = {k.lower(): v for k, v in resp.getheaders()}
            data = resp.read(max_bytes + 1)
            if len(data) > max_bytes:
                conn.close()
                raise OverflowError(f"Yanıt boyutu sınırı aşıldı: {url}")

            conn_hdr = resp_headers.get("connection", "").lower()
            if "close" in conn_hdr or resp.will_close:
                conn.close()
            else:
                _release_conn(host, port, conn)
            return status, resp_headers, data
        except OverflowError:
            raise
        except Exception:
            try:
                conn.close()
            except Exception:
                pass
            if attempt == attempts - 1:
                raise
        except BaseException:
            try:
                conn.close()
            except Exception:
                pass
            raise
    raise RuntimeError(f"İstek başarısız: {url}")
