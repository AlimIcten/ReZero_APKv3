"""Re:Zero Wiki (MediaWiki API) Arc-to-Light-Novel illustration discovery and local index."""

from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import threading
import time
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from .config import _atomic_write_json, _settings_write_lock
from .http_pool import pooled_request_bytes
from .tls import create_verified_context

WIKI_API_BASE = "https://rezero.fandom.com/api.php"
INDEX_FILENAME = "illustrations_index.json"
INDEX_SCHEMA_VERSION = 3
DEFAULT_INDEX_TTL_SECONDS = 7 * 24 * 3600
THUMB_MAX_WIDTH = 280
FULL_MAX_WIDTH = 1400
_USER_AGENT = "EMT-Translator/1.0 (+https://rezero.fandom.com)"

# Verified baseline mapping from Web Novel Arc -> Light Novel volumes.
# Dynamic Wiki discovery merges new volumes (e.g. Arc 10+) on top of this map.
DEFAULT_ARC_VOLUMES: Dict[int, Tuple[int, ...]] = {
    1: (1,),
    2: (2, 3),
    3: (4, 5, 6, 7, 8, 9),
    4: (10, 11, 12, 13, 14, 15),
    5: (16, 17, 18, 19, 20),
    6: (21, 22, 23, 24, 25),
    7: (26, 27, 28, 29, 30, 31, 32, 33),
    8: (34, 35, 36, 37, 38),
    9: (39, 40, 41, 42, 43),
    10: (44, 45, 46),
}

_VOLUME_LINK_RE = re.compile(
    r"^Re:Zero\s+Light\s+Novel\s+Volume\s+(\d+)$",
    re.IGNORECASE,
)
_ARC_PAGE_RE = re.compile(r"^Arc\s+(\d+)$", re.IGNORECASE)

_IMAGE_EXT_RE = re.compile(r"\.(png|jpe?g|webp)$", re.IGNORECASE)
_EXCLUDED_NAME_RE = re.compile(
    r"(?:^|[\s_\-])("
    r"wiki|fandom|icon|logo|favicon|site|banner|navbox|placeholder|stub|spoiler|"
    r"arrow|button|badge|emblem|flag|rating|star|social|twitter|discord|reddit|"
    r"youtube|facebook|instagram|discord|patreon|kofi"
    r")(?:[\s_\-\.]|$)",
    re.IGNORECASE,
)
_COVER_RE = re.compile(r"(?:^|[\s_\-])(cover|jacket)(?:[\s_\-\.\d]|$)", re.IGNORECASE)
_COLOR_RE = re.compile(
    r"(?:^|[\s_\-])(colou?r(?:ed)?|opening|frontispiece|insert|foldout|poster|character[\s_\-]?sheet)(?:[\s_\-\.\d]|$)",
    re.IGNORECASE,
)
_NUMBER_TOKEN_RE = re.compile(r"(\d+)")
_WIKIA_REVISION_RE = re.compile(r"(/revision/latest)(?:/scale-to-width-down/\d+)?", re.IGNORECASE)


@dataclass(frozen=True)
class IllustrationItem:
    volume: int
    filename: str
    title: str
    kind: str  # 'cover' | 'color' | 'illustration'
    thumb_url: str
    full_url: str
    width: int = 0
    height: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "volume": int(self.volume),
            "filename": self.filename,
            "title": self.title,
            "kind": self.kind,
            "thumb_url": self.thumb_url,
            "full_url": self.full_url,
            "width": int(self.width),
            "height": int(self.height),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> Optional["IllustrationItem"]:
        if not isinstance(data, dict):
            return None
        try:
            volume = int(data["volume"])
            filename = str(data["filename"]).strip()
            thumb_url = str(data["thumb_url"]).strip()
            full_url = str(data["full_url"]).strip()
        except (KeyError, TypeError, ValueError):
            return None
        if not filename or not _is_valid_gallery_url(thumb_url) or not _is_valid_gallery_url(full_url):
            return None
        kind = str(data.get("kind") or "illustration")
        if kind not in ("cover", "color", "illustration"):
            kind = "illustration"
        title = str(data.get("title") or "").strip() or _format_display_title(volume, filename, kind)
        return cls(
            volume=volume,
            filename=filename,
            title=title,
            kind=kind,
            thumb_url=thumb_url,
            full_url=full_url,
            width=max(0, int(data.get("width") or 0)),
            height=max(0, int(data.get("height") or 0)),
        )


