"""Dynamic Re:Zero character speech-style hints injected only when a character appears in a chunk."""

import json
import re
import threading
from pathlib import Path
from typing import Iterable, List, Optional, Set, Tuple

USER_VOICES_FILENAME = "user_character_voices.json"
_BUNDLED_VOICES_PATH = Path(__file__).resolve().parents[1] / "character_voices.json"
_VOICE_LOCK = threading.RLock()
_ACTIVE_USER_VOICES_PATH: Optional[Path] = None

# (canonical_name, triggers, concise Turkish voice guidance)
CHARACTER_VOICE_PROFILES: Tuple[Tuple[str, Tuple[str, ...], str], ...] = (
    (
        "Subaru",
        ("Subaru", "Barusu", "スバル", "菜月昴", "バルス"),
        "Subaru: Modern, samimi ve esprili günlük Türkçe; iç monologları akıcı ve doğal.",
    ),
    (
        "Emilia",
        ("Emilia", "エミリア", "リア"),
        "Emilia: Nazik, yumuşak ve hafif eski moda ifadeler kullanan dürüst üslup.",
    ),
    (
        "Beatrice",
        ("Beatrice", "Beako", "Betty", "ベアトリス", "ベア子"),
        "Beatrice: Kendinden emin, hafif kibirli ama şefkatli; cümle sonlarında uygun yerlerde 'sanırım / doğrusu' (kashira) tonu.",
    ),
    (
        "Roswaal",
        ("Roswaal", "ロズワール"),
        "Roswaal: Teatral, kibar ve yer yer uzatmalı-alaycı soylu konuşma tonu.",
    ),
    (
        "Rem",
        ("Rem", "レム"),
        "Rem: Saygılı, kibar ve adanmış üslup (Subaru'ya 'Subaru-kun' hitabını koru).",
    ),
    (
        "Ram",
        ("Ram", "ラム"),
        "Ram: Keskin, iğneleyici, özgüvenli ve az sözle çok şey söyleyen ton.",
    ),
    (
        "Garfiel",
        ("Garfiel", "ガーフィール"),
        "Garfiel: Sert, enerjik, yer yer kaba/sokak ağzı ve atasözümsü benzetmeler.",
    ),
    (
        "Otto",
        ("Otto", "オットー"),
        "Otto: Kibar, telaşlı ama pratik tüccar üslubu; genelde saygılı hitap.",
    ),
    (
        "Vincent",
        ("Vincent", "Abel", "ヴィンセント", "アベル"),
        "Vincent/Abel: Soğukkanlı, buyurgan, üstten bakan imparator dili; gereksiz samimiyetten kaçın.",
    ),
    (
        "Priscilla",
        ("Priscilla", "プリシラ"),
        "Priscilla: Mağrur, küçümseyici ve soylu hitap; dünyayı kendi etrafında gören edalı ton.",
    ),
    (
        "Aldebaran",
        ("Aldebaran", "Al", "アルデバラン"),
        "Aldebaran (Al): Rahat, umursamaz, argo tınılı ve alaycı günlük konuşma.",
    ),
    (
        "Julius",
        ("Julius", "ユリウス"),
        "Julius: Resmî, ölçülü, nazik ve şövalye vakarına uygun düzgün Türkçe.",
    ),
    (
        "Reinhard",
        ("Reinhard", "ラインハルト"),
        "Reinhard: Mütevazı, saygılı, sakin ve ölçülü şövalye üslubu.",
    ),
    (
        "Felt",
        ("Felt", "フェルト"),
        "Felt: Asi, patavatsız, hızlı ve sokak dili tınılı konuşma.",
    ),
    (
        "Anastasia",
        ("Anastasia", "アナスタシア"),
        "Anastasia: Sıcak ama kurnaz, hesaplî tüccar tonu.",
    ),
    (
        "Echidna",
        ("Echidna", "エキドナ"),
        "Echidna: Entelektüel, meraklı, uzun ve çözümleyici ama hafif alaycı üslup.",
    ),
    (
        "Cecilus",
        ("Cecilus", "セシルス"),
        "Cecilus: Neşeli, abartılı, sahne yıldızı edasıyla konuşan özgüvenli ton.",
    ),
    (
        "Todd",
        ("Todd", "トッド"),
        "Todd: Sakin, soğukkanlı, pratik ve duygusuz askerî mantık tonu.",
    ),
    (
        "Yorna",
        ("Yorna", "ヨルナ"),
        "Yorna: Zarif, anaç ama otoriter ve olgun konuşma tonu.",
    ),
    (
        "Halibel",
        ("Halibel", "ハリベル"),
        "Halibel: Tembelce rahat, samimi ve ağırbaşlı üslup.",
    ),
    (
        "Petra",
        ("Petra", "ペトラ"),
        "Petra: Çocuksu canlılık ama olgunlaşan sorumluluk duygusuyla kibar ve samimi ton.",
    ),
    (
        "Frederica",
        ("Frederica", "フレデリカ"),
        "Frederica: Terbiyeli, nazik, abla şefkati taşıyan düzgün hizmetkâr üslubu.",
    ),
    (
        "Meili",
        ("Meili", "メィリィ"),
        "Meili: Çocuksu, hafif uzatmalı ve şakacı ama ürpertici tınılı konuşma.",
    ),
    (
        "Shaula",
        ("Shaula", "シャウラ"),
        "Shaula: Aşırı enerjik, samimi ve argo tınılı konuşma; Subaru'ya 'Usta' (Master) diye hitap eder.",
    ),
    (
        "Wilhelm",
        ("Wilhelm", "ヴィルヘルム"),
        "Wilhelm: Ağırbaşlı, saygılı, vakur yaşlı kılıç ustası dili.",
    ),
    (
        "Crusch",
        ("Crusch", "クルシュ"),
        "Crusch: Kesin, vakur, komutan edalı ve dürüst soylu üslup.",
    ),
    (
        "Heinkel",
        ("Heinkel", "ハインケル"),
        "Heinkel: Alaycı, bıkkın, kaba saba ama yer yer acı gerçekçi konuşma tonu.",
    ),
    (
        "Petelgeuse",
        ("Petelgeuse", "ペテルギウス"),
        "Petelgeuse: Fanatik, törensel, coşkulu ve 'çalışkanlık/gayret' vurgulu deli vaiz üslubu.",
    ),
    (
        "Regulus",
        ("Regulus", "レグルス"),
        "Regulus: Kendini beğenmiş, uzun ve bencil nutuklar çeken, sürekli 'haklarım' vurgusu yapan kibirli ton.",
    ),
    (
        "Spica",
        ("Spica", "Louis", "スピカ", "ルイ"),
        "Spica: Çocuksu, sade, kısa ve içten tepkiler (erken dönem Louis olarak kurnaz/oyuncu).",
    ),
)


