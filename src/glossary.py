"""
EMT Translator - Yüksek Performanslı ve Kendi Kendine Öğrenen Terim Sözlüğü Modülü
Re:Zero serisine özel karakter, mekan ve yetenek terimlerini yönetir.
Özellikler:
- 5.000+ terimde dahi mobil işlemciyi yormayan Tek-Geçişli Birleşik Regex (Alternation)
- Otomatik öğrenilen terimler için 4 katmanlı Deterministik Güvenlik Duvarı (Validator)
- Kullanıcının ve Oto-Sözlük sisteminin eklediği terimleri user_glossary.json içinde saklama
"""

import json
import os
import re
import tempfile
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple, Union
from itertools import chain

from .config import get_platform_paths, _settings_write_lock
from .exceptions import GlossaryError, GlossaryNotFoundError, ConfigValidationError
from .logger import get_logger

logger = get_logger()

USER_GLOSSARY_FILENAME = "user_glossary.json"
_LATIN_KEY_RE = re.compile(r"^[A-Za-zÀ-ÖØ-öø-ÿ0-9 _'’\-\.]+$")
_PURE_HIRAGANA_RE = re.compile(r"^[\u3040-\u309f\u30fc]+$")
_CJK_CHAR_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]")
_PURE_KANJI_RE = re.compile(r"^[\u3400-\u4dbf\u4e00-\u9fff]+$")
# Otomatik öğrenmede saf 2-kanjilik sıradan kelimelerin (割り物, 無音, 迷子 vb.)
# sızmasını engellemek için yalnızca seriye özgü unvan/mekan/silah son eklerine izin ver.
_SAFE_TWO_KANJI_SUFFIXES = (
    "剣", "龍", "竜", "王", "帝", "姫", "将", "公", "神", "魔", "鬼", "族", "団",
    "城", "塔", "宮", "領", "国", "都", "村", "島", "湖", "森", "山", "川", "街",
    "亭", "聖", "卿", "伯", "侯",
)
# Syosetu metninde kör <<...>> yer değiştirmesine girecek kesin özel isim kategorileri.
# 'terms' kategorisi bağlamdan kopuk yanlış eşleşmeleri önlemek için sistem promptundaki
# [Terimler: src=tr] rehberiyle verilir.
SAFE_PREPROCESS_CATEGORIES = frozenset({"characters", "locations", "abilities", "user"})

# Otomatik sözlüğün ASLA eklememesi gereken sıradan Japonca kelimeler
AUTO_STOPWORDS_JP: Set[str] = {
    "お前", "自分", "他人", "あの人", "その人", "彼女", "彼女たち", "彼ら", "人間", "女の子", "男の子",
    "美女", "何か", "全て", "すべて", "大抵", "本来", "当然", "特別", "絶対", "不明", "不可解",
    "存在", "強い", "強者", "走る", "選ぶ", "閉じる", "溶けて", "見られた", "生きている", "信じてる",
    "やり直せる", "思い通りになる", "知れ渡っていた", "育たなさそう", "目を離しておけない",
    "死んでくれるか", "死に直して", "致命傷を負った", "同じシリーズの次巻", "１時間目", "２時間目",
    "二番目", "七番", "一名", "二人分", "一歩", "指先", "薬指", "人差し指", "血管", "石塊", "砂風", "夜泣き",
    "外れ", "甘さ", "空想", "実感", "価値", "才能", "後悔", "破壊", "否定", "短縮", "圧縮", "対処",
    "保険", "交渉", "試験", "試練", "記憶", "名前", "運命", "幸福", "不幸", "人生", "暴力", "恐怖",
    "希望", "信仰", "正義", "勇気", "節制", "思慮", "謙虚", "怒り", "黄色", "灰色", "見えない",
    "チェック", "チャンネル", "いめーじ", "すろーぷ", "でーと", "でぃてーる", "いれぎゅらー",
    "ぱーふぇくと", "えんたーていめんと", "ショッキング", "ママ", "いい子", "愚か者", "臆病者",
    "問題児", "落伍者", "異常者", "危険人物", "足手まとい", "本物", "偽物", "怪物", "戦士", "魔法",
    "騎士", "領域", "選択肢", "初対面", "初再会", "正夢", "夢物語", "殺意",
    "割り物", "無音", "迷子", "決壊", "崩落", "遠回り", "婚姻", "支持者", "反逆者",
    "差別主義者", "冷血漢", "亜人趣味", "愛息", "愛娘", "司書", "女好き", "主従",
    "肉食獣", "物見", "容れ物", "死穴", "幼児化", "不殺", "殺さず", "悪足掻き",
    "花嫁", "賢人", "聖女", "執行者", "観覧者", "礼賛者", "跳躍者", "最も", "優れたる",
    "幸運", "盟約", "無敵", "謀反", "転移", "非戦闘員", "奈落", "人誑し", "魔女",
    "剣技", "皇太子", "墓所", "老苦", "極彩色", "長っ舌", "共感覚", "美食",
    "ゴールド", "ファング", "オセロ", "スペシャルフォース",
}