@dataclass
class ArcIllustrationCatalog:
    arc: int
    volumes: List[int] = field(default_factory=list)
    items: List[IllustrationItem] = field(default_factory=list)
    fetched_at: float = 0.0
    from_cache: bool = False


def build_fandom_image_url(raw_url: str, *, max_width: int) -> str:
    """Normalize a Fandom image URL to a Kivy/SDL2-friendly JPEG at the requested width."""
    url = str(raw_url or "").strip()
    if not url:
        return ""
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https"):
        return ""
    path = parsed.path
    query_pairs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
    query = dict(query_pairs)
    host = (parsed.hostname or "").lower()
    if "wikia.nocookie.net" in host or "fandom.com" in host:
        if _WIKIA_REVISION_RE.search(path):
            path = _WIKIA_REVISION_RE.sub(
                rf"\1/scale-to-width-down/{int(max_width)}", path, count=1
            )
        else:
            path = path.rstrip("/") + f"/revision/latest/scale-to-width-down/{int(max_width)}"
        # Fandom Thumblr serves WebP by default (even with format=jpg); format=original preserves PNG/JPEG.
        query["format"] = "original"
    rebuilt_query = urllib.parse.urlencode(query)
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, path, rebuilt_query, ""))


def is_illustration_filename(filename: str) -> bool:
    """Filter out Wiki chrome/template icons and non-image files."""
    clean = str(filename or "").strip()
    if clean.lower().startswith("file:"):
        clean = clean[5:]
    if not clean or not _IMAGE_EXT_RE.search(clean):
        return False
    if _EXCLUDED_NAME_RE.search(clean):
        return False
    return True


def classify_illustration_kind(filename: str, volume: int) -> str:
    stem = Path(filename).stem
    if _COVER_RE.search(stem):
        return "cover"
    # Bare "Volume_26.png" or "ReZero_Volume_26.jpg" is typically the main volume cover.
    normalized = re.sub(r"[^a-z0-9]+", "_", stem.lower()).strip("_")
    if normalized in (
        f"volume_{volume}",
        f"vol_{volume}",
        f"rezero_volume_{volume}",
        f"re_zero_volume_{volume}",
        f"light_novel_volume_{volume}",
    ):
        return "cover"
    if _COLOR_RE.search(stem):
        return "color"
    return "illustration"


def _natural_sort_key(text: str) -> Tuple[Any, ...]:
    parts = _NUMBER_TOKEN_RE.split(text.lower())
    return tuple(int(p) if p.isdigit() else p for p in parts)


def _kind_rank(kind: str) -> int:
    return {"cover": 0, "color": 1, "illustration": 2}.get(kind, 3)


def _format_display_title(volume: int, filename: str, kind: str, index_in_vol: Optional[int] = None) -> str:
    if kind == "cover":
        return f"Cilt {volume} · Kapak"
    if kind == "color":
        suffix = f" #{index_in_vol}" if index_in_vol is not None else ""
        return f"Cilt {volume} · Renkli{suffix}"
    suffix = f" #{index_in_vol}" if index_in_vol is not None else ""
    return f"Cilt {volume} · Çizim{suffix}"


def validate_gallery_url(url: str) -> str:
    """Validate that a gallery/Wiki URL uses HTTPS and an allowlisted Fandom host."""
    raw = str(url or "").strip()
    parsed = urllib.parse.urlsplit(raw)
    host = (parsed.hostname or "").lower()
    allowed = (
        host == "rezero.fandom.com"
        or host == "wikia.nocookie.net"
        or host.endswith(".wikia.nocookie.net")
        or host.endswith(".fandom.com")
    )
    if (
        parsed.scheme != "https"
        or not allowed
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port not in (None, 443)
    ):
        raise ValueError(f"İzin verilmeyen galeri URL'si: {raw}")
    return raw