_KATAKANA_ONLY_RE = re.compile(r"^[ァ-ヴー]+$")


def _compile_trigger(trigger: str) -> re.Pattern:
    if any(ord(ch) > 127 for ch in trigger):
        # Short katakana nicknames (e.g. リア) must not match inside longer words like リアル / シリアス / エリア.
        if len(trigger) <= 2 and _KATAKANA_ONLY_RE.match(trigger):
            return re.compile(rf"(?<![ァ-ヴー]){re.escape(trigger)}(?![ァ-ヴー])")
        return re.compile(re.escape(trigger))
    return re.compile(rf"\b{re.escape(trigger)}\b")


def _load_external_voice_profiles(
    json_path: Optional[Path] = None,
    excluded_names: Optional[Iterable[str]] = None,
    excluded_triggers: Optional[Iterable[str]] = None,
) -> Tuple[Tuple[str, Tuple[str, ...], str], ...]:
    """Load auto-synced WCT Manual of Style character profiles without overriding higher-priority profiles."""
    path = Path(json_path) if json_path is not None else _BUNDLED_VOICES_PATH
    if not path.is_file():
        return ()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return ()
    raw_chars = payload.get("characters") if isinstance(payload, dict) else None
    if not isinstance(raw_chars, list):
        return ()

    if excluded_triggers is None:
        seen_triggers: Set[str] = {
            t.lower()
            for _name, triggers, _note in CHARACTER_VOICE_PROFILES
            for t in triggers
        }
    else:
        seen_triggers = {str(t).lower() for t in excluded_triggers}

    if excluded_names is None:
        seen_names: Set[str] = {name.lower() for name, _t, _n in CHARACTER_VOICE_PROFILES}
    else:
        seen_names = {str(n).lower() for n in excluded_names}

    extras: List[Tuple[str, Tuple[str, ...], str]] = []
    for item in raw_chars:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        note = str(item.get("note") or "").strip()
        triggers_raw = item.get("triggers")
        if not name or not note or not isinstance(triggers_raw, list):
            continue
        triggers = tuple(str(t).strip() for t in triggers_raw if str(t).strip())
        if not triggers:
            continue
        # Skip characters already covered by higher-priority profiles.
        if name.lower() in seen_names or any(t.lower() in seen_triggers for t in triggers):
            continue
        seen_names.add(name.lower())
        seen_triggers.update(t.lower() for t in triggers)
        extras.append((name, triggers, note))
    return tuple(extras)


