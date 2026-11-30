"""Dynamic Re:Zero character speech-style hints injected only when a character appears in a chunk."""

import json
import re
from pathlib import Path
from typing import List, Optional, Tuple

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
) -> Tuple[Tuple[str, Tuple[str, ...], str], ...]:
    """Load auto-synced WCT Manual of Style character profiles without overriding curated Turkish profiles."""
    path = json_path if json_path is not None else (Path(__file__).resolve().parents[1] / "character_voices.json")
    if not path.is_file():
        return ()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return ()
    raw_chars = payload.get("characters") if isinstance(payload, dict) else None
    if not isinstance(raw_chars, list):
        return ()

    curated_triggers = {
        t.lower()
        for _name, triggers, _note in CHARACTER_VOICE_PROFILES
        for t in triggers
    }
    curated_names = {name.lower() for name, _t, _n in CHARACTER_VOICE_PROFILES}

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
        # Skip characters already covered by curated Turkish voice profiles.
        if name.lower() in curated_names or any(t.lower() in curated_triggers for t in triggers):
            continue
        extras.append((name, triggers, note))
    return tuple(extras)


ALL_CHARACTER_VOICE_PROFILES: Tuple[Tuple[str, Tuple[str, ...], str], ...] = (
    CHARACTER_VOICE_PROFILES + _load_external_voice_profiles()
)

_COMPILED_VOICE_PROFILES: Tuple[Tuple[str, Tuple[re.Pattern, ...], str], ...] = tuple(
    (name, tuple(_compile_trigger(t) for t in triggers), note)
    for name, triggers, note in ALL_CHARACTER_VOICE_PROFILES
)


def _trigger_matches(text: str, trigger: str) -> bool:
    return bool(_compile_trigger(trigger).search(text))


def build_character_voice_context(text: str, max_characters: int = 8) -> str:
    """Return concise voice guidelines for the most prominent characters mentioned in the chunk."""
    if not text or not text.strip():
        return ""
    scored: List[Tuple[int, int, str]] = []
    for order_idx, (_name, patterns, note) in enumerate(_COMPILED_VOICE_PROFILES):
        hits = sum(len(pat.findall(text)) for pat in patterns)
        if hits > 0:
            scored.append((-hits, order_idx, f"- {note}"))
    if not scored:
        return ""
    scored.sort()
    matched = [item[2] for item in scored[:max_characters]]
    return "KARAKTER KONUŞMA ÜSLUBU (Yalnızca bu parçadaki diyalog tonu için sadık rehber):\n" + "\n".join(matched)
