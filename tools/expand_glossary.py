"""
EMT Translator - Bağlamlı ve Doğrulanmış Sözlük Genişletici (Deep Glossary Expander v3)

Özellikler:
- KIVY_NO_ARGS=1 ile tüm CLI argümanlarını sorunsuz çalıştırır.
- Fandom Wiki alt kategorileri + AniList karakter madenciliği.
- WCT ve Syosetu bölümlerinden TAM Arc taraması (--max-chapters 0 = tüm bölümler)
  ve /tmp altında disk önbelleği ile kesintiden hızlı devam.
- Her terim adayı için frekans (kaç farklı bölümde ve toplam kaç kez geçtiği) +
  gerçek 2-3 bağlam cümlesi toplar; tekil gürültüyü ve sıradan kelimeleri eler.
- Gemini'ye bağlam cümleleriyle birlikte gider; modele reddetme hakkı ("keep": false)
  ve güven derecesi ("confidence": "high") şartı koşar.
- Yazmadan önce 4 katmanlı güvenlik duvarı + clean_glossary kalite denetçisinden geçirir.
"""

from __future__ import annotations

import os

# Kivy'nin komut satırı argümanlarını (--mine-chapters vb.) yutmasını ve ~/.kivy yazmasını engelle!
os.environ["KIVY_NO_ARGS"] = "1"
os.environ.setdefault("KIVY_NO_CONSOLELOG", "1")
os.environ.setdefault("KIVY_HOME", os.path.join(os.environ.get("TMPDIR", "/tmp"), "emt-kivy-home"))

import argparse
import asyncio
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import sys
import tempfile
import time
from typing import Dict, List, Optional, Set, Tuple
import urllib.error
import urllib.parse
import urllib.request

ROOT_DIR = Path(__file__).resolve().parent.parent
LIBS_DIR = ROOT_DIR / "libs"
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
if LIBS_DIR.exists() and str(LIBS_DIR) not in sys.path:
    sys.path.insert(0, str(LIBS_DIR))

from src.api_manager import APIKeyManager
from src.chapter_identity import chapter_sort_key
from src.config import get_config
from src.exceptions import APIBudgetError, APIHTTPError, RateLimitError
from src.gemini_client import GeminiClient, extract_text
from src.glossary import (
    AUTO_STOPWORDS_EN,
    AUTO_STOPWORDS_JP,
    _CJK_CHAR_RE,
    _LATIN_KEY_RE,
    is_valid_glossary_term,
)
from src.rate_limiter import RateLimiter
from src.scraper import SyosetuScraper, WCTScraper
from src.tls import create_verified_context
from tools.clean_glossary import (
    BAD_CHARACTER_JP,
    BAD_CHARACTER_WORDS,
    COMMON_EN_STOPWORDS,
    COMMON_JP_STOPWORDS,
    audit_glossary_data,
    is_corrupted_or_sentence_key,
)

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
)

DEFAULT_CACHE_DIR = Path(tempfile.gettempdir()) / "emt-glossary-mine-cache"

WIKI_ROOT_CATEGORIES: List[Tuple[str, str]] = [
    ("Category:Characters", "characters"),
    ("Category:Locations", "locations"),
    ("Category:Terminology", "terms"),
    ("Category:Organizations", "terms"),
    ("Category:Groups", "terms"),
    ("Category:Events", "terms"),
    ("Category:Items", "terms"),
    ("Category:Weapons", "terms"),
    ("Category:Meteor", "terms"),
    ("Category:Species", "terms"),
    ("Category:Races", "terms"),
    ("Category:Magic", "abilities"),
    ("Category:Authorities", "abilities"),
    ("Category:Divine_Protections", "abilities"),
    ("Category:Spells", "abilities"),
    ("Category:Curses", "abilities"),
    ("Category:Abilities", "abilities"),
]

ANILIST_MEDIA_IDS = [85737, 21355, 108632, 119661, 163134]

# İngilizce cümle başında büyük harfle gelip özel isim gibi görünebilen genel kelimeler
EXTRA_EN_TITLECASE_STOPWORDS: Set[str] = {
    "that", "this", "these", "those", "there", "their", "they", "them", "then",
    "what", "when", "where", "which", "while", "whose", "whom", "with", "within",
    "without", "would", "could", "should", "might", "must", "shall", "will",
    "have", "been", "being", "were", "your", "ours", "hers", "himself", "herself",
    "itself", "themselves", "myself", "yourself", "someone", "anyone", "everyone",
    "nobody", "nothing", "something", "anything", "everything", "somewhere",
    "nowhere", "everywhere", "somehow", "anyhow", "anyway", "besides", "beyond",
    "despite", "except", "inside", "outside", "towards", "toward", "through",
    "throughout", "underneath", "against", "across", "along", "among", "around",
    "behind", "beneath", "beside", "between", "during", "following", "including",
    "regarding", "since", "until", "unless", "whereas", "whether", "though",
    "although", "because", "before", "after", "still", "never", "always", "often",
    "sometimes", "usually", "almost", "already", "enough", "quite", "rather",
    "really", "actually", "perhaps", "maybe", "suddenly", "finally", "meanwhile",
    "however", "therefore", "moreover", "furthermore", "otherwise", "instead",
    "indeed", "anyways", "well", "wait", "stop", "look", "listen", "come", "here",
    "yeah", "okay", "sure", "fine", "good", "great", "right", "wrong", "true",
    "false", "sorry", "please", "thank", "thanks", "hello", "goodbye", "hey",
    "hmm", "huh", "ugh", "whoa", "gasp", "sigh", "damn", "hell", "shut", "move",
    "hold", "keep", "take", "give", "make", "know", "think", "feel", "seem",
    "want", "need", "like", "just", "only", "even", "also", "back", "down",
    "over", "away", "into", "onto", "from", "upon", "about", "after", "again",
    "once", "twice", "many", "much", "more", "most", "some", "such", "each",
    "every", "either", "neither", "both", "other", "another", "same", "different",
    "next", "last", "first", "second", "third", "fourth", "fifth", "sixth",
    "seventh", "eighth", "ninth", "tenth", "zero", "hundred", "thousand", "million",
    "translation", "translator", "proofreader", "editor", "edited", "translated",
    "previous", "chapter", "interlude", "prologue", "epilogue", "summary", "credit",
    "credits", "patreon", "discord", "twitter", "reddit", "support", "release",
    "witch", "cult", "translations", "english", "japanese", "turkish", "volume",
    "light", "novel", "web", "series", "author", "tappei", "nagatsuki",
}