# Otomatik sözlüğün ASLA eklememesi gereken sıradan İngilizce kelimeler
AUTO_STOPWORDS_EN: Set[str] = {
    "the", "and", "but", "for", "nor", "or", "yet", "so", "in", "on", "at", "to", "from", "by",
    "with", "about", "against", "between", "into", "through", "during", "before", "after",
    "above", "below", "up", "down", "out", "off", "over", "under", "again", "further", "then",
    "once", "here", "there", "when", "where", "why", "how", "all", "any", "both", "each", "few",
    "more", "most", "other", "some", "such", "no", "nor", "not", "only", "own", "same", "than",
    "too", "very", "can", "will", "just", "should", "now", "however", "suddenly", "meanwhile",
    "therefore", "moreover", "furthermore", "nevertheless", "nonetheless", "otherwise", "instead",
    "indeed", "perhaps", "maybe", "probably", "certainly", "definitely", "obviously", "clearly",
    "naturally", "unfortunately", "fortunately", "finally", "eventually", "immediately", "instantly",
    "quickly", "slowly", "quietly", "loudly", "carefully", "easily", "hardly", "barely", "nearly",
    "almost", "completely", "entirely", "totally", "fully", "partially", "slightly", "somewhat",
    "rather", "quite", "fairly", "pretty", "really", "truly", "actually", "basically", "literally",
    "simply", "merely", "solely", "purely", "main", "major", "minor", "great", "small", "large",
    "big", "little", "old", "new", "young", "good", "bad", "best", "worst", "better", "worse",
    "high", "low", "long", "short", "wide", "narrow", "deep", "shallow", "thick", "thin", "heavy",
    "light", "strong", "weak", "fast", "slow", "hard", "soft", "hot", "cold", "warm", "cool",
    "dark", "bright", "black", "white", "red", "blue", "green", "yellow", "purple", "silver",
    "gold", "golden", "iron", "steel", "stone", "wood", "water", "fire", "wind", "earth", "ice",
    "snow", "rain", "cloud", "sky", "sun", "moon", "star", "stars", "world", "land", "country",
    "city", "town", "village", "castle", "palace", "manor", "mansion", "house", "room", "door",
    "window", "wall", "floor", "ceiling", "roof", "road", "street", "path", "bridge", "river",
    "lake", "sea", "ocean", "mountain", "hill", "forest", "woods", "tree", "trees", "flower",
    "grass", "field", "plain", "desert", "island", "swamp", "valley", "cave", "tower", "gate",
    "man", "woman", "boy", "girl", "child", "children", "person", "people", "human", "humans",
    "crowd", "group", "party", "team", "army", "soldier", "soldiers", "guard", "guards", "knight",
    "knights", "king", "queen", "prince", "princess", "emperor", "empress", "lord", "lady",
    "master", "servant", "maid", "butler", "friend", "friends", "enemy", "enemies", "ally",
    "allies", "partner", "mother", "father", "parent", "parents", "brother", "sister", "son",
    "daughter", "family", "wife", "husband", "captain", "boss", "leader", "general", "commander",
    "witch", "dragon", "spirit", "demon", "beast", "monster", "magic", "spell", "curse", "sword",
    "blade", "shield", "spear", "bow", "arrow", "weapon", "armor", "blood", "body", "head",
    "face", "eye", "eyes", "hand", "hands", "arm", "arms", "leg", "legs", "foot", "feet", "heart",
    "soul", "mind", "voice", "sound", "word", "words", "name", "title", "power", "strength",
    "speed", "time", "day", "night", "morning", "evening", "moment", "second", "minute", "hour",
    "year", "life", "death", "war", "battle", "fight", "attack", "defense", "victory", "defeat",
    "incident", "event", "history", "story", "legend", "myth", "truth", "lie", "fact", "reason",
    "way", "method", "plan", "idea", "thought", "feeling", "emotion", "fear", "hope", "love",
    "hate", "anger", "joy", "sorrow", "pain", "pleasure", "peace", "chaos", "order", "law",
    "rule", "right", "wrong", "justice", "evil", "sin", "virtue", "faith", "god", "goddess",
    "heaven", "hell", "fate", "destiny", "luck", "fortune", "miracle", "secret", "mystery",
    "problem", "question", "answer", "result", "effect", "cause", "beginning", "end", "start",
    "finish", "part", "whole", "half", "side", "center", "middle", "top", "bottom", "front",
    "back", "left", "right", "north", "south", "east", "west", "one", "two", "three", "four",
    "five", "six", "seven", "eight", "nine", "ten", "first", "second", "third", "last", "next",
    "previous", "chapter", "arc", "volume", "page", "line", "paragraph", "section", "translator",
    "note", "notes", "credit", "credits", "characters", "locations", "abilities", "terms",
}