def _is_valid_gallery_url(url: str) -> bool:
    try:
        validate_gallery_url(url)
        return True
    except ValueError:
        return False


def _default_http_get_json(url: str, timeout: float = 15.0) -> Dict[str, Any]:
    import gzip
    headers = {
        "User-Agent": _USER_AGENT,
        "Accept": "application/json",
        "Accept-Encoding": "gzip",
    }
    current = validate_gallery_url(url)
    for _ in range(4):
        status, resp_headers, raw = pooled_request_bytes(
            "GET",
            current,
            headers,
            timeout=timeout,
            max_bytes=4 * 1024 * 1024,
        )
        if status in (301, 302, 303, 307, 308) and resp_headers.get("location"):
            current = validate_gallery_url(urllib.parse.urljoin(current, resp_headers["location"]))
            continue
        if status >= 400:
            raise RuntimeError(f"Wiki HTTP {status}")
        encoding = (resp_headers.get("content-encoding") or "").lower()
        if "gzip" in encoding or (len(raw) >= 2 and raw[:2] == b"\x1f\x8b"):
            raw = gzip.decompress(raw)
        return json.loads(raw.decode("utf-8", errors="replace"))
    raise RuntimeError("Wiki çok fazla yönlendirme.")


class WikiIllustrationClient:
    """Queries Re:Zero Fandom MediaWiki API for Arc volumes and Light Novel illustrations."""

    def __init__(
        self,
        *,
        api_base: str = WIKI_API_BASE,
        http_get_json: Optional[Callable[[str], Dict[str, Any]]] = None,
        min_dimension: int = 260,
    ):
        self.api_base = api_base
        self._http_get_json = http_get_json or _default_http_get_json
        self.min_dimension = int(min_dimension)

    def _query(self, params: Dict[str, Any]) -> Dict[str, Any]:
        merged = {"format": "json", "formatversion": "2"}
        merged.update(params)
        url = f"{self.api_base}?{urllib.parse.urlencode(merged)}"
        data = self._http_get_json(url)
        if not isinstance(data, dict):
            return {}
        return data

    def discover_available_arcs(self, *, known_max_volume: Optional[int] = None) -> List[int]:
        """Discover real Story Arcs from Wiki (Arc 1..N) without adding empty future stubs."""
        baseline_arcs = sorted(DEFAULT_ARC_VOLUMES)
        max_baseline_arc = max(baseline_arcs)
        max_known_vol = (
            int(known_max_volume)
            if known_max_volume is not None
            else max(v for vols in DEFAULT_ARC_VOLUMES.values() for v in vols)
        )
        discovered_arcs = set(baseline_arcs)
        try:
            payload = self._query({
                "action": "query",
                "list": "allpages",
                "apprefix": "Arc_",
                "aplimit": "50",
            })
            pages = (payload.get("query") or {}).get("allpages") or []
            candidate_future: List[int] = []
            for entry in pages:
                title = str(entry.get("title") or "").strip() if isinstance(entry, dict) else ""
                match = _ARC_PAGE_RE.match(title)
                if not match:
                    continue
                arc_num = int(match.group(1))
                if 1 <= arc_num <= max_baseline_arc:
                    discovered_arcs.add(arc_num)
                elif max_baseline_arc < arc_num <= max_baseline_arc + 10:
                    candidate_future.append(arc_num)
            # Only add future arcs (> max_baseline_arc) when their Wiki page actually links
            # to at least one newer Light Novel volume (> max_known_vol).
            for arc_num in sorted(set(candidate_future)):
                vols = self.discover_arc_volumes(arc_num, prev_arc_max=max_known_vol)
                if vols:
                    discovered_arcs.add(arc_num)
                    max_known_vol = max(max_known_vol, max(vols))
        except Exception:
            pass
        return sorted(discovered_arcs)

    def discover_arc_volumes(self, arc: int, *, prev_arc_max: Optional[int] = None) -> List[int]:
        """Discover LN volumes for an Arc from Wiki links, merged with baseline fallback."""
        arc_num = int(arc)
        baseline = set(DEFAULT_ARC_VOLUMES.get(arc_num, ()))
        discovered: set[int] = set()
        try:
            payload = self._query({
                "action": "parse",
                "page": f"Arc_{arc_num}",
                "prop": "links",
            })
            links = (payload.get("parse") or {}).get("links") or []
            for entry in links:
                title = entry.get("title") if isinstance(entry, dict) else str(entry)
                if not title:
                    continue
                match = _VOLUME_LINK_RE.match(title.strip())
                if match:
                    vol = int(match.group(1))
                    if 1 <= vol <= 300:
                        discovered.add(vol)
        except Exception:
            discovered = set()

        # Guard against navbox/cross-reference links on Arc pages (e.g. Arc 7 navbox linking
        # Volumes 1..43): cap completed arcs strictly before the next arc's first volume.
        if baseline and discovered:
            low = min(baseline)
            next_arc = DEFAULT_ARC_VOLUMES.get(arc_num + 1)
            if next_arc:
                high = min(next_arc) - 1
            else:
                high = max(baseline) + 20
            filtered = {v for v in discovered if low <= v <= high}
            merged = baseline | filtered
        elif not baseline and discovered:
            # Newly released future Arc (e.g. Arc 11+): accept volumes strictly after previous Arc's max.
            min_allowed = (
                int(prev_arc_max) + 1
                if prev_arc_max is not None
                else max(v for vols in DEFAULT_ARC_VOLUMES.values() for v in vols) + 1
            )
            merged = {v for v in discovered if min_allowed <= v <= min_allowed + 20}
        else:
            merged = discovered or baseline
        return sorted(merged)

    def fetch_volume_illustrations(self, volume: int) -> List[IllustrationItem]:
        """Fetch and filter Light Novel illustrations for a single volume."""
        page = f"Re:Zero_Light_Novel_Volume_{int(volume)}"
        payload = self._query({
            "action": "parse",
            "page": page,
            "prop": "images",
        })
        raw_images = (payload.get("parse") or {}).get("images") or []
        candidates: List[str] = []
        seen = set()
        for name in raw_images:
            fname = str(name or "").strip()
            if not fname or fname in seen:
                continue
            if not is_illustration_filename(fname):
                continue
            seen.add(fname)
            candidates.append(fname)

        if not candidates:
            return []

        info_by_name = self._fetch_image_infos(candidates)
        raw_items: List[Tuple[str, str, Dict[str, Any]]] = []
        for fname in candidates:
            info = info_by_name.get(fname) or info_by_name.get(fname.replace("_", " "))
            if not info:
                continue
            url = str(info.get("url") or "").strip()
            if not url:
                continue
            width = int(info.get("width") or 0)
            height = int(info.get("height") or 0)
            if (width and width < self.min_dimension) or (height and height < self.min_dimension):
                continue
            kind = classify_illustration_kind(fname, volume)
            raw_items.append((kind, fname, info))

        raw_items.sort(key=lambda row: (_kind_rank(row[0]), _natural_sort_key(row[1])))

        counters = {"cover": 0, "color": 0, "illustration": 0}
        result: List[IllustrationItem] = []
        for kind, fname, info in raw_items:
            counters[kind] += 1
            idx = None if (kind == "cover" and counters[kind] == 1) else counters[kind]
            url = str(info.get("url") or "")
            thumb_url = build_fandom_image_url(url, max_width=THUMB_MAX_WIDTH)
            full_url = build_fandom_image_url(url, max_width=FULL_MAX_WIDTH)
            if not thumb_url or not full_url:
                continue
            result.append(
                IllustrationItem(
                    volume=int(volume),
                    filename=fname,
                    title=_format_display_title(int(volume), fname, kind, idx),
                    kind=kind,
                    thumb_url=thumb_url,
                    full_url=full_url,
                    width=int(info.get("width") or 0),
                    height=int(info.get("height") or 0),
                )
            )
        return result

    def _fetch_image_infos(self, filenames: Sequence[str]) -> Dict[str, Dict[str, Any]]:
        results: Dict[str, Dict[str, Any]] = {}
        batch_size = 40
        for i in range(0, len(filenames), batch_size):
            batch = filenames[i : i + batch_size]
            titles = "|".join(f"File:{name}" for name in batch)
            payload = self._query({
                "action": "query",
                "titles": titles,
                "prop": "imageinfo",
                "iiprop": "url|size|mime",
            })
            pages = (payload.get("query") or {}).get("pages") or []
            if isinstance(pages, dict):
                pages = list(pages.values())
            for page in pages:
                if not isinstance(page, dict):
                    continue
                title = str(page.get("title") or "")
                if title.lower().startswith("file:"):
                    title = title[5:]
                infos = page.get("imageinfo") or []
                if not infos or not isinstance(infos[0], dict):
                    continue
                info = infos[0]
                results[title] = info
                results[title.replace(" ", "_")] = info
        return results


