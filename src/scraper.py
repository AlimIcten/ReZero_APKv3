"""
EMT Translator - Çoklu Kaynak Web Kazıma Modülü
- SyosetuScraper: ncode.syosetu.com (Japonca orijinal metin)
- WCTScraper: witchculttranslation.com (İngilizce çeviri metin)
Harici ağ bağımlılığı olmadan standart kütüphane (urllib) ile çalışır.
GZIP/Deflate sıkıştırmalarını otomatik çözer ve sahne ayırıcılarını normalize eder.
"""

import asyncio
import random
import re
import sys
import threading
import time
import urllib.error
import urllib.request
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

# Vendor libs desteği
libs_path = Path(__file__).resolve().parent.parent / "libs"
if libs_path.exists() and str(libs_path) not in sys.path:
    sys.path.insert(0, str(libs_path))

from bs4 import BeautifulSoup, Tag

from .exceptions import (
    TranslationCancelledError,
    ContentParseError,
    PageNotFoundError,
    ScrapingError,
    ScrapingHTTPError,
    SourceNotAvailableError,
)
from .logger import get_logger
from .rate_limiter import interruptible_sleep
from .tls import create_verified_context
from .chapter_identity import ChapterKey, normalize_chapter_key, chapter_sort_key

logger = get_logger()

def chapter_key_to_float(val) -> float:
    """Legacy numeric display helper; identity/range logic uses chapter_sort_key."""
    s = normalize_chapter_key(val)
    try:
        return float(s)
    except ValueError:
        return 0.0


def extract_syosetu_chapter_number(title: str) -> Optional[int]:
    """Syosetu başlığından gerçek bölüm numarasını ayıklar; Prolog veya Ara Bölüm (幕間) ise None döner."""
    if not title:
        return None
    norm = title.translate(str.maketrans("０１２３４５６７８９", "0123456789"))
    if any(k in norm for k in ("プロローグ", "幕間", "閑話", "後日談")) and not re.search(r"章\s*第?\s*\d+", norm):
        return None
    m = re.search(r"章\s*第?\s*(\d{1,3})", norm)
    if m:
        return int(m.group(1))
    m2 = re.match(r"^\s*第?\s*(\d{1,3})\s*[話章\s ]", norm)
    if m2:
        return int(m2.group(1))
    return None




def strip_raw_title_prefix(raw_title: str) -> str:
    """
    Orijinal Japonca ('第十章２７ 『タイトル』') veya İngilizce ('Arc 10 Chapter 27: Title')
    başlıklardan Arc ve Bölüm numarası öneklerini söküp YALNIZCA saf bölüm adını döndürür.
    Böylece AI '第十章２７' kısmını 'Bölüm 10.27' diye yanlış çeviremez.
    """
    if not raw_title:
        return ""
    s = raw_title.strip()
    # 1. Başta [1], [2] gibi numara kalıntısı varsa temizle
    s = re.sub(r"^\s*\[\d+\]\s*", "", s)

    # 2. Japonca Syosetu formatı: '第十章２７ 『Başlık』' veya '第１０章 幕間 『Başlık』'
    norm = s.translate(str.maketrans("０１２３４５６７８９", "0123456789"))
    m_jp = re.match(
        r"^\s*第[一二三四五六七八九十0-9]+章\s*(?:第?\s*\d+[A-Za-z]?|プロローグ|幕間[一二三四五六七八九十0-9ⅠⅡⅢⅣ]*|閑話|後日談)?\s*[:：\-―— \s]*(.+)$",
        norm,
    )
    if m_jp and m_jp.group(1).strip():
        s = m_jp.group(1).strip()
    else:
        # Sadece '第十章２７' (başlıksız) ise boş dön ki standart 'Bölüm 27' yazılsın
        if re.match(r"^\s*第[一二三四五六七八九十0-9]+章\s*(?:第?\s*\d+[A-Za-z]?|プロローグ|幕間.*)?\s*$", norm):
            return ""

    # 3. İngilizce WCT formatı: 'Arc 10 - Chapter 27: Title' veya 'Chapter 27: Title'
    s = re.sub(r"^\s*Arc\s*\d+\s*[–\-:,]?\s*", "", s, flags=re.I).strip()
    m_en = re.match(
        r"^(?:Chapter|Ch\.?|Bölüm|Bolum)\s*\d+(?:[.:]\d+)?[A-Za-z]?\s*(?:[–—:\-]|\s+-\s+)?\s*(.*)$",
        s,
        flags=re.I,
    )
    if m_en:
        s = m_en.group(1).strip()

    # 4. Çeviri sonrası AI'nın eklemiş olabileceği 'Bölüm 10.27:', '10. Bölüm 27:' gibi bozuk önekleri temizle
    s = re.sub(
        r"^(?:\d+\.\s*(?:Bölüm|Arc|Kısım)\b\s*)?(?:Bölüm|Chapter|Ara Bölüm|Prolog)\b(?:(?:\s+\d+(?:[.:]\d+)?[A-Za-z]?)?\s*[:\-–—]\s*|\s+\d+(?:[.:]\d+)?[A-Za-z]?(?:\s+|$))",
        "",
        s,
        flags=re.I,
    ).strip()

    # Dışarıdaki eşleşen tırnak/köşeli parantez çiftlerini katman katman soy;
    # içteki lakap parantezlerini (ör. 『『割り物』クラリッサ』 -> 『割り物』クラリッサ) bozma.
    s = _peel_matched_outer_quotes(s)
    return s


