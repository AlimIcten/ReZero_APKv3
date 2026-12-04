"""
EMT Translator - Gemini Çeviri Motoru
Asenkron paralel işlem, dinamik model rotasyonu (Multi-Model Fallback),
urllib tabanlı sıfır-bağımlılıklı HTTP istemcisi, tüm kaynaklarda (WCT + Syosetu)
terim sözlüğü bağlamı ve 4 Katmanlı Kendi Kendine Öğrenen Sözlük (Self-Learning) içerir.
"""

import asyncio
import json
import re
import time
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
from threading import Event
from typing import Any as APIKeyConfig, Callable, Dict, List, Optional, Set, Tuple

from .api_manager import APIKeyManager
from .config import Config, get_config
from .cancellation import combine_cancellation
from .exceptions import (
    AllKeysExhaustedError,
    APIBudgetError,
    APIHTTPError,
    APIPairUnavailableError,
    APITransportError,
    EmptyResponseError,
    RateLimitError,
    TranslationCancelledError,
    TranslationError,
)
from .glossary import (
    AUTO_STOPWORDS_EN,
    AUTO_STOPWORDS_JP,
    Glossary,
    get_glossary,
    is_valid_glossary_term,
)
from .logger import get_logger
from .rate_limiter import RateLimiter, get_rate_limiter
from .scraper import format_fixed_turkish_title, strip_raw_title_prefix
from .character_voices import build_character_voice_context
from .gemini_client import (GeminiClient, post_json_sync as _post_json_sync,
                            extract_text, response_tokens, parse_numbered_response, retry_delay)
from .translation_qa import (
    find_translation_issue,
    normalize_turkish_punctuation,
    sanitize_short_english_leaks,
)

logger = get_logger()


def _is_overload(exc) -> bool:
    return isinstance(exc, APIHTTPError) and 500 <= exc.status_code < 600


def _overload_switch_delay(exc, delay: float) -> float:
    """5xx'te model zaten cooldown'da; sıradaki modele uzun bekleme olmadan geç.

    Tüm modeller beklemedeyse ``get_next_async`` en yakın cooldown bitimini bekler.
    """
    if _is_overload(exc):
        return min(delay, 1.0)
    return delay

_CJK_CHAR_RE = re.compile(r"[぀-ゟ゠-ヿ㐀-䶿一-鿿]")
_VOCAL_TOKEN_RE = re.compile(
    r"(?:[aeiou]{2,}|[ah]{2,}|[oh]{2,}|[uh]{2,}|[hmn]{2,}|[um]{2,}|"
    r"[aeiou]*[gk]h+|r(?:ae+|a+|e+|i+|u+)[gk]h+|e{2,}m+|"
    r"ugh|huh|ngh|guh|tch|pff+t|gr+r*)", re.IGNORECASE
)


def has_untranslated_cjk(text: str) -> bool:
    """Metin içinde çevrilmemiş Japonca (Hiragana, Katakana, Kanji) karakter olup olmadığını denetler."""
    if not text:
        return False
    return bool(_CJK_CHAR_RE.search(text))


_ELONGATED_CRY_RE = re.compile(r"(.)\1{2,}", re.IGNORECASE)


def _is_nonlexical_dialogue(text: str) -> bool:
    """Names and elongated cries are not English prose that needs retranslation."""
    dialogue = re.fullmatch(r"[^:\n]{1,80}:\s*\[(.*)\]", text.strip(), re.DOTALL)
    if dialogue is None:
        return False
    words = re.findall(r"[^\W\d_]+", dialogue.group(1))
    return all(_VOCAL_TOKEN_RE.fullmatch(word) or _ELONGATED_CRY_RE.search(word) for word in words)


SEPARATOR_PATTERN = re.compile(r"^[\s\*\-\—\―\=\~\+\_◊◆◇□■●○△▽※✦✧★☆]+$")


def is_separator_paragraph(text: str) -> bool:
    """Metnin yalnız sahne ayırıcı sembollerden oluşup oluşmadığını kontrol eder."""
    cleaned = (text or "").strip()
    return bool(cleaned and SEPARATOR_PATTERN.match(cleaned))


def is_untranslated_output(orig_text: str, trans_text: str, source_type: str) -> bool:
    """Çeviri çıktısının boş, Japonca kalmış veya İngilizce kaynakla birebir aynı olup olmadığını denetler."""
    t_clean = (trans_text or "").strip()
    if not t_clean:
        return True
    # Çıktıda Japonca karakter varsa kesinlikle çevrilmemiştir
    if has_untranslated_cjk(t_clean):
        return True
    # WCT (İngilizce) kaynağında 25 karakterden uzun bir cümle birebir aynı kaldıysa çevrilmemiştir
    o_clean = (orig_text or "").strip()
    if (source_type == "wct" and len(o_clean) > 25 and t_clean.lower() == o_clean.lower()
            and not _is_nonlexical_dialogue(o_clean) and not is_separator_paragraph(o_clean)):
        return True
    return False



@dataclass
class TranslationResult:
    """Tek bir paragraf veya metin biriminin çeviri sonucu."""
    original: str
    translated: str
    tokens_used: int = 0
    duration: float = 0.0
    model_used: str = ""