BATCH_SYSTEM_PROMPT = """Sen "Re:Zero kara Hajimeru Isekai Seikatsu" serisi konusunda uzman Baş Terminoloji Editörüsün.
Sana JSON dizisi halinde Re:Zero Wiki veya WCT/Syosetu bölümlerinden çıkarılmış aday terimler (en, jp, cat, freq, chapters ve bölümden gerçek örnek bağlam cümleleri "contexts") verilecek.

GÖREVİN:
Her aday için ÖNCE bunun gerçekten Re:Zero evrenine özgü bir özel isim/mekan/yetenek/resmi terim olup olmadığını bağlam cümlelerinden denetlemek, ardından YALNIZCA kesin olanları Türkçeye çevirmektir.

KESİN RET KURALLARI ("keep": false yap — en ufak şüphen varsa reddet!):
1. Sıradan günlük Japonca/İngilizce kelimeleri, meslekleri, fiilleri, sıfatları, zamirleri, deyimleri, metaforları ve genel kavramları ASLA kabul etme — 『...』 köşeli tırnağı içinde geçse bile!
   Örnek KESİN RED: "割り物", "無音", "迷子", "決壊", "花嫁", "支持者", "反逆者", "差別主義者", "冷血漢", "愛息", "愛娘", "司書", "幸運", "無敵", "謀反", "転移", "人誑し", "奈落", "剣技", "魔女", "騎士", "魔法", "戦士", "怪物", "Gold", "Fang", "Chapter", "Interlude", "Soldier", "Captain".
2. Cümleleri, diyalogları, ünlemleri, saygı ekli varyantları ("オットーくん", "姫さん") veya yarım kalmış tamlamaları ("... of", "殺人は") ASLA kabul etme.
3. Bağlam yetersizse veya terimin Re:Zero'daki özel anlamı bağlamdan netleşmiyorsa "keep": false veya "confidence": "low" döndür; asla sözlükten rastgele genel anlam uydurma!
4. İngilizce veya Japonca kaynak metindeki genel sıfat/fiil cümle başlarını ("However", "Suddenly", "Wait", "Someone") ASLA kabul etme.
5. YARIM PARÇA VE ÇİFTLEME YASAĞI:
   - Aday terim, bağlamdaki daha uzun bir özel ismin/tamlamanın yalnızca yarım parçasıysa (Örn: "Crystal Palace" yerine "Crystal", "Book of the Dead" yerine "Dead"/"Book", "Return by Death" yerine "Return", "Divine Protection" yerine "Protection", "First-Class General" yerine "Class" veya "Class Arakiya", "O'Connell" yerine "Connell") KESİNLİKLE "keep": false yap! Tek kelimelik bir adaya ASLA tam tamlamanın çevirisini yazma!
   - Japonca özel yer/canavar/eşya adının kendisinde "山/城/谷/虫" yoksa Türkçe çevirisine fazladan "Dağı/Kalesi/Vadisi/Böceği" EKLEME (Örn: "パルゾア" -> "Palzoa", "パルゾア山" -> "Palzoa Dağı"; aksi halde "Palzoa Dağı Dağı" çiftlemesi oluşur!).

KABUL VE ÇEVİRİ KURALLARI ("keep": true, "confidence": "high"):
1. "characters" (Karakter İsimleri ve Lakap/İsimler):
   - Özel karakter isimlerini ASLA Türkçeleştirme, standart Romaji/İngilizce yazılışını koru (Örn: "Subaru Natsuki", "Vincent Vollachia", "Cecilus Segmunt", "Yorna Mishigure", "Arakiya", "Todd Fang", "Aldebaran", "Petra Leyte", "Ezzo Cadner", "Heinkel Astrea", "Rom", "Felt").
   - Sadece Japonca ("jp") verilmiş özel karakter adıysa doğru Romaji karşılığını yaz.
2. "locations" (Mekanlar, Şehirler, Ülkeler, Kaleler, Bölgeler):
   - Özel yer adlarını koru, coğrafi/kurumsal parçaları Türkçeye çevir (Örn: "Priestella", "Lupgana", "Chaosflame", "Guaral", "Garkla", "Pleiades Watchtower" -> "Pleiades Gözetleme Kulesi", "Vollachia Empire" -> "Vollachia İmparatorluğu").
3. "abilities" (Büyüler, Otoriteler, İlahi Korumalar, Kılıç Teknikleri, Lanetler):
   - "Divine Protection of ..." / "...の加護" -> "... İlahi Koruması"
   - "Authority of ..." / "...の権能" -> "... Otoritesi"
   - Özel büyü isimlerini (Al Shamak, El Huma, Ul Goa, Jiwald, Murak, Minya, Ol Shamak, Al Clarista vb.) koru.
4. "terms" (Resmi Unvanlar, Kurumlar, Irklar, Özel Eşyalar, Tarihsel Olaylar, Büyülü Canavarlar):
   - Kanonik Re:Zero Türkçe terminolojisine %100 sadık kal:
     * Divine General / 神将 -> İlahi General (Nine Divine Generals / 九神将 -> Dokuz İlahi General)
     * Sin Archbishop / 大罪司教 -> Günah Başpiskoposu
     * Witch Factor / 魔女因子 -> Cadı Faktörü | Witch Cult / 魔女教 -> Cadı Tarikatı
     * Great Spirit / 大精霊 -> Büyük Ruh | Stargazer / 星詠み -> Yıldız Gözlemcisi
     * Observer / 観る者 -> Gözlemci | Great Disaster / 大災 -> Büyük Felaket
     * Sword Saint / 剣聖 -> Kılıç Azizi | Sword Demon / 剣鬼 -> Kılıç Şeytanı | Sword Wolf / 剣狼 -> Kılıç Kurdu
     * Mabeast / 魔獣 -> Büyülü Canavar | Metia / 魔導具 -> Metia
     * Pride / 傲慢 -> Kibir | Vainglory / Vanity / 虚飾 -> Kibirbazlık | Gluttony / 暴食 -> Oburluk
     * Greed / 強欲 -> Açgözlülük | Sloth / 怠惰 -> Tembellik | Wrath / 憤怒 -> Öfke | Lust / 色欲 -> Şehvet | Envy / 嫉妬 -> Kıskançlık | Melancholy / 憂鬱 -> Melankoli
     * Viscount -> Vikont, Marquis -> Marki, Duke -> Dük, Count -> Kont, Baron -> Baron
   - Türkçe karşılıkta ASLA İngilizce unvan/kelime ("Viscount", "Incident", "Rebellion", "Battle of") veya Japonca karakter bırakma.
   - Adayın kategorisi yanlış geldiyse doğru "cat" alanını ("characters", "locations", "abilities", "terms") sen düzelt.

ÇIKTI FORMATI (YALNIZCA geçerli JSON nesnesi):
{"items": [{"id": 0, "keep": true, "cat": "characters|locations|abilities|terms", "tr": "...", "confidence": "high|medium|low"}]}
Reddedilenler için {"id": 1, "keep": false} yazabilir veya tamamen atlayabilirsin."""


def _http_get_json(url: str, timeout: float = 25.0) -> dict:
    ctx = create_verified_context()
    req = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, context=ctx, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _http_post_json(url: str, payload: dict, timeout: float = 25.0) -> dict:
    ctx = create_verified_context()
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "User-Agent": USER_AGENT,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, context=ctx, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def clean_wiki_title(title: str) -> str:
    cleaned = re.sub(r"\s*\([^)]*\)\s*$", "", title).strip()
    if "/" in cleaned:
        cleaned = cleaned.split("/")[0].strip()
    return cleaned