def _peel_matched_outer_quotes(text: str) -> str:
    """Peel balanced outer quote/bracket pairs without stripping unmatched inner brackets."""
    pairs = (("『", "』"), ("「", "」"), ("“", "”"), ('"', '"'), ("'", "'"))
    s = (text or "").strip()
    changed = True
    while changed and len(s) >= 2:
        changed = False
        for opener, closer in pairs:
            if not (s.startswith(opener) and s.endswith(closer)):
                continue
            if opener == closer:
                # Only peel symmetric quotes if there is no unclosed quote inside.
                if s[1:-1].count(opener) % 2 == 0:
                    s = s[1:-1].strip()
                    changed = True
                    break
            else:
                depth = 0
                wraps_all = True
                for idx, ch in enumerate(s):
                    if ch == opener:
                        depth += 1
                    elif ch == closer:
                        depth -= 1
                    if depth == 0 and idx < len(s) - 1:
                        wraps_all = False
                        break
                if wraps_all and depth == 0:
                    s = s[1:-1].strip()
                    changed = True
                    break
    return s


def format_fixed_turkish_title(chapter_key: str, translated_core: str) -> str:
    """
    Tüm uygulama genelinde bölüm başlıklarını tek ve sabit bir formata sokar:
    - Normal bölüm (27)   -> 'Bölüm 27: <Başlık>' (Başlık yoksa 'Bölüm 27')
    - Ara bölüm (11.5)    -> 'Ara Bölüm 11.5: <Başlık>'
    - Prolog (0)          -> 'Prolog: <Başlık>'
    """
    ch_k = normalize_chapter_key(chapter_key) if str(chapter_key).strip() else ""
    clean_core = strip_raw_title_prefix(translated_core)
    if clean_core:
        # Kalan tekil/çift Japonca tırnakları temizle; dengesiz tekil kalıntıları kaldır.
        clean_core = clean_core.translate(str.maketrans({"「": '"', "」": '"', "『": '"', "』": '"'}))
        if clean_core.count('"') % 2 == 1:
            clean_core = clean_core.replace('"', " ")
        clean_core = re.sub(r"\s{2,}", " ", clean_core).strip()

    if ch_k == "0" or ch_k.startswith("0."):
        prefix = "Prolog" if ch_k == "0" else f"Prolog ({ch_k})"
        if not clean_core or clean_core.lower() in ("prolog", "prologue", "önsöz"):
            return prefix
        return f"{prefix}: {clean_core}"

    if ChapterKey.parse(ch_k).suffix:
        prefix = f"Ara Bölüm {ch_k}"
        if not clean_core or clean_core.lower() in ("ara bölüm", "interlude"):
            return prefix
        return f"{prefix}: {clean_core}"

    if ch_k:
        prefix = f"Bölüm {ch_k}"
        if not clean_core or clean_core.lower() == prefix.lower():
            return prefix
        return f"{prefix}: {clean_core}"

    return clean_core or translated_core.strip()


_ALLOWED_SOURCE_HOSTS = {
    "ncode.syosetu.com",
    "witchculttranslation.com",
}
_MAX_RESPONSE_BYTES = 8 * 1024 * 1024
_MAX_REDIRECTS = 5

# İçinde en az bir harf, rakam veya CJK/Japonca karakter olup olmadığını kontrol eder
_MEANINGFUL_TEXT_RE = re.compile(
    r"[A-Za-z0-9ÇĞİÖŞÜçğıöşü\u3040-\u309f\u30a0-\u30ff\u3400-\u4dbf\u4e00-\u9fff]"
)


def is_meaningful_paragraph(text: str) -> bool:
    """Metinde çevrilebilir harf/rakam/Japonca karakter olup olmadığını döner."""
    return bool(text and _MEANINGFUL_TEXT_RE.search(text))


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _read_limited(response, limit: int) -> bytes:
    data = response.read(limit + 1)
    if len(data) > limit:
        raise ScrapingError(f"Yanıt boyutu sınırı aşıldı: {response.geturl()}")
    return data


def _decompress_limited(data: bytes, encoding: str, url: str) -> bytes:
    if "gzip" in encoding:
        wbits = 16 + zlib.MAX_WBITS
    elif "deflate" in encoding:
        wbits = zlib.MAX_WBITS
    else:
        return data

    decompressor = zlib.decompressobj(wbits)
    try:
        expanded = decompressor.decompress(data, _MAX_RESPONSE_BYTES + 1)
        if len(expanded) <= _MAX_RESPONSE_BYTES:
            expanded += decompressor.flush(_MAX_RESPONSE_BYTES + 1 - len(expanded))
    except zlib.error as exc:
        raise ScrapingError(
            f"{encoding} yanıtı çözülemedi ({url}): {exc}"
        ) from exc
    if len(expanded) > _MAX_RESPONSE_BYTES or not decompressor.eof:
        raise ScrapingError(f"Açılmış yanıt boyutu sınırı aşıldı: {url}")
    return expanded