AUTO_GLOSSARY_SYSTEM_PROMPT = """Sen "Re:Zero kara Hajimeru Isekai Seikatsu" çeviri projesinin Baş Terminoloji Denetçisisin.
Sana bir bölümde birden fazla kez geçmiş olan potansiyel özel isim/terim adayları ("candidates") ve her aday için bölümden örnek bağlam satırları verilecek.

GÖREVİN:
Aday listesinden YALNIZCA bağlamdan %100 kesinleşen gerçek Re:Zero özel karakter isimlerini, ülke/şehir/mekan adlarını, büyü/otorite/ilahi koruma adlarını veya seriye özgü resmi unvan/kurum adlarını seçip Türkçe karşılıklarını döndürmektir.

KESİN RET KURALLARI (Bunları ASLA dahil etme — şüphen varsa atla):
1. Sıradan günlük kelimeleri, meslekleri, fiilleri, sıfatları, zamirleri, deyimleri veya metaforik ifadeleri (『...』 içinde geçse bile: örn. "割り物", "無音", "迷子", "決壊", "花嫁", "支持者", "反逆者", "Magic", "Sword", "General", "強い", "お前") ASLA alma.
2. Cümleleri, diyalog parçalarını, bölüm başlığı kalıplarını veya ünlemleri ASLA alma.
3. Bağlam yetersizse veya kelimenin sözlük anlamı ile serideki özel anlamı arasında en ufak belirsizlik varsa ASLA alma.
4. Karakter özel isimlerini Türkçeleştirme (Örn: "Halibel" -> "Halibel", "ハリベル" -> "Halibel").
5. Unvan, kurum ve yetenekleri Re:Zero Türkçe terminolojisine uygun çevir:
   - "陽剣" / "Yang Sword" -> "Yang Kılıcı"
   - "...の加護" / "Divine Protection of ..." -> "... İlahi Koruması"
   - "...の権能" / "Authority of ..." -> "... Otoritesi"
   - "神将" / "Divine General" -> "İlahi General"
   - "虚飾" / "Vainglory" -> "Kibirbazlık", "傲慢" / "Pride" -> "Kibir", "暴食" / "Gluttony" -> "Oburluk"

Çıktın YALNIZCA geçerli bir JSON nesnesi olmalıdır:
{"terms": [{"src": "...", "tr": "...", "category": "character|location|ability|title", "confidence": "high|medium|low"}]}
Yalnızca kesin emin olduklarını "confidence": "high" ile döndür. Uygun gerçek bir özel isim/terim yoksa {"terms": []} döndür."""