class IllustrationRepository:
    """Thread-safe local JSON index + Wiki fetcher for Arc-grouped LN illustrations."""

    def __init__(
        self,
        data_dir: Path,
        *,
        client: Optional[WikiIllustrationClient] = None,
        ttl_seconds: int = DEFAULT_INDEX_TTL_SECONDS,
        log=None,
    ):
        self.data_dir = Path(data_dir).resolve()
        self.index_path = self.data_dir / INDEX_FILENAME
        self.client = client or WikiIllustrationClient()
        self.ttl_seconds = int(ttl_seconds)
        self._log = log
        self._lock = threading.RLock()
        self._data: Optional[Dict[str, Any]] = None

    def _load_unlocked(self) -> Dict[str, Any]:
        if self._data is not None:
            return self._data
        default = {
            "schema_version": INDEX_SCHEMA_VERSION,
            "available_arcs": sorted(DEFAULT_ARC_VOLUMES),
            "arcs": {},
            "volumes": {},
        }
        if not self.index_path.is_file():
            self._data = default
            return self._data
        try:
            raw = json.loads(self.index_path.read_text(encoding="utf-8"))
            if (
                isinstance(raw, dict)
                and int(raw.get("schema_version") or 0) == INDEX_SCHEMA_VERSION
                and isinstance(raw.get("arcs"), dict)
                and isinstance(raw.get("volumes"), dict)
            ):
                arcs_list = raw.get("available_arcs")
                if not isinstance(arcs_list, list) or not arcs_list:
                    arcs_list = sorted(DEFAULT_ARC_VOLUMES)
                self._data = {
                    "schema_version": INDEX_SCHEMA_VERSION,
                    "available_arcs": sorted({int(a) for a in arcs_list if int(a) >= 1} | set(DEFAULT_ARC_VOLUMES)),
                    "arcs": dict(raw["arcs"]),
                    "volumes": dict(raw["volumes"]),
                }
                return self._data
        except Exception:
            pass
        self._data = default
        return self._data

    def _save_unlocked(self):
        self.data_dir.mkdir(parents=True, exist_ok=True)
        payload = self._load_unlocked()
        with _settings_write_lock(self.index_path):
            _atomic_write_json(self.index_path, payload)

    def get_available_arcs(self) -> List[int]:
        """Return cached/discovered Arc numbers without network.

        Future arcs beyond DEFAULT_ARC_VOLUMES are only exposed when they actually have
        non-empty Light Novel volumes recorded (never empty stubs like phantom Arc 11).
        """
        with self._lock:
            data = self._load_unlocked()
            arcs_map = data.get("arcs") or {}
            baseline_max = max(DEFAULT_ARC_VOLUMES)
            arcs = set(DEFAULT_ARC_VOLUMES)
            for key, entry in arcs_map.items():
                try:
                    val = int(key)
                except (TypeError, ValueError):
                    continue
                if val < 1:
                    continue
                if val <= baseline_max:
                    arcs.add(val)
                elif isinstance(entry, dict) and entry.get("volumes"):
                    arcs.add(val)
            for a in data.get("available_arcs") or []:
                try:
                    val = int(a)
                except (TypeError, ValueError):
                    continue
                if 1 <= val <= baseline_max:
                    arcs.add(val)
                elif val > baseline_max:
                    rec = arcs_map.get(str(val))
                    if isinstance(rec, dict) and rec.get("volumes"):
                        arcs.add(val)
            return sorted(arcs)

    def _highest_known_volume_before(self, arc: int) -> int:
        highest = 0
        for a, vols in DEFAULT_ARC_VOLUMES.items():
            if a < arc and vols:
                highest = max(highest, max(vols))
        with self._lock:
            data = self._load_unlocked()
            for key, entry in (data.get("arcs") or {}).items():
                try:
                    a = int(key)
                except (TypeError, ValueError):
                    continue
                if a < arc and isinstance(entry, dict):
                    for v in entry.get("volumes") or []:
                        try:
                            highest = max(highest, int(v))
                        except (TypeError, ValueError):
                            pass
        return highest

    def get_known_volumes(self, arc: int) -> List[int]:
        """Return cached or baseline LN volume numbers for an Arc without network."""
        with self._lock:
            data = self._load_unlocked()
            entry = data["arcs"].get(str(int(arc)))
            if isinstance(entry, dict) and isinstance(entry.get("volumes"), list) and entry["volumes"]:
                return sorted({int(v) for v in entry["volumes"] if isinstance(v, (int, float, str))})
        return list(DEFAULT_ARC_VOLUMES.get(int(arc), ()))

    def get_cached_arc(self, arc: int) -> ArcIllustrationCatalog:
        """Read cached illustrations for an Arc from local disk without network calls."""
        arc_num = int(arc)
        with self._lock:
            data = self._load_unlocked()
            arc_entry = data["arcs"].get(str(arc_num))
            volumes = self.get_known_volumes(arc_num)
            fetched_at = float(arc_entry.get("fetched_at") or 0.0) if isinstance(arc_entry, dict) else 0.0
            items: List[IllustrationItem] = []
            for vol in volumes:
                vol_entry = data["volumes"].get(str(vol))
                if not isinstance(vol_entry, dict):
                    continue
                for raw_item in vol_entry.get("items") or []:
                    item = IllustrationItem.from_dict(raw_item)
                    if item is not None:
                        items.append(item)
            return ArcIllustrationCatalog(
                arc=arc_num,
                volumes=volumes,
                items=items,
                fetched_at=fetched_at,
                from_cache=True,
            )

    def refresh_arc(
        self,
        arc: int,
        *,
        force: bool = False,
        cancel_event: Optional[threading.Event] = None,
        progress_cb: Optional[Callable[[int, int, int], None]] = None,
    ) -> ArcIllustrationCatalog:
        """Fetch or refresh an Arc's LN volumes and illustrations from Wiki."""
        arc_num = int(arc)
        now = time.time()
        if not force:
            cached = self.get_cached_arc(arc_num)
            if cached.items and cached.fetched_at and (now - cached.fetched_at) < self.ttl_seconds:
                return cached

        prev_max = self._highest_known_volume_before(arc_num)
        try:
            volumes = self.client.discover_arc_volumes(arc_num, prev_arc_max=prev_max if prev_max > 0 else None)
        except TypeError:
            volumes = self.client.discover_arc_volumes(arc_num)
        discovered_arcs: Optional[List[int]] = None
        if hasattr(self.client, "discover_available_arcs"):
            try:
                global_max = self._highest_known_volume_before(10**9)
                max_vol_now = max([global_max] + list(volumes)) if volumes else global_max
                discovered_arcs = self.client.discover_available_arcs(
                    known_max_volume=max_vol_now if max_vol_now > 0 else None
                )
            except Exception:
                discovered_arcs = None
        all_items: List[IllustrationItem] = []
        vol_records: Dict[str, Dict[str, Any]] = {}
        total = len(volumes)
        cached_by_vol: Dict[int, List[IllustrationItem]] = {}
        to_fetch: List[int] = []

        if not force:
            with self._lock:
                data = self._load_unlocked()
                for vol in volumes:
                    v_entry = data["volumes"].get(str(vol))
                    if (
                        isinstance(v_entry, dict)
                        and v_entry.get("items")
                        and (now - float(v_entry.get("fetched_at") or 0.0)) < self.ttl_seconds
                    ):
                        cached_by_vol[vol] = [
                            it for it in (IllustrationItem.from_dict(r) for r in v_entry["items"])
                            if it is not None
                        ]
                    else:
                        to_fetch.append(vol)
        else:
            to_fetch = list(volumes)

        fetched_by_vol: Dict[int, List[IllustrationItem]] = {}
        if to_fetch and not (cancel_event is not None and cancel_event.is_set()):
            from concurrent.futures import ThreadPoolExecutor, as_completed
            completed_count = len(cached_by_vol)
            if len(to_fetch) == 1:
                vol = to_fetch[0]
                if progress_cb is not None:
                    try:
                        progress_cb(completed_count + 1, total, vol)
                    except Exception:
                        pass
                items = self.client.fetch_volume_illustrations(vol)
                fetched_by_vol[vol] = items
                vol_records[str(vol)] = {
                    "fetched_at": now,
                    "items": [item.to_dict() for item in items],
                }
            else:
                def _fetch_one(v: int):
                    if cancel_event is not None and cancel_event.is_set():
                        return v, None
                    return v, self.client.fetch_volume_illustrations(v)

                first_error = None
                with ThreadPoolExecutor(max_workers=min(4, len(to_fetch))) as pool:
                    futures = [pool.submit(_fetch_one, v) for v in to_fetch]
                    for fut in as_completed(futures):
                        try:
                            vol, items = fut.result()
                            if items is not None:
                                fetched_by_vol[vol] = items
                                vol_records[str(vol)] = {
                                    "fetched_at": now,
                                    "items": [item.to_dict() for item in items],
                                }
                            completed_count += 1
                            if progress_cb is not None:
                                try:
                                    progress_cb(completed_count, total, vol)
                                except Exception:
                                    pass
                        except Exception as exc:
                            if first_error is None:
                                first_error = exc
                if not fetched_by_vol and not cached_by_vol and first_error is not None:
                    raise first_error

        for vol in volumes:
            if vol in cached_by_vol:
                all_items.extend(cached_by_vol[vol])
            elif vol in fetched_by_vol:
                all_items.extend(fetched_by_vol[vol])

        if cancel_event is not None and cancel_event.is_set():
            return self.get_cached_arc(arc_num)

        with self._lock:
            data = self._load_unlocked()
            baseline_max = max(DEFAULT_ARC_VOLUMES)
            data["arcs"][str(arc_num)] = {
                "volumes": list(volumes),
                "fetched_at": now,
            }
            if discovered_arcs:
                valid_arcs = set(DEFAULT_ARC_VOLUMES)
                for a in set(discovered_arcs) | {arc_num}:
                    if a <= baseline_max:
                        valid_arcs.add(a)
                    else:
                        rec = data["arcs"].get(str(a))
                        if isinstance(rec, dict) and rec.get("volumes"):
                            valid_arcs.add(a)
                data["available_arcs"] = sorted(valid_arcs)
            for vol_key, rec in vol_records.items():
                data["volumes"][vol_key] = rec
            self._save_unlocked()

        return ArcIllustrationCatalog(
            arc=arc_num,
            volumes=list(volumes),
            items=all_items,
            fetched_at=now,
            from_cache=False,
        )