def _format_interlude_key(base_num: int, sub: int) -> str:
    """Ardışık ara bölümler için Decimal sıralamasını koruyan anahtar üretir."""
    if sub < 5:
        return f"{base_num}.{5 + sub}"
    offset = sub - 4
    nines = "9" * ((offset - 1) // 9 + 1)
    digit = ((offset - 1) % 9) + 1
    return f"{base_num}.{nines}{digit}"


def _validated_source_url(
    value: str,
    *,
    allowed_hosts: Optional[set[str]] = None,
) -> str:
    """Validate an HTTPS source URL before fetching or persisting it."""
    parsed = urlparse(value)
    hostname = (parsed.hostname or "").lower()
    hosts = allowed_hosts or _ALLOWED_SOURCE_HOSTS
    if (
        parsed.scheme != "https"
        or hostname not in hosts
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port not in (None, 443)
    ):
        raise ScrapingError(f"İzin verilmeyen kaynak URL'si: {value}")
    return value


def _fetch_url_sync(url: str, user_agent: str, timeout: float = 30.0) -> str:
    """urllib.request ile web sayfasını senkron indirir ve sıkıştırmaları açar."""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9,tr;q=0.8",
            "Accept-Encoding": "gzip, deflate",
        },
    )

    ctx = create_verified_context()

    try:
        _validated_source_url(url)
        opener = urllib.request.build_opener(
            _NoRedirectHandler,
            urllib.request.HTTPSHandler(context=ctx),
        )
        current_url = url
        for redirect_count in range(_MAX_REDIRECTS + 1):
            request = urllib.request.Request(
                current_url,
                headers=req.headers,
                method="GET",
            )
            try:
                with opener.open(request, timeout=timeout) as response:
                    encoding = response.info().get("Content-Encoding", "").lower()
                    raw_data = _read_limited(response, _MAX_RESPONSE_BYTES)
                    raw_data = _decompress_limited(raw_data, encoding, current_url)
                    return raw_data.decode("utf-8", errors="replace")
            except urllib.error.HTTPError as error:
                if error.code not in {301, 302, 303, 307, 308}:
                    raise
                location = error.headers.get("Location")
                try:
                    error.close()
                except Exception:
                    pass
                if not location:
                    raise ScrapingError(f"Redirect hedefi bulunamadı: {current_url}")
                current_url = urljoin(current_url, location)
                _validated_source_url(current_url)
                if redirect_count == _MAX_REDIRECTS:
                    raise ScrapingError(f"Redirect sınırı aşıldı: {url}")

    except urllib.error.HTTPError as e:
        code = e.code
        headers = e.headers
        reason = getattr(e, "reason", "")
        try:
            e.close()
        except Exception:
            pass
        if code == 404:
            raise PageNotFoundError(url)
        retry_after = 0.0
        if code == 429 or 500 <= code <= 599:
            from .gemini_client import parse_retry_after
            header_val = headers.get("Retry-After") if headers else None
            retry_after = min(300.0, parse_retry_after(header_val))
        raise ScrapingHTTPError(
            code,
            url,
            f"HTTP {code}: {reason}",
            retry_after=retry_after,
        )
    except urllib.error.URLError as e:
        raise ScrapingError(f"Bağlantı hatası: {e.reason} ({url})", retryable=True)


async def _fetch_with_retry(
    url: str,
    *,
    user_agent: str,
    max_retries: int,
    delay: float,
    cancel_event,
    log,
    label: str = "",
) -> str:
    """Ortak yeniden denemeli HTML çekici: kalıcı ScrapingError'da durur, geçici ağ/429/5xx'te dener."""
    prefix = f"{label} " if label else ""
    last_exc: Optional[Exception] = None
    for attempt in range(max_retries):
        if cancel_event and cancel_event.is_set():
            raise TranslationCancelledError()
        try:
            log.scrape(url, "fetching")
            html = await asyncio.to_thread(_fetch_url_sync, url, user_agent)
            if cancel_event and cancel_event.is_set():
                raise TranslationCancelledError()
            log.scrape(url, "success")
            return html
        except (TranslationCancelledError, PageNotFoundError):
            raise
        except ScrapingHTTPError as e:
            retryable = e.status_code == 429 or 500 <= e.status_code <= 599
            if not retryable or attempt >= max_retries - 1:
                raise
            backoff = e.retry_after or delay * (2 ** attempt)
            await interruptible_sleep(min(300.0, backoff + random.uniform(0, min(1.0, delay))), cancel_event)
        except ScrapingError as e:
            if not getattr(e, "retryable", False):
                raise
            last_exc = e
            log.warning(f"{prefix}Bağlantı hatası ({url}): {e}. Deneme: {attempt + 1}/{max_retries}")
            if attempt < max_retries - 1:
                backoff = delay * (2 ** attempt)
                await interruptible_sleep(backoff + random.uniform(0, min(1.0, delay)), cancel_event)
        except Exception as e:
            last_exc = e
            log.warning(f"{prefix}Bağlantı hatası ({url}): {e}. Deneme: {attempt + 1}/{max_retries}")
            if attempt < max_retries - 1:
                backoff = delay * (2 ** attempt)
                await interruptible_sleep(backoff + random.uniform(0, min(1.0, delay)), cancel_event)

    if last_exc is not None and isinstance(last_exc, ScrapingError):
        raise last_exc
    raise ScrapingError(f"{prefix}{max_retries} deneme sonrası sayfa çekilemedi: {url}")


@dataclass
class ChapterInfo:
    """Bölüm listesindeki tek bir bölüme ait meta veriler."""
    index: int
    title: str
    url: str
    arc_title: str = ""
    arc_number: int = 0
    update_date: str = ""
    chapter_key: str = ""
    is_interlude: bool = False


@dataclass
class Chapter:
    """Kazınmış bölümün tam içeriği."""
    index: int
    title: str
    arc_title: str
    arc_number: int
    url: str
    paragraphs: List[str] = field(default_factory=list)
    preface: str = ""
    postscript: str = ""
    credits: List[str] = field(default_factory=list)
    translator_notes: List[str] = field(default_factory=list)
    source_type: str = "syosetu"
    chapter_key: str = ""
    is_interlude: bool = False

    @property
    def total_paragraphs(self) -> int:
        return len(self.paragraphs)

    @property
    def character_count(self) -> int:
        return sum(len(p) for p in self.paragraphs)