def extract_kanji_from_wikitext(wikitext: str) -> List[str]:
    """MediaWiki Infobox şablonundan |kanji=, |japanese= ve {{nihongo|...}} değerlerini ayıklar."""
    if not wikitext:
        return []
    found_kanjis: List[str] = []

    for match in re.finditer(
        r"\|\s*(?:kanji|japanese|jp|jname|name_jp)\s*=\s*([^\n|{}]+)",
        wikitext,
        re.IGNORECASE,
    ):
        raw = match.group(1).strip()
        parts = re.split(r"<br\s*/?>|\(|（|\[|/|、|,", raw)
        for p in parts:
            clean_p = re.sub(r"'{2,}|<[^>]+>", "", p).strip()
            if re.search(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]", clean_p) and 1 <= len(clean_p) <= 25:
                if clean_p not in found_kanjis:
                    found_kanjis.append(clean_p)

    for match in re.finditer(r"\{\{[Nn]ihongo\|[^|}]*\|([^|}]+)", wikitext):
        clean_p = re.sub(r"'{2,}|<[^>]+>", "", match.group(1)).strip()
        if re.search(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]", clean_p) and 1 <= len(clean_p) <= 25:
            if clean_p not in found_kanjis:
                found_kanjis.append(clean_p)

    return found_kanjis


def expand_character_name_parts(full_en: str, native_jp: str) -> List[Tuple[str, str]]:
    """
    'Vincent Vollachia' ve 'ヴィンセント・ヴォラキア' gibi tam isimleri
    hem tam ad hem de güvenli ad/soyad parçaları olarak döndürür.
    Sıradan İngilizce kelimelerle çarpışan parçalar atlanır.
    """
    pairs: List[Tuple[str, str]] = [(full_en, native_jp)]
    en_parts = [p.strip() for p in full_en.split() if len(p.strip()) >= 3]
    jp_parts = [p.strip() for p in re.split(r"[・\s ]+", native_jp) if len(p.strip()) >= 2]

    blocked_parts = (
        {"the", "of", "and", "von", "van", "de", "saint", "witch", "king", "lord", "lady"}
        | BAD_CHARACTER_WORDS
        | AUTO_STOPWORDS_EN
        | EXTRA_EN_TITLECASE_STOPWORDS
    )
    if len(en_parts) == 2 and len(jp_parts) == 2:
        for ep, jp in zip(en_parts, jp_parts):
            if ep.lower() not in blocked_parts and jp not in BAD_CHARACTER_JP and jp not in AUTO_STOPWORDS_JP:
                pairs.append((ep, jp))
    elif len(en_parts) >= 1:
        for ep in en_parts:
            if ep.lower() not in blocked_parts and len(ep) >= 4:
                pairs.append((ep, ""))
    return pairs


def _extract_context_window(paragraph: str, term: str, radius: int = 85) -> str:
    text = (paragraph or "").strip()
    if not text:
        return ""
    pos = text.find(term)
    if pos < 0:
        pos = text.lower().find(term.lower())
    if pos < 0 or len(text) <= radius * 2:
        return text[:180]
    start = max(0, pos - radius)
    end = min(len(text), pos + len(term) + radius)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(text) else ""
    return f"{prefix}{text[start:end].strip()}{suffix}"


def _is_candidate_precheck_ok(key: str, *, strict_auto: bool = True) -> bool:
    k = key.strip()
    if not k:
        return False
    low = k.lower()
    if low in AUTO_STOPWORDS_EN or low in COMMON_EN_STOPWORDS or low in BAD_CHARACTER_WORDS:
        return False
    if low in EXTRA_EN_TITLECASE_STOPWORDS:
        return False
    if k in AUTO_STOPWORDS_JP or k in COMMON_JP_STOPWORDS or k in BAD_CHARACTER_JP:
        return False
    if is_corrupted_or_sentence_key(k, "Geçerli"):
        return False
    return is_valid_glossary_term(k, "Geçerli", strict_auto=strict_auto)


# ============== 1. ANILIST GRAPHQL KARAKTER MADENCİLİĞİ ==============

def fetch_anilist_characters() -> List[Dict]:
    print("[1/3] AniList GraphQL API üzerinden Re:Zero karakterleri ve isim parçaları çekiliyor...")
    query = """
    query ($id: Int, $page: Int) {
      Media(id: $id) {
        characters(page: $page, perPage: 50) {
          pageInfo { hasNextPage }
          nodes {
            name { full native alternative }
          }
        }
      }
    }
    """
    discovered: Dict[str, Dict] = {}

    for media_id in ANILIST_MEDIA_IDS:
        page = 1
        while True:
            try:
                resp = _http_post_json(
                    "https://graphql.anilist.co",
                    {"query": query, "variables": {"id": media_id, "page": page}},
                )
                char_data = resp.get("data", {}).get("Media", {}).get("characters", {})
                nodes = char_data.get("nodes", [])
                for node in nodes:
                    name_obj = node.get("name") or {}
                    full_en = (name_obj.get("full") or "").strip()
                    native_jp = (name_obj.get("native") or "").strip()
                    alts = name_obj.get("alternative") or []

                    if full_en and len(full_en) > 1:
                        for sub_en, sub_jp in expand_character_name_parts(full_en, native_jp):
                            key = f"{sub_en.lower()}|{sub_jp}"
                            discovered[key] = {
                                "en": sub_en,
                                "jp": sub_jp,
                                "cat": "characters",
                                "source": "anilist",
                                "contexts": [f"AniList Re:Zero character: {full_en} ({native_jp})"],
                            }

                    for alt in alts:
                        alt_clean = str(alt).strip().strip('"\'')
                        if alt_clean and 2 < len(alt_clean) < 45 and not alt_clean.isdigit():
                            if _is_candidate_precheck_ok(alt_clean, strict_auto=True):
                                discovered[f"alt|{alt_clean.lower()}"] = {
                                    "en": alt_clean,
                                    "jp": "",
                                    "cat": "terms",
                                    "source": "anilist",
                                    "contexts": [f"Alternative title/alias of {full_en}: {alt_clean}"],
                                }

                if not char_data.get("pageInfo", {}).get("hasNextPage"):
                    break
                page += 1
                time.sleep(0.35)
            except Exception as exc:
                print(f"  [Uyarı] AniList (Media {media_id}, Sayfa {page}) atlandı: {exc}")
                break

    print(f"  ✓ AniList'ten {len(discovered)} karakter, ad/soyad parçası ve unvan toplandı.")
    return list(discovered.values())


# ============== 2. RE:ZERO FANDOM WIKI DERİN (ALT KATEGORİLİ) MADENCİLİK ==============