def is_valid_glossary_term(source_term: str, target_term: str, strict_auto: bool = True) -> bool:
    """
    4 Katmanlı Deterministik Güvenlik Duvarı:
    Bir terim çiftinin cümle, diyalog veya bozuk parça olmadığını doğrular.
    """
    s = source_term.strip()
    t = target_term.strip()
    if not s or not t:
        return False

    # 1. Uzunluk Sınırları
    if len(s) < 2 or len(t) < 2 or len(t) > 55:
        return False

    # 2. Kesin Noktalama ve Diyalog Yasağı
    forbidden_chars = (
        "。", "、", "！", "？", "!", "?", "…", "――", "——", "『", "』",
        "「", "」", "～", "~", "(", ")", "（", "）", "[", "]", "【", "】",
        ":", ";", "：", "；", "\"", "\n", "\r", "\t",
    )
    if any(c in s for c in forbidden_chars) or any(c in t for c in forbidden_chars):
        return False
    # Hedef Türkçe karşılıkta çevrilmemiş Japonca karakter veya üç nokta bulunamaz
    if _CJK_CHAR_RE.search(t) or "..." in t:
        return False
    if strict_auto and t.endswith(".") and len(t.split()) >= 2:
        return False

    is_latin = bool(_LATIN_KEY_RE.match(s))

    if is_latin:
        words = s.split()
        if len(words) > 5 or len(s) > 42:
            return False
        low_s = s.lower()
        if low_s in AUTO_STOPWORDS_EN:
            return False
        # Yarım kalmış İngilizce tamlamaları reddet
        if low_s.endswith((" of", " and", " the", " in", " on", " at", " to", " for", " with", "-", "'s", "’s")):
            return False
        if low_s.startswith(("the ", "a ", "an ", "and ", "of ", "in ", "on ", "at ", "but ", "or ")):
            # Sadece "The ..." ile başlayanlarda özel istisna yoksa başındaki The kırpılmalı
            if strict_auto:
                return False
        if " and " in low_s:
            return False
        if strict_auto:
            # Otomatik modda İngilizce terimin ilk harfi mutlaka büyük olmalı (Proper Noun / Title Case)
            if not s[0].isupper():
                return False
            # Tek kelimeli İngilizce adaylarda sıradan kelime riskine karşı en az 4 harf şartı
            if len(words) == 1 and len(s) < 4:
                return False
    else:
        # Japonca / CJK Kuralları
        if s.startswith(("・", "ー")) or s.endswith("・"):
            return False
        is_pure_katakana = bool(re.fullmatch(r"[\u30a0-\u30ff・ー]+", s))
        max_jp_len = 18 if is_pure_katakana else 12
        if len(s) > max_jp_len:
            return False
        if s in AUTO_STOPWORDS_JP:
            return False
        # İçinde sadece Hiragana varsa (Kanji veya Katakana hiç yoksa) reddet
        if not re.search(r"[\u30a0-\u30ff\u3400-\u4dbf\u4e00-\u9fff]", s):
            return False
        # Diyalog uzatmaları ve konuşma dili ekleri varsa reddet
        if re.search(
            r"(ッ{2,}|ぁ{2,}|ぉ{2,}|ええ|ああ|おお|ッス|っちゃ|かしら|だー|たまー|です|ます|だぜ|だな|だろ|じゃね|くださ|まし|ちゃん|くん|さん|さま)",
            s,
        ):
            return False
        # Cümle edatları (は, が, を, に, へ, で, と, から, なら, たら, て, し) içeriyorsa reddet
        if re.search(r"(は|が|を|に|へ|で|と|から|なら|たら|って|して|いた|った|ない|れる|られる)", s):
            return False
        if strict_auto:
            # 'の' dışındaki hiragana içeren fiil/sıfat/deyim kalıplarını (割り物 vb.) reddet
            if re.search(r"[\u3040-\u309f]", s.replace("の", "")):
                return False
            # Saf 2-kanjilik sıradan kelimeleri (無音, 迷子, 決壊, 花嫁 vb.) yalnızca
            # seriye özgü unvan/mekan/silah son ekleriyle sınırla
            if len(s) == 2 and _PURE_KANJI_RE.match(s) and not s.endswith(_SAFE_TWO_KANJI_SUFFIXES):
                return False

    return True