class GeminiTranslator:
    """Gemini API tabanlı, çoklu model rotasyonlu çevirmen."""

    SYSTEM_INSTRUCTION_JP = """Sen "Re:Zero kara Hajimeru Isekai Seikatsu" web romanını Japoncadan Türkçeye çeviren profesyonel bir edebiyat çevirmenisin.

KURALLAR:
1. Metni akıcı, doğal ve edebi bir Türkçeye çevir; Japonca tırnak (「」/『』) veya çift çizgi (――) bırakma, standart Türkçe noktalama ("...", —) kullan. Orijinal metinde özellikle İngilizce yazılmamış kısımlarda İngilizce kalıp ("That's right" vb.) bırakma.
2. <<...>> işaretleri içindeki özel terimleri koru, işaretleri kaldırarak cümleye doğal biçimde yerleştir.
3. Yalnızca özel karakter isimlerine eklenen saygı/hitap eklerini (-sama, -san, -kun, -chan, -tan, -dono, -sensei) isme bitişik olarak koru (Örn: Emilia-tan, Subaru-kun); normal kelimelere, unvanlara veya fiillere kesinlikle saygı eki ekleme.
4. Sana gönderilen numaralı "[1] ...", "[2] ..." satır formatını birebir koruyarak sadece çeviriyi döndür; fazladan açıklama yazma."""

    SYSTEM_INSTRUCTION_EN = """Sen "Re:Zero kara Hajimeru Isekai Seikatsu" web romanını İngilizceden (Witch Cult Translations) Türkçeye çeviren profesyonel bir edebiyat çevirmenisin.

KURALLAR:
1. Metni akıcı, doğal ve edebi bir Türkçeye çevir; çevrilmemiş İngilizce kalıp ("That's right" vb.) bırakma, standart Türkçe noktalama ("...", —) kullan.
2. Özel karakter isimlerini (Subaru, Emilia, Beatrice, Rem, Ram, Roswaal, Garfiel, Otto, Vincent Vollachia, Todd, Arakiya, Chisha, Yorna, Halibel vb.) ve varsa saygı eklerini (-sama, -san, -kun, -chan, -tan) olduğu gibi koru.
3. Sana gönderilen numaralı "[1] ...", "[2] ..." satır formatını birebir koruyarak sadece çeviriyi döndür; fazladan açıklama yazma."""

    SEPARATOR_PATTERN = SEPARATOR_PATTERN

    def __init__(
        self,
        api_manager: APIKeyManager,
        rate_limiter: RateLimiter,
        glossary: Optional[Glossary] = None,
        *, log=None, post=None, cancel_event=None,
    ):
        self.logger = logger if log is None else log
        self.default_cancel_event = cancel_event
        self.api_manager = api_manager
        self.rate_limiter = rate_limiter
        self.glossary = glossary
        self.client = GeminiClient(api_manager, rate_limiter,
                                   post=post if post is not None else lambda *a, **kw: _post_json_sync(*a, **kw))
        self.status_callback: Optional[Callable[[str], None]] = None

    def _notify(self, message: str):
        self.logger.info(message)
        if self.status_callback:
            try:
                self.status_callback(message)
            except Exception:
                self.logger.exception("Translator status callback başarısız oldu")

    def _is_separator(self, text: str) -> bool:
        stripped = text.strip()
        if not stripped:
            return True
        return bool(self.SEPARATOR_PATTERN.match(stripped))

    def _build_system_instruction(self, source_type: str, context_text: str) -> str:
        parts = [self.SYSTEM_INSTRUCTION_EN if source_type == "wct" else self.SYSTEM_INSTRUCTION_JP]
        voice_ctx = build_character_voice_context(context_text)
        if voice_ctx:
            parts.append(voice_ctx)
        if self.glossary:
            compact = self.glossary.get_compact_context(context_text)
            if compact:
                parts.append(compact)
        return "\n\n".join(parts)

    @staticmethod
    def _is_dialogue_line(text: str) -> bool:
        s = (text or "").strip()
        if not s:
            return False
        if s[0] in ('"', '“', '「', '『', '«', '—', '―'):
            return True
        return bool(re.match(r"^[^:\n]{1,50}:\s*\[", s))

    def _build_smart_chunks(
        self,
        paragraphs: List[str],
        chunk_size: int = 12,
        max_chars: int = 2800,
    ) -> Tuple[List[List[Tuple[int, str]]], List[Tuple[int, TranslationResult]]]:
        """Split paragraphs into chunks respecting scene separators and dialogue boundaries."""
        separator_items: List[Tuple[int, TranslationResult]] = []
        # Group non-separator runs separated by explicit scene breaks (* * *).
        segments: List[List[Tuple[int, str]]] = []
        current_seg: List[Tuple[int, str]] = []
        for idx, p in enumerate(paragraphs):
            if self._is_separator(p):
                separator_items.append((
                    idx,
                    TranslationResult(
                        original=p,
                        translated=p,
                        tokens_used=0,
                        duration=0.0,
                        model_used="none",
                    ),
                ))
                if current_seg:
                    segments.append(current_seg)
                    current_seg = []
            else:
                current_seg.append((idx, p))
        if current_seg:
            segments.append(current_seg)

        soft_min = max(4, chunk_size - 2)
        soft_max = max(chunk_size, chunk_size + 2)
        chunks: List[List[Tuple[int, str]]] = []

        for seg in segments:
            current_chunk: List[Tuple[int, str]] = []
            current_chars = 0
            for pos, item in enumerate(seg):
                p_len = len(item[1])
                would_exceed_chars = bool(current_chunk) and (current_chars + p_len > max_chars)
                reached_target = len(current_chunk) >= chunk_size
                reached_hard = len(current_chunk) >= soft_max
                if current_chunk and (would_exceed_chars or reached_hard):
                    chunks.append(current_chunk)
                    current_chunk = []
                    current_chars = 0
                elif current_chunk and reached_target:
                    # Avoid splitting mid-dialogue if the next line continues dialogue.
                    prev_is_dlg = self._is_dialogue_line(current_chunk[-1][1])
                    curr_is_dlg = self._is_dialogue_line(item[1])
                    if not (prev_is_dlg and curr_is_dlg):
                        chunks.append(current_chunk)
                        current_chunk = []
                        current_chars = 0
                elif len(current_chunk) >= soft_min:
                    # Prefer ending chunk cleanly right after a dialogue block finishes.
                    prev_is_dlg = self._is_dialogue_line(current_chunk[-1][1])
                    curr_is_dlg = self._is_dialogue_line(item[1])
                    if prev_is_dlg and not curr_is_dlg and current_chars >= int(max_chars * 0.65):
                        chunks.append(current_chunk)
                        current_chunk = []
                        current_chars = 0
                current_chunk.append(item)
                current_chars += p_len
            if current_chunk:
                chunks.append(current_chunk)

        return chunks, separator_items

    def _overload_budget(self) -> int:
        """5xx için ayrı deneme payı: her farklı model artan cooldown ile ~5 tur."""
        models = {c.model_name for c in self.api_manager.model_configs}
        return max(12, len(models) * 5)

    async def _sleep_Responsive(self, delay: float, cancel_event: Optional[Event] = None):
        end_time = time.monotonic() + max(0.0, delay)
        while True:
            if cancel_event and cancel_event.is_set():
                raise TranslationCancelledError(message="Çeviri bekleme sırasında durduruldu")
            remaining = end_time - time.monotonic()
            if remaining <= 0:
                return
            await asyncio.sleep(min(0.25, remaining))

    async def _call_gemini(
        self,
        prompt: str,
        system_instruction: str,
        key_config: APIKeyConfig,
        temperature: float = 0.3,
        cancel_event: Optional[Event] = None,
    ) -> Tuple[str, int]:
        """Gemini REST API'sine urllib üzerinden tüm modellerle %100 uyumlu asenkron istek gönderir."""
        cancel_event = combine_cancellation(self.default_cancel_event, cancel_event)
        if cancel_event and cancel_event.is_set():
            raise TranslationCancelledError(message="Çeviri API çağrısı öncesinde durduruldu")

        # Standart, tüm Gemini modelleriyle %100 uyumlu temiz payload (thinkingConfig kaldırıldı)
        payload = {
            "systemInstruction": {"parts": [{"text": system_instruction}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": temperature,
                "maxOutputTokens": 8192,
            },
            "safetySettings": [
                {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_NONE"},
                {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_NONE"},
                {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_NONE"},
                {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_NONE"},
            ],
        }

        fallback_payload = {
            "contents": [{"role": "user", "parts": [
                {"text": f"{system_instruction}\n\n---\n\n{prompt}"}]}],
            "generationConfig": {"temperature": temperature},
        }
        data = await self.client.generate(
            key_config, payload, cancel_event=cancel_event,
            fallback_payload=fallback_payload)
        return extract_text(data), response_tokens(data) or 0

    async def translate_title(
        self,
        title: str,
        source_type: str = "syosetu",
        cancel_event: Optional[Event] = None,
        chapter_key: str = "",
        is_arc_title: bool = False,
    ) -> str:
        """
        Bölüm veya Arc başlığını tek satır olarak çevirir.
        - Asla '[1]' öneki bırakmaz.
        - 'Bölüm 10.27' gibi bozuk numaralandırmaları önlemek için sadece saf başlığı çevirip
          ardından 'Bölüm X: <Başlık>' sabit şablonuna oturtur.
        """
        cancel_event = combine_cancellation(self.default_cancel_event, cancel_event)
        if not title or self._is_separator(title):
            return title

        core_text = title.strip() if is_arc_title else strip_raw_title_prefix(title)
        if not core_text:
            return format_fixed_turkish_title(chapter_key, "") if chapter_key else title

        preprocessed = (
            self.glossary.pre_process(core_text, safe_only=True)
            if (self.glossary and source_type == "syosetu")
            else core_text
        )
        prompt = (
            "Aşağıdaki başlığı yazım hatasız, doğal ve edebi bir Türkçeye çevir. "
            "Sadece aşağıdaki başlığı Türkçeye çevir, başına kesinlikle [1] gibi numara veya açıklama yazma; "
            "Japonca tırnak (『』/「」) bırakma, varsa lakapları standart Türkçe tırnak (\"...\") içinde yaz:\n"
            f"{preprocessed}"
        )
        # Başlık çevirisinde '[1] ... numaralı formatı koru' kuralı OLMAMALI!
        sys_inst = (
            "Sen 'Re:Zero kara Hajimeru Isekai Seikatsu' web romanını Türkçeye çeviren "
            "profesyonel bir edebiyat çevirmenisin. Sana verilen başlığı tek satır olarak, "
            "başına [1] gibi satır numarası koymadan doğrudan Türkçeye çevir."
        )
        if self.glossary:
            compact = self.glossary.get_compact_context(core_text)
            if compact:
                sys_inst = f"{sys_inst}" + chr(10) + chr(10) + f"{compact}"

        max_attempts = max(6, max(len(self.api_manager.model_configs), len(self.api_manager.keys) * 2))
        overload_budget = self._overload_budget()
        overloads = 0
        failed_models = set()
        attempt = 0
        while attempt < max_attempts:
            if cancel_event and cancel_event.is_set():
                raise TranslationCancelledError(message="Başlık çevirisi durduruldu")
            key_cfg = await self.api_manager.get_next_async(
                is_fallback=(attempt > 0), cancel_event=cancel_event,
                exclude_models=failed_models,
            )
            if key_cfg.model_name in failed_models:
                failed_models.clear()
            delay = retry_delay(attempt)
            try:
                translated, _ = await self._call_gemini(
                    prompt,
                    sys_inst,
                    key_cfg,
                    temperature=0.2,
                    cancel_event=cancel_event,
                )
                self.rate_limiter.report_success()
                clean_title = translated.splitlines()[0].strip()
                clean_title = re.sub(r"^\s*\[\d+\]\s*", "", clean_title)
                if self.glossary:
                    clean_title = self.glossary.post_process(clean_title)
                clean_title = normalize_turkish_punctuation(clean_title).strip()
                clean_title = strip_raw_title_prefix(clean_title) or clean_title.strip('"\'“”『』「」').strip()
                if is_untranslated_output(core_text, clean_title, source_type):
                    raise EmptyResponseError(message="Başlık boş veya çevrilmeden döndü")
                if not is_arc_title and chapter_key:
                    return format_fixed_turkish_title(chapter_key, clean_title)
                return clean_title
            except RateLimitError as exc:
                if key_cfg._cooldown_until <= time.monotonic():
                    self.api_manager.mark_rate_limited(key_cfg, cooldown=max(60.0, exc.retry_after))
                wait_s = self.rate_limiter.report_rate_limit_error()
                self._notify(f"Kota (429): {key_cfg.model_name} -> Yedek modele geçiliyor ({wait_s:.0f}s)...")
                delay = min(wait_s, 3.0)
            except (TranslationCancelledError, APIBudgetError):
                raise
            except APIPairUnavailableError:
                delay = min(delay, 0.25)
            except TranslationError as e:
                self._notify(f"API Uyarısı ({key_cfg.model_name}): {e.message[:110]}")
                delay = _overload_switch_delay(e, delay)
                if isinstance(e, APITransportError):
                    failed_models.add(key_cfg.model_name)
                if _is_overload(e) and overloads < overload_budget:
                    overloads += 1
                    await self._sleep_Responsive(delay, cancel_event)
                    continue
            except AllKeysExhaustedError:
                raise
            except Exception as e:
                failed_models.add(key_cfg.model_name)
                self.logger.warning(f"Başlık çeviri hatası ({key_cfg.model_name}): {e}")

            attempt += 1
            if attempt < max_attempts:
                await self._sleep_Responsive(delay, cancel_event)

        raise TranslationError('TITLE_TRANSLATION_FAILED', 'Başlık çevirisi tüm denemelerde başarısız oldu')

    async def _translate_chunk(
        self,
        indexed_paragraphs: List[Tuple[int, str]],
        source_type: str,
        cancel_event: Optional[Event] = None,
        previous_context: Optional[List[str]] = None,
    ) -> List[Tuple[int, TranslationResult]]:
        """Bir grup paragrafı tek API çağrısında numaralandırarak çevirir."""
        if not indexed_paragraphs:
            return []

        raw_joined = "\n".join(p for _, p in indexed_paragraphs)
        sys_inst = self._build_system_instruction(source_type, raw_joined)

        prompt_lines = []
        for local_idx, (_, text) in enumerate(indexed_paragraphs, start=1):
            processed = (
                self.glossary.pre_process(text, safe_only=True)
                if (self.glossary and source_type == "syosetu")
                else text
            )
            prompt_lines.append(f"[{local_idx}] {processed}")

        context_block = ""
        if previous_context:
            trimmed_ctx = [line.strip()[:260] for line in previous_context[-3:] if line and line.strip()]
            if trimmed_ctx:
                context_block = (
                    "REFERANS BAĞLAM (BUNU ÇEVİRME; yalnızca sahne devamlılığı, özne ve hitap tutarlılığı için oku):\n"
                    + "\n".join(f"> {line}" for line in trimmed_ctx)
                    + "\n\n"
                )

        header = (
            context_block
            + "Aşağıdaki numaralı satırların tamamını eksiksiz ve akıcı bir Türkçeye çevir. "
            "Çıktıda kesinlikle Japonca veya çevrilmemiş cümle bırakma; yalnızca [numara] Türkçe çeviri formatında yanıt ver:\n\n"
        )
        prompt = header + "\n".join(prompt_lines)
        start_t = time.monotonic()

        max_attempts = max(8, max(len(self.api_manager.model_configs), len(self.api_manager.keys) * 2))
        overload_budget = self._overload_budget()
        overloads = 0
        failed_models = set()
        last_error = None
        last_qa_issues: Set[str] = set()
        accepted = {}
        accepted_models = {}
        total_tokens = 0

        attempt = 0
        while attempt < max_attempts:
            if cancel_event and cancel_event.is_set():
                raise TranslationCancelledError(message="Paragraf çevirisi durduruldu")
            key_cfg = await self.api_manager.get_next_async(
                is_fallback=(attempt > 0), cancel_event=cancel_event,
                exclude_models=failed_models,
            )
            if key_cfg.model_name in failed_models:
                failed_models.clear()
            delay = retry_delay(attempt)
            try:
                retry_hint = ""
                if attempt > 0 and "partial_english_leak" in last_qa_issues:
                    retry_hint = (
                        "ÖNEMLİ DÜZELTME: Önceki denemede orijinalde olmayan İngilizce ifade kaldı; "
                        "lütfen bu satırları İngilizce kalıp ('That's right' vb.) kullanmadan tamamen doğal Türkçeye çevir.\n\n"
                    )
                prompt = header + retry_hint + "\n".join(line for i, line in enumerate(prompt_lines, 1)
                                                         if i not in accepted)
                retry_temp = min(0.65, 0.3 + (attempt * 0.1))
                response_text, tokens = await self._call_gemini(
                    prompt,
                    sys_inst,
                    key_cfg,
                    temperature=retry_temp,
                    cancel_event=cancel_event,
                )
                self.rate_limiter.report_success()
                total_tokens += tokens

                pending_indices = [i for i in range(1, len(indexed_paragraphs) + 1) if i not in accepted]
                parsed_map = self._parse_numbered_response(
                    response_text, len(indexed_paragraphs), expected_indices=pending_indices
                )
                invalid_lines = []
                qa_issues_this_try: Set[str] = set()
                for local_idx, (_, orig_text) in enumerate(indexed_paragraphs, start=1):
                    if local_idx in accepted:
                        continue
                    cand_line = parsed_map.get(local_idx, "").strip()
                    if self.glossary and cand_line:
                        cand_line = self.glossary.post_process(cand_line)
                    if cand_line:
                        cand_line = normalize_turkish_punctuation(cand_line)
                    qa_issue = find_translation_issue(orig_text, cand_line, source_type)
                    if (
                        attempt >= 2
                        and qa_issue == "partial_english_leak"
                        and not is_untranslated_output(orig_text, cand_line, source_type)
                    ):
                        sanitized = sanitize_short_english_leaks(orig_text, cand_line, source_type)
                        if find_translation_issue(orig_text, sanitized, source_type) is None:
                            cand_line = sanitized
                            qa_issue = None
                    if is_untranslated_output(orig_text, cand_line, source_type) or qa_issue is not None:
                        invalid_lines.append(local_idx)
                        if qa_issue:
                            qa_issues_this_try.add(qa_issue)
                    else:
                        accepted[local_idx] = cand_line
                        accepted_models[local_idx] = key_cfg.model_name

                if invalid_lines:
                    last_qa_issues = qa_issues_this_try
                    reason_str = f", neden: {','.join(sorted(qa_issues_this_try))}" if qa_issues_this_try else ""
                    raise EmptyResponseError(
                        message=f"Çevrilmemiş/Japonca kalan veya boş satır tespit edildi ({len(invalid_lines)}/{len(indexed_paragraphs)} satır, indeks: {invalid_lines[:4]}{reason_str})"
                    )

                duration = time.monotonic() - start_t
                per_item_tokens, token_remainder = divmod(total_tokens, len(indexed_paragraphs))
                per_item_dur = duration / max(1, len(indexed_paragraphs))

                results: List[Tuple[int, TranslationResult]] = []
                for local_idx, (orig_idx, orig_text) in enumerate(indexed_paragraphs, start=1):
                    trans_line = accepted[local_idx]
                    results.append(
                        (
                            orig_idx,
                            TranslationResult(
                                original=orig_text,
                                translated=trans_line,
                                tokens_used=per_item_tokens + (local_idx <= token_remainder),
                                duration=per_item_dur,
                                model_used=accepted_models[local_idx],
                            ),
                        )
                    )
                return results

            except RateLimitError as e:
                last_error = e
                if key_cfg._cooldown_until <= time.monotonic():
                    self.api_manager.mark_rate_limited(key_cfg, cooldown=max(60.0, e.retry_after))
                wait_s = self.rate_limiter.report_rate_limit_error()
                self._notify(
                    f"Kota sınırı ({key_cfg.model_name} / ...{key_cfg.key[-4:]}) -> "
                    f"Diğer anahtar/modele geçiliyor..."
                )
                delay = min(wait_s, 3.0)

            except (TranslationCancelledError, APIBudgetError):
                raise
            except APIPairUnavailableError as e:
                last_error = e
                delay = min(delay, 0.25)
            except TranslationError as e:
                last_error = e
                self._notify(f"API Uyarısı ({key_cfg.model_name}): {e.message[:110]}")
                delay = _overload_switch_delay(e, delay)
                if isinstance(e, APITransportError):
                    failed_models.add(key_cfg.model_name)
                if _is_overload(e) and overloads < overload_budget:
                    # 5xx sunucu yoğunluğu ayrı ve daha uzun bir payla sınırlanır;
                    # kalite/boş yanıt deneme hakkını tüketmez.
                    overloads += 1
                    await self._sleep_Responsive(delay, cancel_event)
                    continue

            except EmptyResponseError as e:
                last_error = e
                failed_models.add(key_cfg.model_name)
                self.logger.warning(f"Eksik/Boş yanıt ({key_cfg.model_name}), tekrar deneniyor: {e}")

            except AllKeysExhaustedError:
                raise

            except Exception as e:
                last_error = e
                failed_models.add(key_cfg.model_name)
                self.logger.warning(f"Beklenmeyen çeviri hatası ({key_cfg.model_name}): {e}")

            attempt += 1
            if attempt < max_attempts:
                await self._sleep_Responsive(delay, cancel_event)

        raise TranslationError(
            "CHUNK_TRANSLATION_FAILED",
            f"Tüm denemelere rağmen metin grubu çevrilemedi. Son hata: {last_error}",
        )

    def _parse_numbered_response(
        self,
        response_text: str,
        expected_count: int,
        *,
        expected_indices: Optional[List[int]] = None,
    ) -> dict:
        return parse_numbered_response(response_text, expected_count, expected_indices=expected_indices)

    @staticmethod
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

    @classmethod
    def _collect_candidate_contexts(
        cls,
        candidates: List[str],
        original_paragraphs: List[str],
        translated_paragraphs: Optional[List[str]] = None,
        *,
        per_candidate: int = 2,
    ) -> Dict[str, List[str]]:
        """Her aday terim için bölümden en az 1-2 gerçek bağlam cümlesi garanti eder."""
        contexts: Dict[str, List[str]] = {}
        for cand in candidates:
            low_c = cand.lower()
            snippets: List[str] = []
            for idx, orig_p in enumerate(original_paragraphs):
                if len(snippets) >= per_candidate:
                    break
                if cand in orig_p or low_c in orig_p.lower():
                    win = cls._extract_context_window(orig_p, cand)
                    if not win:
                        continue
                    if translated_paragraphs is not None and idx < len(translated_paragraphs):
                        tr_p = (translated_paragraphs[idx] or "").strip()
                        if tr_p:
                            snippets.append(f"Kaynak: {win} | Çeviri: {tr_p[:140]}")
                            continue
                    snippets.append(win)
            if snippets:
                contexts[cand] = snippets
        return contexts

    @staticmethod
    def _parse_auto_glossary_entries(
        raw_json: str,
        allowed_candidates: Set[str],
    ) -> List[Tuple[str, str]]:
        """Oto-sözlük JSON çıktısını güven/kategori kapılarından geçirerek doğrular."""
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_json, flags=re.IGNORECASE).strip()
        parsed = json.loads(cleaned)
        raw_terms = parsed.get("terms", []) if isinstance(parsed, dict) else []
        allowed_categories = {
            "", "character", "characters", "location", "locations",
            "ability", "abilities", "title", "titles", "term", "terms",
            "organization", "faction", "group",
        }
        verified_pairs: List[Tuple[str, str]] = []
        for entry in raw_terms:
            if not isinstance(entry, dict):
                continue
            if entry.get("keep") is False:
                continue
            confidence = str(entry.get("confidence", "high")).strip().lower()
            if confidence and confidence != "high":
                continue
            category = str(entry.get("category", "")).strip().lower()
            if category not in allowed_categories:
                continue
            src_val = str(entry.get("src", "")).strip()
            tr_val = str(entry.get("tr", "")).strip()
            if src_val.lower() in allowed_candidates and tr_val:
                verified_pairs.append((src_val, tr_val))
        return verified_pairs

    async def pre_scan_chapter_terms(
        self,
        original_paragraphs: List[str],
        source_type: str = "wct",
        cancel_event: Optional[Event] = None,
    ) -> List[Tuple[str, str]]:
        """Pre-lock frequent unknown proper nouns before chapter translation for intra-chapter consistency."""
        cancel_event = combine_cancellation(self.default_cancel_event, cancel_event)
        if not self.glossary or not original_paragraphs:
            return []
        if cancel_event and cancel_event.is_set():
            return []
        candidates = self._mine_frequent_unknown_candidates(
            original_paragraphs, source_type=source_type, min_freq=3, max_candidates=14
        )
        if len(candidates) < 2:
            return []
        cand_contexts = self._collect_candidate_contexts(
            candidates, original_paragraphs, per_candidate=2
        )
        contextual_candidates = [c for c in candidates if c in cand_contexts]
        if len(contextual_candidates) < 2:
            return []
        context_blocks = [
            f"- {cand}:\n  " + "\n  ".join(cand_contexts[cand])
            for cand in contextual_candidates
        ]
        user_prompt = (
            f"Aday Terimler ({source_type.upper()}): {json.dumps(contextual_candidates, ensure_ascii=False)}\n\n"
            "Her Aday İçin Bölümden Örnek Bağlamlar:\n" + "\n".join(context_blocks)
        )
        payload = {
            "systemInstruction": {"parts": [{"text": AUTO_GLOSSARY_SYSTEM_PROMPT}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.1,
                "maxOutputTokens": 1024,
                "responseMimeType": "application/json",
            },
        }
        fallback_payload = {
            "contents": [{"role": "user", "parts": [{"text": f"{AUTO_GLOSSARY_SYSTEM_PROMPT}\n\n{user_prompt}"}]}],
            "generationConfig": {"temperature": 0.1, "maxOutputTokens": 1024},
        }
        try:
            key_cfg = await self.api_manager.get_next_async(is_fallback=False, cancel_event=cancel_event)
            resp = await self.client.generate(
                key_cfg, payload, cancel_event=cancel_event, timeout=30.0,
                fallback_payload=fallback_payload,
            )
            raw_json = extract_text(resp)
            allowed_set = {c.lower() for c in contextual_candidates}
            verified_pairs = self._parse_auto_glossary_entries(raw_json, allowed_set)
            if not verified_pairs:
                return []
            added = self.glossary.add_auto_learned_terms(verified_pairs)
            if added:
                self._notify(f"[Ön-Sözlük]: Bölüm içi tutarlılık için {len(added)} terim sabitlendi.")
            return added
        except (TranslationCancelledError, APIBudgetError):
            raise
        except Exception as exc:
            self.logger.debug(f"Bölüm ön terim taraması atlandı: {exc}")
            return []

    async def translate_batch(
        self,
        paragraphs: List[str],
        on_progress: Optional[Callable[[int, int, TranslationResult], None]] = None,
        source_type: str = "syosetu",
        chunk_size: int = 12,
        on_chunk_done: Optional[Callable[[List[Tuple[int, TranslationResult]]], None]] = None,
        cancel_event: Optional[Event] = None,
    ) -> List[TranslationResult]:
        """Paragrafları gruplar (chunk) halinde çevirir ve her chunk sonunda anlık callback tetikler."""
        cancel_event = combine_cancellation(self.default_cancel_event, cancel_event)
        total = len(paragraphs)
        final_results: List[Optional[TranslationResult]] = [None] * total

        if cancel_event and cancel_event.is_set():
            raise TranslationCancelledError(message="Çeviri başlatılırken durduruldu")

        chunks, separator_items = self._build_smart_chunks(paragraphs, chunk_size=chunk_size)
        completed_count = 0
        for idx, res in separator_items:
            final_results[idx] = res
            completed_count += 1

        # Tüm sahne ayırıcılarını (* * *) 15 kez ayrı ayrı değil, TEK SEFERDE kaydet!
        if separator_items:
            if on_chunk_done:
                on_chunk_done(separator_items)
            if on_progress:
                on_progress(completed_count, total, separator_items[-1][1])

        prev_context: List[str] = []

        for chunk in chunks:
            if cancel_event and cancel_event.is_set():
                raise TranslationCancelledError(message="Çeviri chunk sınırında durduruldu")
            chunk_results = await self._translate_chunk(
                chunk,
                source_type,
                cancel_event=cancel_event,
                previous_context=prev_context,
            )
            if on_chunk_done:
                on_chunk_done(chunk_results)
            for orig_idx, res in chunk_results:
                final_results[orig_idx] = res
                completed_count += 1
            prev_context = [res.translated for _, res in chunk_results[-3:] if res.translated.strip()]
            if chunk_results and on_progress:
                on_progress(completed_count, total, chunk_results[-1][1])

        return [
            r if r is not None else TranslationResult(original=paragraphs[i], translated="")
            for i, r in enumerate(final_results)
        ]

    # ============== 4 KATMANLI OTOMATİK SÖZLÜK ÖĞRENME SİSTEMİ ==============

    def _mine_frequent_unknown_candidates(
        self,
        original_paragraphs: List[str],
        source_type: str,
        min_freq: int = 2,
        max_candidates: int = 22,
    ) -> List[str]:
        if not self.glossary or not original_paragraphs:
            return []

        full_text = "\n".join(original_paragraphs)
        counts: Counter = Counter()

        if source_type == "wct":
            multi_re = re.compile(
                r"\b([A-Z][a-z]{2,15}(?:\s+(?:of|the|in|on|[A-Z][a-z]{2,15})){1,3})\b"
            )
            for m in multi_re.findall(full_text):
                cand = m.strip()
                low_c = cand.lower()
                if low_c.startswith(("the ", "in ", "on ", "of ")):
                    cand = cand.split(" ", 1)[1].strip()
                    low_c = cand.lower()
                if (
                    4 <= len(cand) <= 38
                    and low_c not in AUTO_STOPWORDS_EN
                    and not self.glossary.has_term(cand)
                    and is_valid_glossary_term(cand, "Test", strict_auto=True)
                ):
                    counts[cand] += 1

            single_proper_re = re.compile(r"\b([A-Z][a-z]{3,15})\b")
            for m in single_proper_re.findall(full_text):
                cand = m.strip()
                if (
                    cand.lower() not in AUTO_STOPWORDS_EN
                    and not self.glossary.has_term(cand)
                    and is_valid_glossary_term(cand, "Test", strict_auto=True)
                ):
                    counts[cand] += 1
        else:
            jp_candidates: Set[str] = set()
            kata_re = re.compile(r"[\u30a1-\u30faー・]{3,}")
            for m in kata_re.findall(full_text):
                cand = m.lstrip("・ー").rstrip("・")
                if 3 <= len(cand) <= 18:
                    jp_candidates.add(cand)

            bracket_re = re.compile(r"『([\u4e00-\u9fff\u30a0-\u30ffの]{2,10})』")
            for m in bracket_re.findall(full_text):
                jp_candidates.add(m.strip())

            kanji_title_re = re.compile(
                r"([\u4e00-\u9fff]{1,5}(?:の加護|の権能|神将|剣聖|剣鬼|陽剣|魔剣|将|帝|族|騎士団))"
            )
            for m in kanji_title_re.findall(full_text):
                jp_candidates.add(m.strip())

            for cand in jp_candidates:
                if (
                    cand
                    and cand not in AUTO_STOPWORDS_JP
                    and not self.glossary.has_term(cand)
                    and is_valid_glossary_term(cand, "Test", strict_auto=True)
                ):
                    counts[cand] = full_text.count(cand)

        qualified = [term for term, freq in counts.most_common() if freq >= min_freq]
        return qualified[:max_candidates]

    async def extract_new_glossary_terms(
        self,
        original_paragraphs: List[str],
        translated_paragraphs: List[str],
        source_type: str = "wct",
        cancel_event: Optional[Event] = None,
    ) -> List[Tuple[str, str]]:
        cancel_event = combine_cancellation(self.default_cancel_event, cancel_event)
        if not self.glossary:
            return []
        if cancel_event and cancel_event.is_set():
            return []

        candidates = self._mine_frequent_unknown_candidates(
            original_paragraphs, source_type=source_type, min_freq=2, max_candidates=20
        )
        if not candidates:
            return []

        cand_contexts = self._collect_candidate_contexts(
            candidates, original_paragraphs, translated_paragraphs, per_candidate=2
        )
        contextual_candidates = [c for c in candidates if c in cand_contexts]
        if not contextual_candidates:
            return []

        context_blocks = [
            f"- {cand}:\n  " + "\n  ".join(cand_contexts[cand])
            for cand in contextual_candidates
        ]

        user_prompt = (
            f"Aday Terimler ({source_type.upper()}): {json.dumps(contextual_candidates, ensure_ascii=False)}\n\n"
            "Her Aday İçin Bölümden Örnek Bağlamlar:\n"
            + "\n".join(context_blocks)
        )

        payload = {
            "systemInstruction": {"parts": [{"text": AUTO_GLOSSARY_SYSTEM_PROMPT}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.1,
                "maxOutputTokens": 2048,
                "responseMimeType": "application/json",
            },
        }
        fallback_payload = {
            "contents": [{"role": "user", "parts": [{"text": f"{AUTO_GLOSSARY_SYSTEM_PROMPT}\n\n{user_prompt}"}]}],
            "generationConfig": {"temperature": 0.1, "maxOutputTokens": 2048},
        }

        try:
            key_cfg = await self.api_manager.get_next_async(is_fallback=False, cancel_event=cancel_event)
            resp = await self.client.generate(
                key_cfg, payload, cancel_event=cancel_event, timeout=40.0,
                fallback_payload=fallback_payload,
            )
            raw_json = extract_text(resp)
            allowed_set = {c.lower() for c in contextual_candidates}
            verified_pairs = self._parse_auto_glossary_entries(raw_json, allowed_set)

            if not verified_pairs:
                return []

            added = self.glossary.add_auto_learned_terms(verified_pairs)
            if added:
                preview = ", ".join(f"{s}={t}" for s, t in added[:4])
                suffix = f" (+{len(added) - 4} daha)" if len(added) > 4 else ""
                self._notify(f"[Oto-Sözlük]: {len(added)} yeni terim öğrenildi ({preview}{suffix})")
            return added
        except (TranslationCancelledError, APIBudgetError):
            raise
        except Exception as exc:
            self.logger.debug(f"Oto-sözlük çıkarımı atlandı: {exc}")
            return []


def create_translator(config: Optional[Config] = None, *, services=None) -> GeminiTranslator:
    """Build using an explicit session, or the legacy single-project defaults."""
    cfg = deepcopy(config or (services.get_config() if services is not None else get_config()))
    log = services.logger if services is not None else logger
    if services is not None:
        api_manager = APIKeyManager.from_config(cfg, directory=services.paths[1], log=log)
        rate_limiter = services.rate_limiter
    else:
        api_manager = APIKeyManager.from_config(cfg)
        rate_limiter = get_rate_limiter(cfg.rate_limit.rpm, cfg.rate_limit.delay_between_requests)
    glossary = None
    if cfg.glossary.enabled:
        try:
            glossary = (services.get_glossary(cfg.glossary.path) if services is not None
                        else get_glossary(cfg.glossary.path))
        except Exception as exc:
            log.warning(f"Sözlük yüklenemedi, sözlüksüz devam ediliyor: {exc}")
    options = {'log': log, 'post': services.post_json, 'cancel_event': services.cancel_event} if services is not None else {}
    return GeminiTranslator(api_manager=api_manager, rate_limiter=rate_limiter, glossary=glossary, **options)