ALL_CHARACTER_VOICE_PROFILES: Tuple[Tuple[str, Tuple[str, ...], str], ...] = ()
_COMPILED_VOICE_PROFILES: Tuple[Tuple[str, Tuple[re.Pattern, ...], str], ...] = ()


def reload_character_voices(user_voices_path: Optional[Path] = None) -> int:
    """Reload active character voice profiles in priority order: curated -> user JSON -> bundled JSON."""
    global ALL_CHARACTER_VOICE_PROFILES, _COMPILED_VOICE_PROFILES, _ACTIVE_USER_VOICES_PATH

    seen_names: Set[str] = {name.lower() for name, _t, _n in CHARACTER_VOICE_PROFILES}
    seen_triggers: Set[str] = {
        t.lower()
        for _name, triggers, _note in CHARACTER_VOICE_PROFILES
        for t in triggers
    }

    resolved_user_path = Path(user_voices_path) if user_voices_path is not None else None
    user_profiles: Tuple[Tuple[str, Tuple[str, ...], str], ...] = ()
    if resolved_user_path is not None and resolved_user_path.is_file():
        user_profiles = _load_external_voice_profiles(
            resolved_user_path,
            excluded_names=seen_names,
            excluded_triggers=seen_triggers,
        )
        for name, triggers, _note in user_profiles:
            seen_names.add(name.lower())
            seen_triggers.update(t.lower() for t in triggers)

    bundled_profiles = _load_external_voice_profiles(
        _BUNDLED_VOICES_PATH,
        excluded_names=seen_names,
        excluded_triggers=seen_triggers,
    )

    combined = CHARACTER_VOICE_PROFILES + user_profiles + bundled_profiles
    compiled = tuple(
        (name, tuple(_compile_trigger(t) for t in triggers), note)
        for name, triggers, note in combined
    )

    with _VOICE_LOCK:
        ALL_CHARACTER_VOICE_PROFILES = combined
        _COMPILED_VOICE_PROFILES = compiled
        _ACTIVE_USER_VOICES_PATH = resolved_user_path
        return len(ALL_CHARACTER_VOICE_PROFILES)


reload_character_voices(None)


def _trigger_matches(text: str, trigger: str) -> bool:
    return bool(_compile_trigger(trigger).search(text))


def build_character_voice_context(text: str, max_characters: int = 8) -> str:
    """Return concise voice guidelines for the most prominent characters mentioned in the chunk."""
    if not text or not text.strip():
        return ""
    with _VOICE_LOCK:
        compiled_profiles = _COMPILED_VOICE_PROFILES
    scored: List[Tuple[int, int, str]] = []
    for order_idx, (_name, patterns, note) in enumerate(compiled_profiles):
        hits = sum(len(pat.findall(text)) for pat in patterns)
        if hits > 0:
            scored.append((-hits, order_idx, f"- {note}"))
    if not scored:
        return ""
    scored.sort()
    matched = [item[2] for item in scored[:max_characters]]
    return "KARAKTER KONUŞMA ÜSLUBU (Yalnızca bu parçadaki diyalog tonu için sadık rehber):\n" + "\n".join(matched)
