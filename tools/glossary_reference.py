"""Frozen pre-optimization glossary oracle (28 October 2026).
Benchmark/test only; never import from application code.
Original class SHA-256: 01e5bbc3052a6688531c4c4aaad03c203998c4cf57331720b8711140b458561d
"""
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Dict, List, Optional, Set, Tuple
from src.glossary import (GlossaryStats, GlossaryError, GlossaryNotFoundError,
    is_valid_glossary_term, get_platform_paths, logger, USER_GLOSSARY_FILENAME,
    _LATIN_KEY_RE, _PURE_HIRAGANA_RE)

class ReferenceGlossary:
    """Re:Zero özel terim sözlüğü yöneticisi (Büyük ölçekli & Self-Learning destekli)."""

    MARKER_START = "<<"
    MARKER_END = ">>"

    def __init__(self, glossary_path: str = "glossary.json"):
        self.glossary_path = Path(glossary_path)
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

        # Hızlı eşleştirme indeksleri
        self._cjk_combined_re: Optional[re.Pattern] = None
        self._cjk_keys_sorted: List[str] = []
        self._latin_entries: List[Tuple[str, str, str, Optional[re.Pattern]]] = []
        self._post_process_re = re.compile(
            re.escape(self.MARKER_START) + r"(.+?)" + re.escape(self.MARKER_END)
        )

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

        self.terms.clear()
        self._jp_to_tr.clear()
        self._base_keys_lower.clear()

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
        if self.user_glossary_path.exists():
            try:
                user_data = json.loads(self.user_glossary_path.read_text(encoding="utf-8"))
                if isinstance(user_data, dict):
                    for src_term, tr_term in user_data.items():
                        s_clean, t_clean = str(src_term).strip(), str(tr_term).strip()
                        if s_clean and t_clean:
                            self.user_custom_terms[s_clean] = t_clean
                            self._jp_to_tr[s_clean] = (t_clean, "user")
            except Exception as e:
                logger.debug(f"Kullanıcı sözlüğü okunamadı: {e}")

        self._rebuild_patterns()
        logger.debug(
            f"Sözlük yüklendi: {len(self._jp_to_tr)} terim ({len(self.user_custom_terms)} özel)."
        )

    def has_term(self, source_term: str) -> bool:
        """Verilen terimin sözlükte (büyük/küçük harf duyarsız) zaten var olup olmadığını döner."""
        s_clean = source_term.strip()
        if not s_clean:
            return True
        if s_clean in self._jp_to_tr or s_clean.lower() in self._base_keys_lower:
            return True
        return any(k.lower() == s_clean.lower() for k in self.user_custom_terms)

    def _rebuild_patterns(self):
        cjk_keys: List[str] = []
        latin_list: List[Tuple[str, str, str, Optional[re.Pattern]]] = []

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

        self._cjk_keys_sorted = cjk_keys
        self._latin_entries = latin_list

        if cjk_keys:
            joined = "|".join(re.escape(k) for k in cjk_keys)
            self._cjk_combined_re = re.compile(joined)
        else:
            self._cjk_combined_re = None

    def _save_user_glossary(self) -> bool:
        try:
            self.user_glossary_path.parent.mkdir(parents=True, exist_ok=True)
            fd, temp_name = tempfile.mkstemp(
                prefix=f".{self.user_glossary_path.name}.",
                suffix=".tmp",
                dir=self.user_glossary_path.parent,
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(self.user_custom_terms, f, ensure_ascii=False, indent=2)
                    f.flush()
                    try:
                        os.fsync(f.fileno())
                    except OSError:
                        pass
                os.replace(temp_name, self.user_glossary_path)
            finally:
                Path(temp_name).unlink(missing_ok=True)
            return True
        except Exception as e:
            logger.error(f"Kullanıcı sözlüğü kaydedilemedi: {e}")
            return False

    def add_user_term(self, source_term: str, target_term: str, strict_auto: bool = False) -> bool:
        """Yeni bir terimi doğrular, sözlüğe ekler ve kalıcı kaydeder."""
        s_clean = source_term.strip()
        t_clean = target_term.strip()
        if not is_valid_glossary_term(s_clean, t_clean, strict_auto=strict_auto):
            return False
        if strict_auto and self.has_term(s_clean):
            return False
        previous = dict(self.user_custom_terms)
        self.user_custom_terms[s_clean] = t_clean
        if not self._save_user_glossary():
            self.user_custom_terms = previous
            return False
        self._jp_to_tr[s_clean] = (t_clean, "user")
        self._rebuild_patterns()
        return True

    def add_auto_learned_terms(self, pairs: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
        """
        Otomatik öğrenilen terim listesini 4 katmanlı güvenlik filtresinden geçirerek
        tek seferde kaydeder ve gerçekten eklenenleri döner.
        """
        previous = dict(self.user_custom_terms)
        previous_index = dict(self._jp_to_tr)
        added: List[Tuple[str, str]] = []
        for src_term, tr_term in pairs:
            s_clean = src_term.strip()
            t_clean = tr_term.strip()
            if self.has_term(s_clean):
                continue
            if not is_valid_glossary_term(s_clean, t_clean, strict_auto=True):
                continue
            self.user_custom_terms[s_clean] = t_clean
            self._jp_to_tr[s_clean] = (t_clean, "user")
            added.append((s_clean, t_clean))

        if added:
            if not self._save_user_glossary():
                self.user_custom_terms = previous
                self._jp_to_tr = previous_index
                return []
            self._rebuild_patterns()
        return added

    def remove_user_term(self, source_term: str) -> bool:
        """Kullanıcı veya oto-sözlük tarafından eklenmiş bir terimi siler."""
        s_clean = source_term.strip()
        if s_clean not in self.user_custom_terms:
            return False
        del self.user_custom_terms[s_clean]
        saved = self._save_user_glossary()
        self._load_glossary()
        return saved

    def get_stats(self) -> GlossaryStats:
        return GlossaryStats(
            total_terms=len(self._jp_to_tr),
            characters=len(self.terms.get("characters", {})),
            locations=len(self.terms.get("locations", {})),
            abilities=len(self.terms.get("abilities", {})),
            terms=len(self.terms.get("terms", {})),
            honorifics=len(self.terms.get("honorifics", {})),
            user_terms=len(self.user_custom_terms),
        )

    def pre_process(self, text: str) -> str:
        """Japonca metindeki bilinen terimleri tek geçişte <<Türkçe>> şeklinde etiketler."""
        if not text or not self._cjk_combined_re:
            return text

        def _repl(match: re.Match) -> str:
            matched_jp = match.group(0)
            tr_val = self._jp_to_tr.get(matched_jp, (matched_jp, ""))[0]
            return f"{self.MARKER_START}{tr_val}{self.MARKER_END}"

        return self._cjk_combined_re.sub(_repl, text)

    def post_process(self, text: str) -> str:
        """Çeviri sonrasında <<...>> etiketlerini temizleyerek metni bırakır."""
        if not text or self.MARKER_START not in text:
            return text
        return self._post_process_re.sub(r"\1", text)

    def get_compact_context(self, text: str, max_terms: int = 30) -> str:
        """
        Yalnızca metinde geçen terimleri C-seviyesi Regex findall ve kelime kümesi (Set)
        kesişimiyle ~10 kat daha hızlı bulup özetler.
        """
        if not text:
            return ""

        found_terms: Dict[str, str] = {}

        # 1. Japonca Terimler: 3000 elemanlı Python döngüsü yerine tek C-Regex taraması
        if self._cjk_combined_re is not None:
            for matched_jp in self._cjk_combined_re.findall(text):
                if matched_jp not in found_terms and matched_jp in self._jp_to_tr:
                    found_terms[matched_jp] = self._jp_to_tr[matched_jp][0]
                    if len(found_terms) >= max_terms:
                        break

        # 2. Latin/İngilizce Terimler: İlk kelimesi metinde hiç geçmeyenleri O(1) küme kontrolüyle atla
        if len(found_terms) < max_terms and self._latin_entries:
            text_lower = text.lower()
            text_words = set(re.findall(r"[a-z0-9]+", text_lower))
            for entry in self._latin_entries:
                orig_key, low_key, tr_val, word_re = entry[0], entry[1], entry[2], entry[3]
                first_w = entry[4] if len(entry) > 4 else ""
                if first_w and first_w not in text_words:
                    continue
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