class SyosetuScraper:
    """Syosetu.com üzerinden asenkron web kazıma yöneticisi."""

    BASE_URL = "https://ncode.syosetu.com"
    NOVEL_CODE = "n2267be"

    SELECTORS = {
        "arc_title": "div.p-eplist__chapter-title",
        "chapter_sublist": "div.p-eplist__sublist",
        "chapter_link": "a.p-eplist__subtitle",
        "chapter_date": "div.p-eplist__update",
        "next_page": "a.c-pager__item--next",
        "content_title": "h1.p-novel__title",
        "content_body": "div.p-novel__body",
        "content_paragraph": "div.p-novel__body p",
        "arc_info": "div.c-announce span",
        "preface": "div.p-novel__preface",
        "postscript": "div.p-novel__postscript",
    }

    def __init__(
        self,
        novel_code: Optional[str] = None,
        delay_between_requests: float = 2.0,
        max_retries: int = 3,
        max_pages: int = 200,
        user_agent: Optional[str] = None,
        cancel_event=None,
        log=None,
    ):
        self.novel_code = novel_code or self.NOVEL_CODE
        self.logger = logger if log is None else log
        self.cancel_event = cancel_event
        self.delay = delay_between_requests
        self.max_retries = max_retries
        self.max_pages = max_pages
        self.user_agent = user_agent or (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        )

    @property
    def novel_url(self) -> str:
        return f"{self.BASE_URL}/{self.novel_code}/"

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        pass

    async def _fetch_page(self, url: str) -> str:
        return await _fetch_with_retry(
            url,
            user_agent=self.user_agent,
            max_retries=self.max_retries,
            delay=self.delay,
            cancel_event=self.cancel_event,
            log=self.logger,
        )

    def _extract_arc_number(self, arc_title: str, *, allow_bare_digits: bool = True) -> int:
        if not arc_title:
            return 0

        jp_map = {
            "一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
            "六": 6, "七": 7, "八": 8, "九": 9, "十": 10
        }

        match = re.search(r'第([一二三四五六七八九十]+)章', arc_title)
        if match:
            raw = match.group(1)
            if raw in jp_map:
                return jp_map[raw]
            if raw.startswith("十"):
                return 10 + jp_map.get(raw[1:], 0)

        explicit_match = re.search(r'(?:第\s*(\d+)\s*章|Arc\s*(\d+))', arc_title, re.I)
        if explicit_match:
            return int(explicit_match.group(1) or explicit_match.group(2))

        if allow_bare_digits:
            digit_match = re.search(r'(\d+)', arc_title)
            if digit_match:
                return int(digit_match.group(1))

        return 0

    async def get_chapter_list(self) -> List[ChapterInfo]:
        chapters = []
        current_arc_title = ""
        current_arc_number = 0
        page_num = 1
        seen_page_urls = set()
        seen_chapter_indexes = set()

        while True:
            if page_num > self.max_pages:
                raise ScrapingError(
                    f"Syosetu fihristinde maksimum sayfa sınırı aşıldı: {self.max_pages}"
                )
            url = self.novel_url if page_num == 1 else f"{self.novel_url}?p={page_num}"
            if url in seen_page_urls:
                raise ScrapingError(f"Syosetu fihristinde yinelenen sayfa: {url}")
            seen_page_urls.add(url)
            html = await self._fetch_page(url)
            soup = BeautifulSoup(html, "html.parser")

            episode_list = soup.select_one("div.p-eplist")
            if not episode_list:
                raise ContentParseError(
                    "div.p-eplist", f"Syosetu fihrist alanı bulunamadı: {url}")

            for element in episode_list.children:
                if not getattr(element, "name", None):
                    continue

                classes = element.get("class", [])
                if "p-eplist__chapter-title" in classes or element.select_one("div.p-eplist__chapter-title"):
                    title_text = element.get_text(strip=True)
                    if re.search(r'第[一二三四五六七八九十\d]+章', title_text) or "arc" in title_text.lower():
                        current_arc_number = self._extract_arc_number(title_text) or (current_arc_number + 1)
                        current_arc_title = title_text
                    continue

                if "p-eplist__sublist" in classes:
                    link_elem = element.select_one("a.p-eplist__subtitle")
                    if link_elem:
                        href = link_elem.get("href", "")
                        title = link_elem.get_text(strip=True)

                        match = re.search(r'/(\d+)/?$', href)
                        index = int(match.group(1)) if match else len(chapters) + 1
                        chapter_url = urljoin(self.BASE_URL, href)
                        _validated_source_url(
                            chapter_url,
                            allowed_hosts={"ncode.syosetu.com"},
                        )
                        if index in seen_chapter_indexes:
                            continue
                        seen_chapter_indexes.add(index)

                        date_elem = element.select_one("div.p-eplist__update")
                        update_date = date_elem.get_text(strip=True) if date_elem else ""

                        chapters.append(ChapterInfo(
                            index=index,
                            title=title,
                            url=chapter_url,
                            arc_title=current_arc_title,
                            arc_number=current_arc_number,
                            update_date=update_date,
                        ))

            if not soup.select_one(self.SELECTORS["next_page"]):
                break

            page_num += 1
            await interruptible_sleep(self.delay, self.cancel_event)

        arc_last_main_num: Dict[int, int] = {}
        arc_sub_counter: Dict[int, int] = {}
        arc_used_keys: Dict[int, set] = {}

        for ch in chapters:
            a_num = ch.arc_number
            used = arc_used_keys.setdefault(a_num, set())
            last_main = arc_last_main_num.get(a_num, 0)
            extracted_num = extract_syosetu_chapter_number(ch.title)

            if extracted_num is not None and extracted_num > 0:
                cand_key = str(extracted_num)
                if cand_key in used:
                    sub = arc_sub_counter.get(a_num, 0) + 1
                    arc_sub_counter[a_num] = sub
                    cand_key = f"{extracted_num}.{sub}"
                else:
                    arc_sub_counter[a_num] = 0
                arc_last_main_num[a_num] = max(last_main, extracted_num)
                ch.chapter_key = cand_key
                ch.is_interlude = False
                used.add(cand_key)
            else:
                ch.is_interlude = True
                if last_main == 0:
                    sub = arc_sub_counter.get(a_num, 0)
                    cand_key = "0" if sub == 0 else f"0.{sub}"
                    while cand_key in used:
                        sub += 1
                        cand_key = f"0.{sub}"
                    arc_sub_counter[a_num] = sub + 1
                else:
                    sub = arc_sub_counter.get(a_num, 0)
                    cand_key = _format_interlude_key(last_main, sub)
                    while cand_key in used:
                        sub += 1
                        cand_key = _format_interlude_key(last_main, sub)
                    arc_sub_counter[a_num] = sub + 1
                ch.chapter_key = cand_key
                used.add(cand_key)

        self.logger.info(f"Fihrist çekildi: {len(chapters)} bölüm bulundu (Ara bölümler X.5 olarak eşlendi).")
        return chapters

    async def get_chapter_list_for_arc(self, target_arc: int) -> List[ChapterInfo]:
        """
        Tüm 9 sayfayı baştan taramak yerine, özellikle son Arc'lar (Arc 8, 9, 10) için
        doğrudan son sayfadan (Tail-First) geriye doğru giderek sadece ilgili Arc'ın
        bulunduğu 1-2 sayfayı ~0.8 saniyede çeker.
        """
        if target_arc < 8:
            all_ch = await self.get_chapter_list()
            return [c for c in all_ch if c.arc_number == target_arc]

        first_html = await self._fetch_page(self.novel_url)
        first_soup = BeautifulSoup(first_html, "html.parser")
        last_link = first_soup.select_one("a.c-pager__item--last")
        max_page = 1
        if last_link and last_link.get("href"):
            m_p = re.search(r"[?&]p=(\d+)", last_link["href"])
            if m_p:
                max_page = int(m_p.group(1))

        if max_page <= 2:
            all_ch = await self.get_chapter_list()
            return [c for c in all_ch if c.arc_number == target_arc]

        # Son sayfadan geriye doğru hedef Arc'ın başlangıcını görene kadar (veya 1. sayfaya kadar) tara
        pages_data: List[Tuple[int, BeautifulSoup]] = []
        found_older_arc = False
        for idx_p, p_num in enumerate(range(max_page, 0, -1)):
            if idx_p > 0 and self.delay > 0:
                await interruptible_sleep(self.delay, self.cancel_event)
            p_url = f"{self.novel_url}?p={p_num}"
            p_html = await self._fetch_page(p_url)
            p_soup = BeautifulSoup(p_html, "html.parser")
            pages_data.append((p_num, p_soup))
            # Eğer bu sayfada hedef Arc'tan daha küçük bir Arc başlığı (Örn: target=10 iken Arc 9) gördüysek dur!
            for title_el in p_soup.select("div.p-eplist__chapter-title"):
                a_no = self._extract_arc_number(title_el.get_text(strip=True))
                if 0 < a_no < target_arc:
                    found_older_arc = True
                    break
            if found_older_arc:
                break

        pages_data.reverse()
        chapters: List[ChapterInfo] = []
        current_arc_num = 0
        current_arc_title = ""
        seen_indexes = set()

        for _, soup in pages_data:
            ep_list = soup.select_one("div.p-eplist")
            if not ep_list:
                continue
            for element in ep_list.children:
                if not getattr(element, "name", None):
                    continue
                classes = element.get("class", [])
                if "p-eplist__chapter-title" in classes or element.select_one("div.p-eplist__chapter-title"):
                    t_txt = element.get_text(strip=True)
                    a_no = self._extract_arc_number(t_txt)
                    if a_no > 0:
                        current_arc_num = a_no
                        current_arc_title = t_txt
                    continue
                if "p-eplist__sublist" in classes:
                    link_elem = element.select_one("a.p-eplist__subtitle")
                    if not link_elem:
                        continue
                    href = link_elem.get("href", "")
                    title = link_elem.get_text(strip=True)
                    inferred_arc = self._extract_arc_number(title, allow_bare_digits=False) or current_arc_num
                    if inferred_arc != target_arc:
                        continue
                    match = re.search(r"/(\d+)/?$", href)
                    idx = int(match.group(1)) if match else len(chapters) + 1
                    if idx in seen_indexes:
                        continue
                    seen_indexes.add(idx)
                    chapter_url = _validated_source_url(
                        urljoin(self.BASE_URL, href),
                        allowed_hosts={"ncode.syosetu.com"},
                    )
                    date_elem = element.select_one("div.p-eplist__update")
                    update_date = date_elem.get_text(strip=True) if date_elem else ""
                    chapters.append(
                        ChapterInfo(
                            index=idx,
                            title=title,
                            url=chapter_url,
                            arc_title=current_arc_title or f"第{target_arc}章",
                            arc_number=target_arc,
                            update_date=update_date,
                        )
                    )

        if not chapters:
            all_ch = await self.get_chapter_list()
            return [c for c in all_ch if c.arc_number == target_arc]

        last_main = 0
        sub_cnt = 0
        used_keys = set()
        for ch in chapters:
            ext_n = extract_syosetu_chapter_number(ch.title)
            if ext_n is not None and ext_n > 0:
                cand_k = str(ext_n)
                if cand_k in used_keys:
                    sub_cnt += 1
                    cand_k = f"{ext_n}.{sub_cnt}"
                else:
                    sub_cnt = 0
                last_main = max(last_main, ext_n)
                ch.chapter_key = cand_k
                ch.is_interlude = False
                used_keys.add(cand_k)
            else:
                ch.is_interlude = True
                if last_main == 0:
                    cand_k = "0" if "0" not in used_keys else f"0.{sub_cnt}"
                    while cand_k in used_keys:
                        sub_cnt += 1
                        cand_k = f"0.{sub_cnt}"
                    sub_cnt += 1
                else:
                    cand_k = _format_interlude_key(last_main, sub_cnt)
                    while cand_k in used_keys:
                        sub_cnt += 1
                        cand_k = _format_interlude_key(last_main, sub_cnt)
                    sub_cnt += 1
                ch.chapter_key = cand_k
                used_keys.add(cand_k)

        return chapters

    async def get_chapter_content(self, chapter_index: int) -> Chapter:
        url = f"{self.novel_url}{chapter_index}/"
        html = await self._fetch_page(url)
        soup = BeautifulSoup(html, "html.parser")

        title_elem = soup.select_one(self.SELECTORS["content_title"])
        title = title_elem.get_text(strip=True) if title_elem else f"Bölüm {chapter_index}"

        arc_elem = soup.select_one(self.SELECTORS["arc_info"])
        arc_title = arc_elem.get_text(strip=True) if arc_elem else ""
        arc_number = self._extract_arc_number(arc_title)

        body = soup.select_one(self.SELECTORS["content_body"])
        if not body:
            raise ContentParseError(self.SELECTORS["content_body"], f"Bölüm içeriği ayrıştırılamadı: {url}")

        paragraphs: List[str] = []
        for p in body.select("p"):
            raw_p = p.get_text(strip=True)
            if not raw_p:
                continue
            if not is_meaningful_paragraph(raw_p):
                if paragraphs and paragraphs[-1] != "* * *":
                    paragraphs.append("* * *")
                continue
            paragraphs.append(raw_p)

        while paragraphs and paragraphs[-1] == "* * *":
            paragraphs.pop()

        if not paragraphs:
            raise ContentParseError(
                self.SELECTORS["content_paragraph"],
                f"Syosetu bölümünde paragraf bulunamadı: {url}",
            )

        preface_elem = soup.select_one(self.SELECTORS["preface"])
        preface = preface_elem.get_text(strip=True) if preface_elem else ""

        postscript_elem = soup.select_one(self.SELECTORS["postscript"])
        postscript = postscript_elem.get_text(strip=True) if postscript_elem else ""

        chapter = Chapter(
            index=chapter_index,
            title=title,
            arc_title=arc_title,
            arc_number=arc_number,
            url=url,
            paragraphs=paragraphs,
            preface=preface,
            postscript=postscript,
            source_type="syosetu",
        )

        self.logger.info(f"Bölüm {chapter_index} çekildi: '{title}' ({len(paragraphs)} paragraf)")
        return chapter