@dataclass
class GlossaryStats:
    """Sözlük terim sayıları özeti."""
    total_terms: int = 0
    characters: int = 0
    locations: int = 0
    abilities: int = 0
    terms: int = 0
    honorifics: int = 0
    user_terms: int = 0


class Glossary:
    """Re:Zero özel terim sözlüğü yöneticisi (Büyük ölçekli & Self-Learning destekli)."""

    MARKER_START = "<<"
    MARKER_END = ">>"

    def __init__(self, glossary_path: str = "glossary.json", *, user_dir=None, log=None):
        self.logger = logger if log is None else log
        self.glossary_path = Path(glossary_path)
        if user_dir is not None:
            self.user_glossary_path = Path(user_dir) / USER_GLOSSARY_FILENAME
        else:
            try:
                _, internal_dir, _, _, _ = get_platform_paths()
                self.user_glossary_path = Path(internal_dir) / USER_GLOSSARY_FILENAME
            except Exception:
                self.user_glossary_path = Path(USER_GLOSSARY_FILENAME)

        self.terms: Dict[str, Dict[str, str]] = {}
        self.user_custom_terms: Dict[str, str] = {}
        self.preserve_honorifics: bool = True
        self._jp_to_tr: Dict[str, Tuple[str, str]] = {}
        self._base_keys_lower: Set[str] = set()
        self._user_keys_lower: Set[str] = set()

        # Hızlı eşleştirme indeksleri
        self._cjk_combined_re: Optional[re.Pattern] = None
        self._cjk_safe_combined_re: Optional[re.Pattern] = None
        self._cjk_keys_sorted: List[str] = []
        self._latin_entries: List[Tuple[str, str, str, Optional[re.Pattern], str]] = []
        self._latin_by_first_word: Dict[str, Union[int, List[int]]] = {}
        self._post_process_re = re.compile(
            re.escape(self.MARKER_START) + r"(.+?)" + re.escape(self.MARKER_END)
        )
        self._user_revision = None
        self._user_mutation = threading.local()

        self._load_glossary()

    def _load_glossary(self):
        """glossary.json ve varsa user_glossary.json dosyasını okur, hızlı indeksleri kurar."""
        if not self.glossary_path.exists():
            raise GlossaryNotFoundError(f"Sözlük dosyası bulunamadı: {self.glossary_path}")

        try:
            with open(self.glossary_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except json.JSONDecodeError as e:
            raise GlossaryError(f"Geçersiz sözlük JSON formatı ({self.glossary_path}): {e}")

        self.terms = {}
        self._jp_to_tr = {}
        self._base_keys_lower = set()

        meta = data.get("meta", {})
        self.preserve_honorifics = meta.get("preserve_honorifics", True)

        categories = ["characters", "locations", "abilities", "terms", "honorifics"]
        for cat in categories:
            if cat in data and isinstance(data[cat], dict):
                self.terms[cat] = dict(data[cat])
                for src_k, tr_v in data[cat].items():
                    s_clean = str(src_k).strip()
                    t_clean = str(tr_v).strip()
                    if s_clean and t_clean:
                        self._jp_to_tr[s_clean] = (t_clean, cat)
                        self._base_keys_lower.add(s_clean.lower())

        self.user_custom_terms = {}
        loaded_user: Dict[str, str] = {}
        if self.user_glossary_path.exists():
            try:
                user_data = json.loads(self.user_glossary_path.read_text(encoding="utf-8"))
                if isinstance(user_data, dict):
                    for src_term, tr_term in user_data.items():
                        s_clean, t_clean = str(src_term).strip(), str(tr_term).strip()
                        if s_clean and t_clean:
                            loaded_user[s_clean] = t_clean
            except Exception as e:
                self.logger.debug(f"Kullanıcı sözlüğü okunamadı: {e}")

        self._base_jp_to_tr = dict(self._jp_to_tr)
        if loaded_user:
            self._publish_user_terms(loaded_user)
        else:
            self._rebuild_patterns()
            self._user_revision = self._user_signature()
        self.logger.debug(
            f"Sözlük yüklendi: {len(self._jp_to_tr)} terim ({len(self.user_custom_terms)} özel)."
        )

    def has_term(self, source_term: str) -> bool:
        """Verilen terimin sözlükte (büyük/küçük harf duyarsız) zaten var olup olmadığını döner."""
        s_clean = source_term.strip()
        if not s_clean:
            return True
        self._refresh_user_terms()
        _, mapping, _, _, base_lower, user_lower, _ = self._matching
        return (s_clean in mapping or s_clean.lower() in base_lower
                or s_clean.lower() in user_lower)

    def _user_signature(self):
        try:
            stat = self.user_glossary_path.stat()
            return stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size, stat.st_ino
        except FileNotFoundError:
            return None

    @contextmanager
    def _user_lock(self):
        if getattr(self._user_mutation, 'active', False):
            raise GlossaryError('İç içe sözlük yazımı başlatılamaz.')
        with _settings_write_lock(self.user_glossary_path):
            self._user_mutation.active = True
            try:
                yield
            finally:
                self._user_mutation.active = False

    def _read_user_terms(self):
        if not self.user_glossary_path.exists():
            return {}
        try:
            data = json.loads(self.user_glossary_path.read_text(encoding='utf-8'))
            if not isinstance(data, dict):
                raise ValueError()
            return {str(k).strip(): str(v).strip() for k, v in data.items()
                    if str(k).strip() and str(v).strip()}
        except (OSError, ValueError, UnicodeError):
            raise GlossaryError('Kullanıcı sözlüğü okunamadı veya bozuk; dosya korunarak yazım durduruldu.') from None

    def _publish_user_terms(self, terms):
        # Rebuild the overlay from the loaded base, so another writer's delete
        # cannot be resurrected from this object's previous user cache.
        mapping = {}
        lower_to_key = {}
        for category, entries in self.terms.items():
            for key, value in entries.items():
                key, value = str(key).strip(), str(value).strip()
                if key and value:
                    mapping[key] = (value, category)
                    lower_to_key[key.lower()] = key
        for key, value in terms.items():
            existing_key = lower_to_key.get(key.lower())
            if existing_key is not None and existing_key != key:
                mapping.pop(existing_key, None)
            mapping[key] = (value, 'user')
            lower_to_key[key.lower()] = key
        self.user_custom_terms, self._jp_to_tr = terms, mapping
        self._rebuild_patterns()
        self._user_revision = self._user_signature()

    def _refresh_user_terms(self):
        if getattr(self._user_mutation, 'active', False) or self._user_signature() == self._user_revision:
            return
        with self._user_lock():
            if self._user_signature() != self._user_revision:
                self._publish_user_terms(self._read_user_terms())

    def _rebuild_patterns(self):
        cjk_keys: List[str] = []
        safe_cjk_keys: List[str] = []
        latin_list: List[Tuple[str, str, str, Optional[re.Pattern], str]] = []

        sorted_keys = sorted(self._jp_to_tr.keys(), key=len, reverse=True)
        for src_key in sorted_keys:
            tr_val, cat = self._jp_to_tr[src_key]
            # 1. Saygı eklerini (honorifics: たん, さん, くん, ちゃん, 様 vb.) ASLA kör metin değişimine sokma!
            if cat == "honorifics":
                continue
            if _LATIN_KEY_RE.match(src_key):
                low_k = src_key.lower()
                first_tok = re.findall(r"[a-z0-9]+", low_k)
                first_w = first_tok[0] if first_tok else ""
                word_re = (
                    re.compile(r"\b" + re.escape(src_key) + r"\b", re.IGNORECASE)
                    if len(src_key) <= 4
                    else None
                )
                latin_list.append((src_key, low_k, tr_val, word_re, first_w))
            else:
                # 2. Yalnızca Hiragana'dan oluşan ek/kelimeleri (Örn: たん, さん) veya tek karakterli ekleri kör değişime sokma!
                if _PURE_HIRAGANA_RE.match(src_key) or len(src_key) < 2:
                    continue
                cjk_keys.append(src_key)
                if cat in SAFE_PREPROCESS_CATEGORIES:
                    safe_cjk_keys.append(src_key)

        self._cjk_keys_sorted = cjk_keys
        self._latin_entries = latin_list
        by_word = {}
        for index, entry in enumerate(latin_list):
            word = entry[4]
            previous = by_word.get(word)
            if previous is None:
                by_word[word] = index
            elif isinstance(previous, int):
                by_word[word] = [previous, index]
            else:
                previous.append(index)
        self._latin_by_first_word = by_word
        self._user_keys_lower = {key.lower() for key in self.user_custom_terms}

        if cjk_keys:
            joined = "|".join(re.escape(k) for k in cjk_keys)
            self._cjk_combined_re = re.compile(joined)
        else:
            self._cjk_combined_re = None
        if safe_cjk_keys:
            self._cjk_safe_combined_re = re.compile("|".join(re.escape(k) for k in safe_cjk_keys))
        else:
            self._cjk_safe_combined_re = None
        # Readers capture one published generation. Rebuilds may run while UI
        # and translation workers read; a new rank must never use an old list.
        self._matching = (
            self._cjk_combined_re, self._jp_to_tr, latin_list,
            by_word, self._base_keys_lower, self._user_keys_lower,
            self._cjk_safe_combined_re,
        )

    def _save_user_glossary(self, terms=None) -> bool:
        try:
            self.user_glossary_path.parent.mkdir(parents=True, exist_ok=True)
            fd, temp_name = tempfile.mkstemp(
                prefix=f".{self.user_glossary_path.name}.",
                suffix=".tmp",
                dir=self.user_glossary_path.parent,
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(self.user_custom_terms if terms is None else terms, f, ensure_ascii=False, indent=2)
                    f.flush()
                    try:
                        os.fsync(f.fileno())
                    except OSError as sync_exc:
                        import errno as _errno
                        if sync_exc.errno not in (_errno.EINVAL, _errno.EROFS, _errno.EBADF):
                            raise
                os.replace(temp_name, self.user_glossary_path)
            finally:
                Path(temp_name).unlink(missing_ok=True)
            return True
        except Exception as e:
            self.logger.error(f"Kullanıcı sözlüğü kaydedilemedi: {e}")
            return False

    def export_user_terms_json(self, destination_path) -> int:
        """Özel kullanıcı terimlerini atomik JSON yedeği olarak dışa aktarır."""
        self._refresh_user_terms()
        dest = Path(destination_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": 1,
            "terms": dict(sorted(self.user_custom_terms.items(), key=lambda kv: kv[0].lower())),
        }
        fd, temp_name = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".tmp", dir=dest.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
                f.flush()
            os.replace(temp_name, dest)
        finally:
            Path(temp_name).unlink(missing_ok=True)
        return len(payload["terms"])

    def import_user_terms_json(self, source_path) -> int:
        """JSON yedeğinden geçerli özel terimleri mevcut sözlükle birleştirir."""
        src = Path(source_path)
        if not src.is_file():
            raise GlossaryNotFoundError(f"Sözlük yedeği bulunamadı: {src}")
        raw = json.loads(src.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("terms"), dict):
            mapping = raw["terms"]
        elif isinstance(raw, dict):
            mapping = raw
        else:
            raise GlossaryError("Sözlük yedeği geçersiz biçimde.")
        pairs = [
            (str(k).strip(), str(v).strip())
            for k, v in mapping.items()
            if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip()
        ]
        if not pairs:
            return 0
        added = self.add_user_terms(pairs, strict_auto=False)
        return len(added)

    def add_user_term(self, source_term: str, target_term: str, strict_auto: bool = False) -> bool:
        """Yeni bir terimi doğrular, sözlüğe ekler ve kalıcı kaydeder."""
        return bool(self.add_user_terms([(source_term, target_term)], strict_auto=strict_auto))

    def add_user_terms(self, pairs: List[Tuple[str, str]], strict_auto: bool = False) -> List[Tuple[str, str]]:
        """Validate a batch and publish it with one write and one index rebuild."""
        try:
            with self._user_lock():
                staged = self._read_user_terms()
                known = self._base_keys_lower | {k.lower() for k in staged} if strict_auto else set()
                accepted = {}
                for source_term, target_term in pairs:
                    source_term, target_term = source_term.strip(), target_term.strip()
                    if strict_auto and (not source_term or source_term.lower() in known):
                        continue
                    if not is_valid_glossary_term(source_term, target_term, strict_auto=strict_auto):
                        continue
                    staged[source_term] = target_term
                    known.add(source_term.lower())
                    accepted[source_term] = target_term
                if not accepted or not self._save_user_glossary(staged):
                    return []
                self._publish_user_terms(staged)
                return list(accepted.items())
        except (OSError, GlossaryError, ConfigValidationError) as exc:
            self.logger.error('Kullanıcı sözlüğü güncellenemedi: %s', exc)
            return []

    def add_auto_learned_terms(self, pairs: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
        """
        Otomatik öğrenilen terim listesini 4 katmanlı güvenlik filtresinden geçirerek
        tek seferde kaydeder ve gerçekten eklenenleri döner.
        """
        return self.add_user_terms(pairs, strict_auto=True)

    def remove_user_term(self, source_term: str) -> bool:
        """Kullanıcı veya oto-sözlük tarafından eklenmiş bir terimi siler."""
        try:
            with self._user_lock():
                terms = self._read_user_terms()
                if source_term.strip() not in terms:
                    return False
                del terms[source_term.strip()]
                if not self._save_user_glossary(terms):
                    return False
                self._publish_user_terms(terms)
                return True
        except (OSError, GlossaryError, ConfigValidationError) as exc:
            self.logger.error('Kullanıcı sözlüğü silinemedi: %s', exc)
            return False

    def get_stats(self) -> GlossaryStats:
        self._refresh_user_terms()
        return GlossaryStats(
            total_terms=len(self._jp_to_tr),
            characters=len(self.terms.get("characters", {})),
            locations=len(self.terms.get("locations", {})),
            abilities=len(self.terms.get("abilities", {})),
            terms=len(self.terms.get("terms", {})),
            honorifics=len(self.terms.get("honorifics", {})),
            user_terms=len(self.user_custom_terms),
        )

    def pre_process(self, text: str, *, safe_only: bool = False) -> str:
        """Japonca metindeki bilinen terimleri tek geçişte <<Türkçe>> şeklinde etiketler.

        ``safe_only=True`` iken yalnızca kesin özel isim kategorileri
        (characters, locations, abilities, user) değiştirilir; genel ``terms``
        kategorisi kör yer değiştirme yerine ``get_compact_context`` ile verilir.
        """
        if not text:
            return text
        self._refresh_user_terms()
        cjk_re, mapping, _, _, _, _, safe_cjk_re = self._matching
        active_re = safe_cjk_re if safe_only else cjk_re
        if not active_re:
            return text

        def _repl(match: re.Match) -> str:
            matched_jp = match.group(0)
            tr_val = mapping.get(matched_jp, (matched_jp, ""))[0]
            return f"{self.MARKER_START}{tr_val}{self.MARKER_END}"

        return active_re.sub(_repl, text)

    def post_process(self, text: str) -> str:
        """Çeviri sonrasında <<...>> etiketlerini temizleyerek metni bırakır."""
        if not text or self.MARKER_START not in text:
            return text
        return self._post_process_re.sub(r"\1", text)

    def get_compact_context(self, text: str, max_terms: int = 30) -> str:
        """Return matching terms, preserving CJK and longest-Latin ordering."""
        if not text:
            return ""

        self._refresh_user_terms()
        cjk_re, mapping, latin_entries, by_word, _, _, _ = self._matching
        found_terms: Dict[str, str] = {}

        # 1. Japonca Terimler: 3000 elemanlı Python döngüsü yerine tek C-Regex taraması
        if cjk_re is not None:
            for matched_jp in cjk_re.findall(text):
                if matched_jp not in found_terms and matched_jp in mapping:
                    found_terms[matched_jp] = mapping[matched_jp][0]
                    if len(found_terms) >= max_terms:
                        break

        # 2. Latin/İngilizce Terimler: İlk kelimesi metinde hiç geçmeyenleri O(1) küme kontrolüyle atla
        if len(found_terms) < max_terms and latin_entries:
            text_lower = text.lower()
            text_words = set(re.findall(r"[a-z0-9]+", text_lower))
            candidates = []
            for word in chain(("",), text_words):
                bucket = by_word.get(word)
                if isinstance(bucket, int):
                    candidates.append(bucket)
                elif bucket:
                    candidates.extend(bucket)
            # Each entry belongs to one bucket. Rank is its original stable
            # longest-first position, so ties and max_terms keep the old order.
            for index in sorted(candidates):
                entry = latin_entries[index]
                orig_key, low_key, tr_val, word_re = entry[0], entry[1], entry[2], entry[3]
                if low_key in text_lower:
                    if word_re is not None and not word_re.search(text):
                        continue
                    found_terms[orig_key] = tr_val
                    if len(found_terms) >= max_terms:
                        break

        if not found_terms:
            return ""

        term_pairs = [f"{src}={tr}" for src, tr in found_terms.items()]
        return "[Terimler: " + " | ".join(term_pairs) + "]"

    def search(self, query: str = "", limit: int = 40) -> List[Tuple[str, str, str]]:
        self._refresh_user_terms()
        q_lower = query.strip().lower()
        user_results = []
        base_results = []

        for src, (tr, cat) in self._jp_to_tr.items():
            if not q_lower or (q_lower in src.lower() or q_lower in tr.lower()):
                if cat == "user":
                    user_results.append((src, tr, "Özel"))
                else:
                    base_results.append((src, tr, cat))

        combined = user_results + base_results
        return combined[:limit]


_glossary: Optional[Glossary] = None


def get_glossary(glossary_path: str = "glossary.json", reload: bool = False) -> Glossary:
    global _glossary
    if _glossary is None or reload or _glossary.glossary_path.resolve() != Path(glossary_path).resolve():
        _glossary = Glossary(glossary_path)
    return _glossary