def fetch_fandom_wiki_terms(max_depth: int = 2) -> List[Dict]:
    print(f"[2/3] Re:Zero Fandom Wiki API derin taraması başlatıldı (Alt kategori derinliği: {max_depth})...")
    base_api = "https://rezero.fandom.com/api.php"
    page_to_cat: Dict[str, str] = {}
    visited_cats: Set[str] = set()

    def crawl_category(cat_title: str, target_cat: str, depth: int):
        if cat_title in visited_cats or depth > max_depth:
            return
        visited_cats.add(cat_title)

        cmcontinue = None
        subcats_to_visit: List[str] = []

        while True:
            params = {
                "action": "query",
                "list": "categorymembers",
                "cmtitle": cat_title,
                "cmtype": "page|subcat",
                "cmlimit": "500",
                "format": "json",
            }
            if cmcontinue:
                params["cmcontinue"] = cmcontinue

            url = f"{base_api}?{urllib.parse.urlencode(params)}"
            try:
                data = _http_get_json(url)
                members = data.get("query", {}).get("categorymembers", [])
                for m in members:
                    ns = m.get("ns", 0)
                    title = m.get("title", "").strip()
                    if not title:
                        continue
                    if ns == 14 and depth < max_depth:
                        low_t = title.lower()
                        if not any(
                            skip in low_t
                            for skip in ("image", "chapter", "volume", "episode", "music", "song", "gallery", "stub", "user", "template")
                        ):
                            subcats_to_visit.append(title)
                    elif ns == 0:
                        if not title.startswith(("List of", "Re:Zero", "Volume ", "Arc ", "Chapter ")):
                            page_to_cat.setdefault(title, target_cat)

                cmcontinue = data.get("continue", {}).get("cmcontinue")
                if not cmcontinue:
                    break
            except Exception:
                break

        for subcat in subcats_to_visit:
            crawl_category(subcat, target_cat, depth + 1)

    for root_cat, target_cat in WIKI_ROOT_CATEGORIES:
        crawl_category(root_cat, target_cat, depth=0)

    titles = list(page_to_cat.keys())
    print(f"  ✓ Wiki'de {len(visited_cats)} alt kategori tarandı ve {len(titles)} benzersiz madde bulundu!")
    print("  -> Sayfaların içeriklerindeki Japonca (Kanji) karşılıkları ve özetleri ayıklanıyor...")

    results: List[Dict] = []
    chunk_size = 25
    for i in range(0, len(titles), chunk_size):
        batch_titles = titles[i : i + chunk_size]
        params = {
            "action": "query",
            "prop": "revisions",
            "rvprop": "content",
            "rvslots": "main",
            "titles": "|".join(batch_titles),
            "format": "json",
        }
        url = f"{base_api}?{urllib.parse.urlencode(params)}"
        try:
            data = _http_get_json(url, timeout=30.0)
            pages = data.get("query", {}).get("pages", {})
            for p_obj in pages.values():
                raw_title = p_obj.get("title", "")
                clean_en = clean_wiki_title(raw_title)
                if not clean_en or len(clean_en) < 2:
                    continue
                cat = page_to_cat.get(raw_title, "terms")
                wikitext = ""
                revs = p_obj.get("revisions", [])
                if revs:
                    wikitext = revs[0].get("slots", {}).get("main", {}).get("*", "") or revs[0].get("*", "")
                kanjis = extract_kanji_from_wikitext(wikitext)
                primary_jp = kanjis[0] if kanjis else ""
                # Wiki sayfasından ilk temiz açıklama satırını bağlam olarak çıkar
                lead = re.sub(r"\{\{[^{}]*\}\}", "", wikitext[:1200])
                lead = re.sub(r"\[\[(?:[^|\]]+\|)?([^\]]+)\]\]", r"\1", lead)
                lead = re.sub(r"'{2,}|<[^>]+>|\s+", " ", lead).strip()[:170]
                ctx_list = [f"Re:Zero Wiki ({cat}): {clean_en} — {lead}"] if lead else [f"Re:Zero Wiki ({cat}): {clean_en}"]

                if cat == "characters":
                    for sub_en, sub_jp in expand_character_name_parts(clean_en, primary_jp):
                        results.append({"en": sub_en, "jp": sub_jp, "cat": "characters", "source": "wiki", "contexts": ctx_list})
                else:
                    results.append({"en": clean_en, "jp": primary_jp, "cat": cat, "source": "wiki", "contexts": ctx_list})
                    for extra_jp in kanjis[1:]:
                        results.append({"en": clean_en, "jp": extra_jp, "cat": cat, "source": "wiki", "contexts": ctx_list})
        except Exception:
            for raw_title in batch_titles:
                clean_en = clean_wiki_title(raw_title)
                if clean_en:
                    results.append({
                        "en": clean_en, "jp": "", "cat": page_to_cat.get(raw_title, "terms"),
                        "source": "wiki", "contexts": [f"Re:Zero Wiki page: {clean_en}"],
                    })

        if (i // chunk_size) % 8 == 0 and i > 0:
            print(f"    ... {i}/{len(titles)} Wiki sayfası işlendi ({len(results)} terim çifti üretildi).")

    print(f"  ✓ Wiki taraması tamamlandı (Toplam {len(results)} terim/kanji adayı).")
    return results


# ============== 3. WCT & SYOSETU TAM ARC BAĞLAMLI BÖLÜM MADENCİLİĞİ ==============

_WCT_SPECIAL_RE = re.compile(
    r"(?<![A-Za-zÀ-ÖØ-öø-ÿ'\-’])\b((?:Divine Protection of|Authority of|Sin Archbishop of|Book of|Sword|Great|Sacred|"
    r"Imperial|Nine Divine|Prime|Star|Witch of|Dragon|Spirit|General|Emperor|Observer|"
    r"Stargazer|Shudrak|Shudraq|Vollachia|Vollachian|Kararagi|Lugunica|Lugunican|Gusteko|Gustekan|"
    r"House|Kingdom of|Empire of|City of|Order of|Knight of|Witch Cult|Dragonkin)"
    r"[A-Za-zÀ-ÖØ-öø-ÿ'\-]*(?:\s+(?:of|the|van|von|de|[A-Z][a-zÀ-ÖØ-öø-ÿ'\-]+)){0,4})\b"
)
_WCT_PROPER_MULTI_RE = re.compile(
    r"(?<![A-Za-zÀ-ÖØ-öø-ÿ'\-’])\b([A-Z][a-zÀ-ÖØ-öø-ÿ'’]{2,16}(?:\s+(?:van|von|de|of|the|[A-Z][a-zÀ-ÖØ-öø-ÿ'’]{2,16})){1,3})\b"
)
_WCT_PROPER_SINGLE_RE = re.compile(r"(?<![A-Za-zÀ-ÖØ-öø-ÿ'\-’])\b([A-Z][a-zÀ-ÖØ-öø-ÿ]{3,16})\b(?![\-’'])")

_JP_BRACKET_RE = re.compile(r"『([^』]{2,14})』")
_JP_KATAKANA_RE = re.compile(r"[\u30a1-\u30faー・]{3,14}")
_JP_KANJI_DOMAIN_RE = re.compile(
    r"([\u4e00-\u9fff]{1,6}(?:の加護|の権能|の大罪司教|の魔女|神将|剣聖|剣鬼|剣狼|陽剣|魔剣|聖女|魔女教|"
    r"騎士団|帝国|王国|公爵|伯爵|子爵|男爵|将軍|皇子|皇女|族長|族|教会|監視塔|要塞|城塞))"
)


def _read_chapter_cache(cache_dir: Path, cache_key: str) -> Optional[List[str]]:
    path = cache_dir / f"{cache_key}.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [str(p) for p in data]
    except Exception:
        return None
    return None


def _write_chapter_cache(cache_dir: Path, cache_key: str, paragraphs: List[str]) -> None:
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        path = cache_dir / f"{cache_key}.json"
        path.write_text(json.dumps(paragraphs, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _extract_wct_candidates_from_chapter(
    paragraphs: List[str],
    existing_keys_lower: Set[str],
) -> Dict[str, Tuple[int, str, List[str]]]:
    """Tek bir WCT bölümünden (frekans, kategori, örnek_bağlamlar) haritası üretir."""
    counts: Counter = Counter()
    cats: Dict[str, str] = {}
    contexts: Dict[str, List[str]] = defaultdict(list)

    def _record(raw_phrase: str, para: str, default_cat: str):
        phrase = raw_phrase.strip(" .,:;\"'“”‘’()[]")
        low_p = phrase.lower()
        if low_p.startswith(("the ", "a ", "an ", "in ", "on ", "of ")):
            phrase = phrase.split(" ", 1)[1].strip()
            low_p = phrase.lower()
        if not phrase or low_p in existing_keys_lower:
            return
        if not _is_candidate_precheck_ok(phrase, strict_auto=True):
            return
        counts[phrase] += 1
        cats.setdefault(phrase, default_cat)
        if len(contexts[phrase]) < 2:
            win = _extract_context_window(para, phrase)
            if win and win not in contexts[phrase]:
                contexts[phrase].append(win)

    for para in paragraphs:
        if not para or len(para) < 8:
            continue
        for m in _WCT_SPECIAL_RE.findall(para):
            cat = "abilities" if ("Protection" in m or "Authority" in m) else "terms"
            _record(m, para, cat)
        for m in _WCT_PROPER_MULTI_RE.findall(para):
            _record(m, para, "terms")
        # Tekil büyük harfli kelimelerde cümle başı yanlış pozitiflerini azalt:
        # Cümle içindeki (başı hariç) geçişleri say.
        inner = para[1:] if len(para) > 1 else ""
        for match in _WCT_PROPER_SINGLE_RE.finditer(inner):
            start_pos = match.start()
            # Nokta/soru/ünlem/tırnak hemen sonrasını (cümle başı) atla
            prev_slice = inner[max(0, start_pos - 3) : start_pos]
            if re.search(r'[.!?:"“『「\n]\s*$', prev_slice):
                continue
            _record(match.group(1), para, "characters")

    return {k: (cnt, cats[k], contexts[k]) for k, cnt in counts.items()}


def _extract_syosetu_candidates_from_chapter(
    paragraphs: List[str],
    existing_keys_lower: Set[str],
) -> Dict[str, Tuple[int, str, List[str]]]:
    """Tek bir Syosetu bölümünden (frekans, kategori, örnek_bağlamlar) haritası üretir."""
    counts: Counter = Counter()
    cats: Dict[str, str] = {}
    contexts: Dict[str, List[str]] = defaultdict(list)

    def _record(raw_term: str, para: str, default_cat: str):
        # Sondaki katakana uzatma işareti 'ー' (Örn: オットー, クーゲルシュライバー) ASLA kırpılmamalı!
        term = raw_term.lstrip("・ー \u3000").rstrip("・ \u3000")
        if not term or term.lower() in existing_keys_lower:
            return
        if not _is_candidate_precheck_ok(term, strict_auto=True):
            return
        counts[term] += 1
        cats.setdefault(term, default_cat)
        if len(contexts[term]) < 2:
            win = _extract_context_window(para, term)
            if win and win not in contexts[term]:
                contexts[term].append(win)

    for para in paragraphs:
        if not para or len(para) < 4:
            continue
        seen_in_para: Set[str] = set()
        for m in _JP_BRACKET_RE.findall(para):
            cat = "abilities" if ("加護" in m or "権能" in m or "剣" in m) else "terms"
            key = m.lstrip("・ー \u3000").rstrip("・ \u3000")
            if key and key not in seen_in_para:
                seen_in_para.add(key)
                _record(key, para, cat)
        for m in _JP_KANJI_DOMAIN_RE.findall(para):
            cat = "abilities" if ("加護" in m or "権能" in m) else (
                "locations" if m.endswith(("帝国", "王国", "監視塔", "要塞", "城塞")) else "terms"
            )
            key = m.lstrip("・ー \u3000").rstrip("・ \u3000")
            if key and key not in seen_in_para:
                seen_in_para.add(key)
                _record(key, para, cat)
        for m in _JP_KATAKANA_RE.findall(para):
            key = m.lstrip("・ー \u3000").rstrip("・ \u3000")
            if key and key not in seen_in_para:
                seen_in_para.add(key)
                _record(key, para, "characters")

    return {k: (cnt, cats[k], contexts[k]) for k, cnt in counts.items()}


async def mine_live_chapters(
    arcs: List[int],
    existing_keys_lower: Set[str],
    *,
    max_chapters_per_arc: int = 0,
    min_chapters: int = 2,
    min_total_freq: int = 3,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    sources: Tuple[str, ...] = ("wct", "syosetu"),
    concurrency: int = 4,
) -> List[Dict]:
    """
    Verilen Arc'lardaki bölümleri (max_chapters_per_arc=0 -> TÜM bölümler) tarar.
    Her aday için farklı bölüm sayısı, toplam geçiş sayısı ve 2-3 örnek bağlam cümlesi üretir.
    """
    cap_label = "TÜM BÖLÜMLER" if max_chapters_per_arc <= 0 else f"Arc başına son {max_chapters_per_arc} bölüm"
    print(f"[Bölüm Madenciliği] Arc {arcs} ({cap_label}, kaynaklar={','.join(sources)}) taranıyor...")

    # key_lower -> aggregated record
    agg: Dict[str, Dict] = {}

    def _merge_chapter_hits(hits: Dict[str, Tuple[int, str, List[str]]], *, is_jp: bool, chapter_tag: str):
        for term, (cnt, cat, ctxs) in hits.items():
            agg_key = f"{'jp' if is_jp else 'en'}|{term.lower()}"
            rec = agg.get(agg_key)
            if rec is None:
                rec = {
                    "en": "" if is_jp else term,
                    "jp": term if is_jp else "",
                    "cat": cat,
                    "freq": 0,
                    "chapters": set(),
                    "contexts": [],
                    "source": "syosetu" if is_jp else "wct",
                }
                agg[agg_key] = rec
            rec["freq"] += cnt
            rec["chapters"].add(chapter_tag)
            for c in ctxs:
                if len(rec["contexts"]) < 3 and c not in rec["contexts"]:
                    rec["contexts"].append(c)

    if "wct" in sources:
        async with WCTScraper(delay_between_requests=0.2) as wct:
            sem = asyncio.Semaphore(max(1, concurrency))
            for arc in arcs:
                try:
                    toc = await wct.fetch_arc_toc(arc)
                    ch_keys = sorted(toc.keys(), key=chapter_sort_key)
                    if max_chapters_per_arc > 0:
                        ch_keys = ch_keys[-max_chapters_per_arc:]
                    print(f"  -> WCT Arc {arc}: {len(ch_keys)} bölüm taranıyor...")
                    done = 0

                    async def _fetch_wct(ck: str):
                        nonlocal done
                        cache_key = f"wct_arc{arc}_{re.sub(r'[^A-Za-z0-9._-]', '_', str(ck))}"
                        cached = _read_chapter_cache(cache_dir, cache_key)
                        if cached is not None:
                            paras = cached
                        else:
                            async with sem:
                                ch = await wct.get_chapter(arc, ck)
                            paras = list(ch.paragraphs)
                            _write_chapter_cache(cache_dir, cache_key, paras)
                        done += 1
                        if done % 20 == 0 or done == len(ch_keys):
                            print(f"     [WCT Arc {arc}] {done}/{len(ch_keys)} bölüm okundu...")
                        return ck, paras

                    tasks = [_fetch_wct(ck) for ck in ch_keys]
                    for coro in asyncio.as_completed(tasks):
                        try:
                            ck, paras = await coro
                            hits = _extract_wct_candidates_from_chapter(paras, existing_keys_lower)
                            _merge_chapter_hits(hits, is_jp=False, chapter_tag=f"wct:{arc}:{ck}")
                        except Exception:
                            continue
                except Exception as exc:
                    print(f"  [Bilgi] WCT Arc {arc} fihristi atlandı: {exc}")

    if "syosetu" in sources:
        async with SyosetuScraper(delay_between_requests=0.25) as syo:
            sem = asyncio.Semaphore(max(1, min(concurrency, 3)))
            for arc in arcs:
                try:
                    arc_ch_infos = await syo.get_chapter_list_for_arc(arc)
                    if max_chapters_per_arc > 0:
                        arc_ch_infos = arc_ch_infos[-max_chapters_per_arc:]
                    print(f"  -> Syosetu Arc {arc}: {len(arc_ch_infos)} bölüm taranıyor...")
                    done = 0

                    async def _fetch_syo(info):
                        nonlocal done
                        cache_key = f"syo_arc{arc}_{info.index}"
                        cached = _read_chapter_cache(cache_dir, cache_key)
                        if cached is not None:
                            paras = cached
                        else:
                            async with sem:
                                ch = await syo.get_chapter_content(info.index)
                            paras = list(ch.paragraphs)
                            _write_chapter_cache(cache_dir, cache_key, paras)
                        done += 1
                        if done % 20 == 0 or done == len(arc_ch_infos):
                            print(f"     [Syosetu Arc {arc}] {done}/{len(arc_ch_infos)} bölüm okundu...")
                        return info.index, paras

                    tasks = [_fetch_syo(info) for info in arc_ch_infos]
                    for coro in asyncio.as_completed(tasks):
                        try:
                            idx, paras = await coro
                            hits = _extract_syosetu_candidates_from_chapter(paras, existing_keys_lower)
                            _merge_chapter_hits(hits, is_jp=True, chapter_tag=f"syo:{arc}:{idx}")
                        except Exception:
                            continue
                except Exception as exc:
                    print(f"  [Bilgi] Syosetu Arc {arc} taraması atlandı: {exc}")

    # Frekans ve bağlam elemesi
    qualified: List[Dict] = []
    for rec in agg.values():
        ch_count = len(rec["chapters"])
        freq = rec["freq"]
        if not rec["contexts"]:
            continue
        # En az min_chapters farklı bölümde VEYA yüksek toplam tekrar (tek uzun sahnede önemli terim)
        if ch_count < min_chapters and freq < max(min_total_freq * 2, 5):
            continue
        if freq < min_total_freq:
            continue
        qualified.append({
            "en": rec["en"],
            "jp": rec["jp"],
            "cat": rec["cat"],
            "freq": freq,
            "chapters": ch_count,
            "contexts": rec["contexts"][:3],
            "source": rec["source"],
        })

    # En sık ve en çok bölümde geçenleri öne al
    qualified.sort(key=lambda r: (r["chapters"], r["freq"]), reverse=True)
    print(f"  ✓ Bölüm madenciliği tamamlandı: {len(agg)} ham adaydan {len(qualified)} yüksek frekanslı+bağlamlı aday seçildi.")
    return qualified


# ============== 4. GEMINI BAĞLAMLI BATCH ÇEVİRİ VE BİRLEŞTİRME MOTORU ==============

def atomic_save_glossary(glossary_path: Path, data: dict):
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{glossary_path.name}.",
        suffix=".tmp",
        dir=glossary_path.parent,
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        os.replace(temp_name, glossary_path)
    finally:
        Path(temp_name).unlink(missing_ok=True)


def parse_batch_translation_response(raw_json: str) -> Dict[int, Dict[str, str]]:
    """Gemini batch yanıtını güvenli şekilde ayrıştırır; yalnız keep=True & confidence=high olanları döner."""
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_json, flags=re.IGNORECASE).strip()
    parsed = json.loads(cleaned)
    items_list = parsed.get("items", parsed) if isinstance(parsed, dict) else parsed
    result_map: Dict[int, Dict[str, str]] = {}
    if not isinstance(items_list, list):
        return result_map

    valid_cats = {"characters", "locations", "abilities", "terms"}
    for entry in items_list:
        if not isinstance(entry, dict) or "id" not in entry:
            continue
        if entry.get("keep") is False:
            continue
        conf = str(entry.get("confidence", "high")).strip().lower()
        if conf != "high":
            continue
        tr_val = str(entry.get("tr", "")).strip()
        if not tr_val:
            continue
        cat_val = str(entry.get("cat", "")).strip().lower()
        if cat_val not in valid_cats:
            cat_val = ""
        try:
            idx = int(entry["id"])
        except (TypeError, ValueError):
            continue
        result_map[idx] = {"tr": tr_val, "cat": cat_val}
    return result_map


async def translate_candidates_batch(
    candidates: List[Dict],
    client: GeminiClient,
    api_manager: APIKeyManager,
) -> Dict[int, Dict[str, str]]:
    prompt_items = []
    for idx, item in enumerate(candidates):
        entry: Dict = {
            "id": idx,
            "en": item.get("en", ""),
            "jp": item.get("jp", ""),
            "cat": item.get("cat", "terms"),
        }
        if item.get("freq"):
            entry["freq"] = item["freq"]
        if item.get("chapters"):
            entry["chapters"] = item["chapters"]
        if item.get("contexts"):
            entry["contexts"] = item["contexts"][:2]
        prompt_items.append(entry)

    user_text = (
        "Aşağıdaki Re:Zero aday terimlerini bağlam cümlelerine göre denetle. "
        "Sıradan kelimeleri, diyalogları ve emin olmadıklarını keep=false ile reddet; "
        "yalnızca %100 kesin Re:Zero özel terimlerini keep=true ve confidence='high' ile çevir:\n"
        + json.dumps(prompt_items, ensure_ascii=False)
    )

    payload = {
        "systemInstruction": {"parts": [{"text": BATCH_SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": user_text}]}],
        "generationConfig": {
            "temperature": 0.1,
            "maxOutputTokens": 8192,
            "responseMimeType": "application/json",
        },
    }
    fallback_payload = {
        "contents": [{"role": "user", "parts": [{"text": f"{BATCH_SYSTEM_PROMPT}\n\n{user_text}"}]}],
        "generationConfig": {
            "temperature": 0.1,
            "maxOutputTokens": 8192,
        },
    }

    failed_models: Set[str] = set()
    for attempt in range(6):
        key_cfg = await api_manager.get_next_async(
            is_fallback=(attempt > 0),
            exclude_models=failed_models,
        )
        if key_cfg.model_name in failed_models:
            failed_models.clear()
        try:
            resp = await client.generate(
                key_cfg,
                payload,
                timeout=90.0,
                fallback_payload=fallback_payload,
            )
            raw_json = extract_text(resp)
            return parse_batch_translation_response(raw_json)
        except RateLimitError as exc:
            api_manager.mark_rate_limited(key_cfg, cooldown=max(60.0, exc.retry_after))
            print(f"    [429 Kota] ({key_cfg.model_name}): yedek modele geçiliyor...")
            await asyncio.sleep(1.5)
        except APIHTTPError as exc:
            if 500 <= exc.status_code < 600:
                api_manager.mark_model_overloaded(key_cfg.model_name, retry_after=exc.retry_after)
            else:
                failed_models.add(key_cfg.model_name)
            print(f"    [Tekrar Deneniyor {attempt+1}/6] ({key_cfg.model_name}): {exc}")
            await asyncio.sleep(1.5)
        except APIBudgetError:
            raise
        except Exception as exc:
            failed_models.add(key_cfg.model_name)
            print(f"    [Tekrar Deneniyor {attempt+1}/6] ({key_cfg.model_name}): {exc}")
            await asyncio.sleep(1.5)

    return {}


def _validate_final_entry(key: str, tr_val: str, cat: str, *, strict_auto: bool) -> bool:
    if not key or not tr_val:
        return False
    if _CJK_CHAR_RE.search(tr_val):
        return False
    if is_corrupted_or_sentence_key(key, tr_val):
        return False
    if not _is_candidate_precheck_ok(key, strict_auto=strict_auto):
        return False
    if not is_valid_glossary_term(key, tr_val, strict_auto=strict_auto):
        return False
    # Çevrilmeden kalmış İngilizce unvan/olay kelimelerini engelle
    if cat in ("terms", "abilities", "locations") and re.search(
        r"\b(Viscount|Baroness|Marquis|Countess|Duchess|Incident|Rebellion|Conspiracy|Expedition|Conflict|Battle of)\b",
        tr_val,
    ):
        return False
    # Canlı bölümden gelen tek kelimelik İngilizce adaya 2+ kelimelik tamlama basılmasını engelle
    # (Örn: "Crystal" -> "Kristal Saray", "Return" -> "Ölümden Dönüş", "Book" -> "Ölüler Kitabı")
    if strict_auto and _LATIN_KEY_RE.match(key) and len(key.split()) == 1 and len(tr_val.split()) >= 2:
        return False
    # Figüran / jenerik AniList kayıtlarını reddet
    low_k = key.lower()
    if any(x in low_k for x in ("gunshuu", "hitobito", "no tsuma", "no haha", "no chichi", "anchisukiru")):
        return False
    return True


async def run_expander(args):
    glossary_path = Path(args.glossary_path)
    if not glossary_path.exists():
        print(f"Hata: {glossary_path} bulunamadı!")
        return

    with open(glossary_path, "r", encoding="utf-8") as f:
        glossary_data = json.load(f)

    for cat in ("characters", "locations", "abilities", "terms", "honorifics"):
        glossary_data.setdefault(cat, {})

    existing_keys_lower: Set[str] = set()
    for cat in ("characters", "locations", "abilities", "terms", "honorifics"):
        for k in glossary_data[cat].keys():
            existing_keys_lower.add(k.strip().lower())

    initial_count = len(existing_keys_lower)
    print(f"Mevcut {glossary_path.name} yüklendi: {initial_count} kayıtlı anahtar bulunuyor.\n")

    raw_candidates: List[Dict] = []
    if not args.skip_anilist:
        raw_candidates.extend(fetch_anilist_characters())
    if not args.skip_wiki:
        raw_candidates.extend(fetch_fandom_wiki_terms(max_depth=args.wiki_depth))

    if args.mine_chapters:
        arc_list = [int(x.strip()) for x in args.arcs.split(",") if x.strip().isdigit()]
        sources = tuple(s.strip().lower() for s in args.sources.split(",") if s.strip())
        raw_candidates.extend(
            await mine_live_chapters(
                arc_list,
                existing_keys_lower,
                max_chapters_per_arc=args.max_chapters,
                min_chapters=args.min_chapters,
                min_total_freq=args.min_freq,
                cache_dir=Path(args.cache_dir),
                sources=sources,
                concurrency=args.concurrency,
            )
        )

    to_translate: List[Dict] = []
    direct_added = 0
    added_records: List[Dict] = []

    seen_en: Set[str] = set()
    seen_jp: Set[str] = set()

    for item in raw_candidates:
        en = item.get("en", "").strip()
        jp = item.get("jp", "").strip()
        cat = item.get("cat", "terms")
        source = item.get("source", "wiki")

        en_missing = bool(en and en.lower() not in existing_keys_lower and en.lower() not in seen_en)
        jp_missing = bool(jp and jp.lower() not in existing_keys_lower and jp.lower() not in seen_jp)

        if not en_missing and not jp_missing:
            continue

        if en_missing:
            seen_en.add(en.lower())
        if jp_missing:
            seen_jp.add(jp.lower())

        # Sadece Wiki/AniList kaynaklı yalın karakter özel isimlerini doğrudan ekle;
        # canlı bölümden gelen tüm adaylar bağlamlı LLM doğrulamasından geçmelidir!
        is_simple_verified_char = (
            source in ("wiki", "anilist")
            and cat == "characters"
            and en
            and _is_candidate_precheck_ok(en, strict_auto=False)
            and not any(
                w in en.lower()
                for w in (
                    "witch", "archbishop", "saint", "demon", "general", "emperor",
                    "king", "knight", "lady", "lord", "of ", "the ", "sin ", "great ",
                    "mother", "father", "wife", "guard", "soldier",
                )
            )
        )
        if is_simple_verified_char:
            if en_missing and _validate_final_entry(en, en, "characters", strict_auto=False):
                if not args.dry_run:
                    glossary_data["characters"][en] = en
                existing_keys_lower.add(en.lower())
                direct_added += 1
                added_records.append({"cat": "characters", "src": en, "tr": en, "source": source})
            if jp_missing and _validate_final_entry(jp, en, "characters", strict_auto=False):
                if not args.dry_run:
                    glossary_data["characters"][jp] = en
                existing_keys_lower.add(jp.lower())
                direct_added += 1
                added_records.append({"cat": "characters", "src": jp, "tr": en, "source": source})
        else:
            # Ön eleme (en az biri geçerli olmalı)
            valid_en = en if (en_missing and _is_candidate_precheck_ok(en, strict_auto=(source not in ("wiki", "anilist")))) else ""
            valid_jp = jp if (jp_missing and _is_candidate_precheck_ok(jp, strict_auto=(source not in ("wiki", "anilist")))) else ""
            if not valid_en and not valid_jp:
                continue
            to_translate.append({
                "en": valid_en,
                "jp": valid_jp,
                "cat": cat,
                "freq": item.get("freq", 0),
                "chapters": item.get("chapters", 0),
                "contexts": item.get("contexts", []),
                "source": source,
            })

    if direct_added > 0 and not args.dry_run:
        atomic_save_glossary(glossary_path, glossary_data)
        print(f"\n✓ {direct_added} yeni doğrulanmış Wiki/AniList karakter ismi eklendi.")

    if args.max_candidates > 0:
        to_translate = to_translate[: args.max_candidates]
    if args.max_batches > 0:
        to_translate = to_translate[: args.max_batches * args.batch_size]

    print(f"[3/3] Gemini API ile bağlamlı denetlenecek/çevrilecek aday sayısı: {len(to_translate)}")
    if not to_translate:
        print("Yeni çevrilecek aday bulunamadı.")
        return

    cfg = get_config(reload=True)
    if not cfg.api_keys:
        print("Uyarı: API anahtarı bulunamadı! Lütfen .env veya config.json dosyasına GEMINI_API_KEYS ekleyin.")
        return

    api_manager = APIKeyManager.from_config(cfg)
    rate_limiter = RateLimiter(rpm=cfg.rate_limit.rpm, min_delay=cfg.rate_limit.delay_between_requests)
    client = GeminiClient(api_manager, rate_limiter)

    batch_size = args.batch_size
    total_batches = (len(to_translate) + batch_size - 1) // batch_size
    translated_added = 0
    rejected_count = 0

    for b_idx in range(total_batches):
        batch = to_translate[b_idx * batch_size : (b_idx + 1) * batch_size]
        print(f"  -> Paket {b_idx + 1}/{total_batches} bağlamlı denetleniyor ({len(batch)} aday)...")
        tr_map = await translate_candidates_batch(batch, client, api_manager)

        batch_added = 0
        for local_i, item in enumerate(batch):
            res = tr_map.get(local_i)
            if not res:
                rejected_count += 1
                continue
            tr_val = res["tr"]
            cat = res["cat"] or item.get("cat", "terms")
            if cat not in glossary_data:
                cat = "terms"

            strict_flag = item.get("source", "") not in ("wiki", "anilist")
            en_key = item.get("en", "").strip()
            jp_key = item.get("jp", "").strip()

            if en_key and en_key.lower() not in existing_keys_lower:
                if _validate_final_entry(en_key, tr_val, cat, strict_auto=strict_flag):
                    if not args.dry_run:
                        glossary_data[cat][en_key] = tr_val
                    existing_keys_lower.add(en_key.lower())
                    batch_added += 1
                    added_records.append({
                        "cat": cat, "src": en_key, "tr": tr_val,
                        "source": item.get("source"), "freq": item.get("freq", 0),
                        "chapters": item.get("chapters", 0),
                    })
                else:
                    rejected_count += 1

            if jp_key and jp_key.lower() not in existing_keys_lower:
                if _validate_final_entry(jp_key, tr_val, cat, strict_auto=strict_flag):
                    if not args.dry_run:
                        glossary_data[cat][jp_key] = tr_val
                    existing_keys_lower.add(jp_key.lower())
                    batch_added += 1
                    added_records.append({
                        "cat": cat, "src": jp_key, "tr": tr_val,
                        "source": item.get("source"), "freq": item.get("freq", 0),
                        "chapters": item.get("chapters", 0),
                    })
                else:
                    rejected_count += 1

        translated_added += batch_added
        if batch_added > 0 and not args.dry_run:
            atomic_save_glossary(glossary_path, glossary_data)
        print(
            f"     ✓ Paket {b_idx + 1} tamamlandı (+{batch_added} kabul, "
            f"toplam eklenen: {direct_added + translated_added}, elenen: {rejected_count})"
        )

    if args.report:
        report_path = Path(args.report)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(added_records, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"  ✓ Eklenen terim raporu yazıldı: {report_path}")

    issues = audit_glossary_data(glossary_data)
    total_issues = sum(len(v) for v in issues.values())
    final_total = sum(
        len(glossary_data.get(c, {}))
        for c in ("characters", "locations", "abilities", "terms", "honorifics")
    )
    print("\n============================================================")
    print("✓ BAĞLAMLI SÖZLÜK GENİŞLETME TAMAMLANDI!")
    print(f"  Önceki Terim Sayısı        : {initial_count}")
    print(f"  Bu Çalışmada Eklenen       : {direct_added + translated_added}")
    print(f"  Güvenlik/LLM Tarafından Ret: {rejected_count}")
    print(f"  Güncel Toplam Terim Sayısı : {final_total}")
    print(f"  Son Kalite Denetim Bulgusu : {total_issues}")
    if total_issues:
        for kind, items in issues.items():
            for sample in items[:10]:
                print(f"    [!] {kind}: {sample}")
    print("============================================================")


def main():
    parser = argparse.ArgumentParser(description="EMT Translator Bağlamlı Sözlük Genişletici v3")
    parser.add_argument("--glossary-path", type=str, default=str(ROOT_DIR / "glossary.json"))
    parser.add_argument("--batch-size", type=int, default=35, help="Her API isteğinde bağlamlı denetlenecek aday sayısı")
    parser.add_argument("--max-batches", type=int, default=0, help="Maksimum paket sayısı (0 = Sınırsız)")
    parser.add_argument("--max-candidates", type=int, default=0, help="Toplam maksimum aday sayısı (0 = Sınırsız)")
    parser.add_argument("--wiki-depth", type=int, default=2, help="Fandom Wiki alt kategori tarama derinliği")
    parser.add_argument("--skip-wiki", action="store_true", help="Fandom Wiki taramasını atla")
    parser.add_argument("--skip-anilist", action="store_true", help="AniList karakter taramasını atla")
    parser.add_argument("--mine-chapters", action="store_true", help="WCT ve Syosetu bölümlerini canlı tarar")
    parser.add_argument("--arcs", type=str, default="8,9,10", help="Bölüm taraması yapılacak Arc'lar (varsayılan: son 3 Arc)")
    parser.add_argument("--max-chapters", type=int, default=0, help="Her Arc için taranacak bölüm sayısı (0 = TÜM ARC)")
    parser.add_argument("--min-chapters", type=int, default=2, help="Bir adayın en az kaç farklı bölümde geçmesi gerektiği")
    parser.add_argument("--min-freq", type=int, default=3, help="Bir adayın toplam en az kaç kez geçmesi gerektiği")
    parser.add_argument("--sources", type=str, default="wct,syosetu", help="Taranacak kaynaklar (wct,syosetu)")
    parser.add_argument("--concurrency", type=int, default=4, help="Bölüm indirme eşzamanlılığı")
    parser.add_argument("--cache-dir", type=str, default=str(DEFAULT_CACHE_DIR), help="Geçici bölüm önbellek dizini")
    parser.add_argument("--report", type=str, default="", help="Eklenen terimleri JSON olarak kaydedecek rapor yolu")
    parser.add_argument("--dry-run", action="store_true", help="glossary.json dosyasına yazmadan deneme çalıştır")
    args = parser.parse_args()

    try:
        asyncio.run(run_expander(args))
    except KeyboardInterrupt:
        print("\n[Bilgi] İşlem durduruldu. Şimdiye kadar onaylanan paketler glossary.json'a kaydedildi!")


if __name__ == "__main__":
    main()