class WCTScraper:
    """Witch Cult Translations asenkron bölüm kazıyıcı."""

    DEFAULT_BASE_URL = "https://witchculttranslation.com"

    CREDIT_KEYWORDS = (
        "translated by",
        "proofread by",
        "edited by",
        "tl by",
        "source:",
        "special thanks",
        "art by",
        "colored by",
        "audio by",
    )

    SEPARATOR_CHARS = set("※*―-–—~_=+◇◈◆△▼▲▽○●◎☆★ \t\u3000\xa0\u200b")
    TN_PATTERN = re.compile(r"\[(?:T/N|TN|Translator's Note):?\s*([^\]]+)\]", re.IGNORECASE)
    CHAPTER_LINK_PATTERN = re.compile(r"\b(?:Chapter|Ch\.?)\s*(\d+)", re.IGNORECASE)

    _toc_cache_lock = threading.Lock()
    _toc_cache: Dict[Tuple[str, int], Tuple[float, Dict[str, str]]] = {}
    _TOC_CACHE_TTL = 300.0

    def __init__(
        self,
        base_url: Optional[str] = None,
        delay_between_requests: float = 1.0,
        max_retries: int = 3,
        user_agent: Optional[str] = None,
        cancel_event=None,
        log=None,
    ):
        self.base_url = _validated_source_url(
            (base_url or self.DEFAULT_BASE_URL).rstrip("/"),
            allowed_hosts={"witchculttranslation.com"},
        )
        self.logger = logger if log is None else log
        self.cancel_event = cancel_event
        self.delay = delay_between_requests
        self.max_retries = max_retries
        self.user_agent = user_agent or (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/126.0.0.0 Safari/537.36"
        )

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        pass

    async def _fetch_html(self, url: str) -> str:
        return await _fetch_with_retry(
            url,
            user_agent=self.user_agent,
            max_retries=self.max_retries,
            delay=self.delay,
            cancel_event=self.cancel_event,
            log=self.logger,
            label="WCT",
        )

    async def fetch_arc_toc_with_titles(self, arc_number: int) -> List[ChapterInfo]:
        """
        WCT Arc sayfasındaki tüm ana bölümleri, 75B gibi harfli bölümleri ve
        özel başlıklı ara bölümleri (X.5) eksiksiz yakalar.
        """
        toc_url = f"{self.base_url}/arc-{arc_number}/"
        try:
            html = await self._fetch_html(toc_url)
        except PageNotFoundError:
            raise SourceNotAvailableError("wct", f"Arc {arc_number} WCT indeks sayfası bulunamadı.")

        soup = BeautifulSoup(html, "html.parser")
        content_div = soup.find("div", class_="entry-content")
        if not content_div:
            raise ContentParseError("div.entry-content", f"WCT Arc {arc_number} indeks alanı bulunamadı.")

        infos: List[ChapterInfo] = []
        seen_keys = set()
        seen_urls = set()
        last_main_ch = 0
        interlude_sub = 0

        for link in content_div.find_all("a", href=True):
            href = link["href"].strip()
            # Inline markup may split one token (e.g. Chapter 9 + 9 or 75 + B).
            text = re.sub(r"\s+", " ", link.get_text("", strip=False)).strip()
            low_text = text.lower()
            low_href = href.lower()

            if not text or any(
                ext in low_href
                for ext in (".pdf", ".epub", "mega.nz", "drive.google", "#", "patreon.com", "ko-fi.com", "paypal", "discord", "twitter.com")
            ):
                continue
            if any(
                skip_w in low_text
                for skip_w in ("pdf", "epub", "compilation", "donate", "table of contents", "arc 1", "arc 2", "arc 3", "arc 4", "arc 5", "arc 6")
            ) and f"arc {arc_number}" not in low_text:
                continue

            try:
                chapter_url = urljoin(self.base_url + "/", href)
                _validated_source_url(chapter_url, allowed_hosts={"witchculttranslation.com"})
            except Exception:
                continue

            norm_url = chapter_url.rstrip("/")
            if norm_url in seen_urls:
                continue

            parent_text = ""
            if link.parent and link.parent.name in ("p", "li", "td", "h3", "h4"):
                parent_text = link.parent.get_text("", strip=False)
                if "\n" in parent_text:
                    for p_line in parent_text.splitlines():
                        if text in p_line:
                            parent_text = p_line.strip()
                            break
                parent_text = re.sub(r"\s+", " ", parent_text).strip()
                parent_text = re.sub(r"\s*\((?:PDF|EPUB|Audio|Download).*?\)", "", parent_text, flags=re.I).strip()

            full_candidate = (
                parent_text
                if (parent_text and len(parent_text) > len(text) and len(parent_text) < 140
                    and len(re.findall(r"\b(?:Chapter|Ch\.?)\s*\d", parent_text, re.I)) <= 1)
                else text
            )

            ch_key: Optional[str] = None
            is_inter = False

            # 1. Açık Bölüm Numarası (Chapter 75, Chapter 75B, Chapter 11.5 vb.)
            m_num = re.search(
                r"\b(?:Chapter|Ch\.?)\s*(\d+(?:\.\d+)?[A-Za-z]?)(?![0-9])",
                full_candidate,
                re.IGNORECASE,
            )
            if not m_num:
                m_num = re.search(r"chapter-(\d+(?:[.-]\d+)?[a-z]?)(?![0-9a-z])", low_href)

            if m_num:
                raw_token = m_num.group(1).replace("-", ".")
                ch_key = normalize_chapter_key(raw_token)
                if ch_key in seen_keys:
                    raise ContentParseError('WCT fihristi', f'Aynı bölüm kimliğinde farklı URL: {ch_key}')
                identity = ChapterKey.parse(ch_key)
                if not identity.suffix and identity.number > 0:
                    last_main_ch = identity.number
                    interlude_sub = 0
                    is_inter = False
                else:
                    is_inter = True
            elif "prologue" in low_text or "prologue" in low_href:
                ch_key = "0" if "0" not in seen_keys else f"0.{interlude_sub + 1}"
                interlude_sub += 1
                is_inter = True
            elif (
                any(k in low_text or k in low_href for k in ("interlude", "side-chapter", "extra", "epilogue", "afterword"))
                or re.search(r"/20\d\d/\d\d/\d\d/", low_href)
            ):
                # WCT'de tarihli (/2022/05/14/...) bir hikaye linkiyse ve Chapter X yazmıyorsa bu bir Ara Bölümdür!
                is_inter = True
                if last_main_ch == 0:
                    ch_key = "0" if "0" not in seen_keys else f"0.{interlude_sub + 1}"
                else:
                    cand_k = _format_interlude_key(last_main_ch, interlude_sub)
                    while cand_k in seen_keys:
                        interlude_sub += 1
                        cand_k = _format_interlude_key(last_main_ch, interlude_sub)
                    ch_key = cand_k
                interlude_sub += 1

            if ch_key is not None and ch_key not in seen_keys:
                seen_keys.add(ch_key)
                seen_urls.add(norm_url)

                raw_line = re.sub(r"^\s*Arc\s*\d+\s*[–\-:,]?\s*", "", full_candidate, flags=re.I).strip()
                m_sub = re.match(
                    r"^(?:Chapter|Ch\.?)\s*\d+(?:\.\d+)?[A-Za-z]?\s*(?:[–—:]|\s+-\s+)?\s*(.*)$",
                    raw_line,
                    flags=re.I,
                )
                if m_sub:
                    sub_name = m_sub.group(1).strip().strip('“”"')
                    display_title = f"Chapter {ch_key}: {sub_name}" if sub_name else f"Chapter {ch_key}"
                else:
                    clean_other = raw_line.strip('“”"')
                    display_title = clean_other if clean_other else f"Chapter {ch_key}"

                infos.append(
                    ChapterInfo(
                        index=len(infos) + 1,
                        title=display_title,
                        url=chapter_url,
                        arc_title=f"Arc {arc_number}",
                        arc_number=arc_number,
                        chapter_key=ch_key,
                        is_interlude=is_inter,
                    )
                )

        if infos:
            chapter_map = {info.chapter_key: info.url for info in infos}
            with self._toc_cache_lock:
                self._toc_cache[(self.base_url, arc_number)] = (time.monotonic(), chapter_map)

        return infos

    async def fetch_arc_toc(self, arc_number: int, *, force_refresh: bool = False) -> Dict[str, str]:
        cache_key = (self.base_url, arc_number)
        if not force_refresh:
            with self._toc_cache_lock:
                entry = self._toc_cache.get(cache_key)
                if entry is not None:
                    cached_at, cached_map = entry
                    if (time.monotonic() - cached_at) < self._TOC_CACHE_TTL:
                        return dict(cached_map)

        infos = await self.fetch_arc_toc_with_titles(arc_number)
        if not infos:
            raise SourceNotAvailableError("wct", f"Arc {arc_number} sayfasında geçerli HTML bölüm linki bulunamadı.")

        chapter_map: Dict[str, str] = {info.chapter_key: info.url for info in infos}
        with self._toc_cache_lock:
            self._toc_cache[cache_key] = (time.monotonic(), chapter_map)
        self.logger.info(f"WCT Arc {arc_number}: {len(chapter_map)} bölüm/ara-bölüm linki hafızaya alındı.")
        return dict(chapter_map)

    def _is_separator(self, text: str) -> bool:
        if not text:
            return True
        if all(c in self.SEPARATOR_CHARS for c in text):
            return True
        return not is_meaningful_paragraph(text)

    def _is_credit(self, text: str) -> bool:
        lowered = text.strip().lower()
        return any(k in lowered for k in self.CREDIT_KEYWORDS)

    def _is_navigation(self, p_tag: Tag) -> bool:
        text = p_tag.get_text(strip=True).lower()
        if (
            text.startswith("next:")
            or text.startswith("previous:")
            or text in ("next", "previous", "table of contents", "index")
        ):
            return True
        links = p_tag.find_all("a")
        if len(links) == 1 and len(text) < 60 and any(w in text for w in ("chapter", "next", "previous", "arc", "table of contents")):
            return True
        return False

    def parse_chapter_html(self, html: str, url: str, arc_number: int, chapter_number: int) -> Chapter:
        soup = BeautifulSoup(html, "html.parser")

        title_tag = soup.find("h1", class_="entry-title")
        raw_title = title_tag.get_text(strip=True) if title_tag else f"Arc {arc_number} Chapter {chapter_number}"

        clean_title = raw_title.strip()
        # Sadece 'Arc X Chapter Y - Title' veya 'Chapter Y: Title' başındaki前缀'i temizle, kelime içi '-' (Thirty-One) koru!
        m_clean = re.match(
            r"^(?:Arc\s*\d+\s*[–\-:,]?\s*)?(?:Chapter|Ch\.?)\s*\d+(?:\.\d+)?\s*(?:[–—:]|\s+-\s+)\s*(.+)$",
            clean_title,
            re.IGNORECASE,
        )
        if m_clean and m_clean.group(1).strip():
            clean_title = m_clean.group(1).strip().strip('“”"')

        content_div = soup.find("div", class_="entry-content")
        if not content_div:
            raise ContentParseError("div.entry-content", f"WCT bölüm metin alanı bulunamadı: {url}")

        for unwanted in content_div.find_all(["script", "style", "iframe", "noscript", "audio", "figure"]):
            unwanted.decompose()

        credits: List[str] = []
        paragraphs: List[str] = []
        translator_notes: List[str] = []

        in_story = False
        in_notes = False

        for p in content_div.find_all("p"):
            text = p.get_text(strip=True)
            if not text:
                continue

            if self._is_navigation(p):
                continue

            lowered = text.lower()

            if (
                lowered.startswith("translation note")
                or lowered.startswith("translator's note")
                or lowered.startswith("tl note")
                or lowered == "notes:"
            ):
                in_notes = True
                continue

            if in_notes:
                if is_meaningful_paragraph(text):
                    translator_notes.append(text)
                continue

            # Hikaye başlamadan önce kredileri ve sahne ayırıcılarını süz
            if not in_story:
                if self._is_credit(text):
                    credits.append(text)
                    continue
                if self._is_separator(text):
                    continue
                in_story = True

            # Hikaye başladıktan sonra gelen sahne ayırıcılarını (* * *, ※ ※ ※) koru ama AI'ya çevirtme
            if self._is_separator(text):
                if paragraphs and paragraphs[-1] != "* * *":
                    paragraphs.append("* * *")
                continue

            inline_tn = self.TN_PATTERN.findall(text)
            if inline_tn:
                translator_notes.extend(inline_tn)

            paragraphs.append(text)

        while paragraphs and (self._is_credit(paragraphs[-1]) or paragraphs[-1] == "* * *"):
            last_item = paragraphs.pop()
            if self._is_credit(last_item):
                credits.append(last_item)

        if not paragraphs:
            raise ContentParseError(
                "div.entry-content p",
                f"WCT bölümünde hikaye paragrafı bulunamadı: {url}",
            )

        return Chapter(
            index=chapter_number,
            title=clean_title,
            arc_title=f"Arc {arc_number}",
            arc_number=arc_number,
            url=url,
            paragraphs=paragraphs,
            credits=credits,
            translator_notes=translator_notes,
            source_type="wct",
        )

    async def get_chapter(self, arc_number: int, chapter_number) -> Chapter:
        toc = await self.fetch_arc_toc(arc_number)
        ch_key = normalize_chapter_key(chapter_number)
        if ch_key not in toc:
            toc = await self.fetch_arc_toc(arc_number, force_refresh=True)
        if ch_key not in toc:
            raise PageNotFoundError(
                f"WCT Arc {arc_number} Chapter {ch_key}",
                "Bölüm WCT fihristinde bulunamadı."
            )

        chapter_url = toc[ch_key]
        html = await self._fetch_html(chapter_url)
        int_idx = ChapterKey.parse(ch_key).number
        chapter = self.parse_chapter_html(html, chapter_url, arc_number, int_idx)
        chapter.chapter_key = ch_key
        chapter.is_interlude = ("." in ch_key or ch_key == "0")

        self.logger.info(f"WCT Bölüm çekildi: Arc {arc_number} Bölüm {ch_key} - '{chapter.title}' ({len(chapter.paragraphs)} paragraf)")
        return chapter
