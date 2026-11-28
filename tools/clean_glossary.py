"""
EMT Translator - Sözlük Temizleme ve Kalite Denetim Aracı (Glossary Sanitizer & Auditor)

Özellikler:
- glossary.json içindeki diyalog cümlelerini, ünlemleri, yarım kalmış ifadeleri,
  bağlamsız kazınmış sıradan günlük kelimeleri ve yanlış çevirileri temizler/düzeltir.
- `--audit` kipiyle dosyayı değiştirmeden tutarsızlık, çakışma, çevrilmemiş unvan
  ve biçimsel bozukluk raporu üretir.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from typing import Dict, List, Set, Tuple

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

GLOSSARY_PATH = ROOT_DIR / "glossary.json"
CATEGORIES = ("characters", "locations", "abilities", "terms", "honorifics")

_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]")
_HIRA_RE = re.compile(r"[\u3040-\u309f]")

# Characters kategorisine yanlışlıkla sızan sıradan/parça İngilizce kelimeler
BAD_CHARACTER_WORDS: Set[str] = {
    "characters", "minor", "minor characters", "earth", "spider", "great", "rabbit",
    "black", "serpent", "white", "whale", "dragon's", "scales", "camp", "beloved",
    "children", "destruction", "divine", "church", "sisters", "armed", "rebellion",
    "gustekan", "imperial", "army", "civil", "insect", "cage", "tribe", "iron",
    "pleiades", "sealing", "conflict", "village", "attack", "manor", "augria",
    "sand", "dunes", "battle", "aihiya", "swamp", "castour", "field", "redonas",
    "plateau", "trias", "domain", "history", "stone", "forest", "emergence",
    "castle", "flugel's", "tree", "conquest", "escape", "house", "invasion",
    "royal", "loot", "incident", "lugunican", "subversive", "conspiracy",
    "permafrost", "capital", "watchtower", "expedition", "raid", "abduction",
    "family", "plague", "selection", "silver", "flower", "dance", "tongues",
    "subjugation", "sloth", "blight", "wolgarm", "fall", "flying", "cataclysm",
    "disaster", "party", "siege", "empire", "cult", "kingdom", "emilia's", "mother",
    "emilia's mother", "black dog", "gunshuu", "gunshuu a", "gunshuu b", "gunshuu c",
    "gunshuu d", "hinansho", "hitobito", "hiansho", "tsuma", "haha", "chichi",
    "anchisukiru",
    # Sıradan İngilizce kelimelerle çarpışan soyad / tekil parçalar
    "gold", "fang", "muse", "pivot", "crane", "grace", "mild", "vague", "chap",
    "null", "hitosashiyubi",
}

BAD_CHARACTER_JP: Set[str] = {
    "群衆", "警備員", "避難所の人々", "レグルスの妻", "リリアナの母", "リリアナの父",
    "人差し指", "ゴールド", "ファング",
}

# Characters içinde olup aslında 'terms' kategorisine taşınması gereken olay/grup adları
MOVE_CHAR_TO_TERMS: Set[str] = {
    "earth spider", "土蜘蛛",
    "ginunhive armed rebellion", "imperial civil war", "pleiades sealing conflict",
    "attack on miload manor", "loot house incident", "lugunican subversive conspiracy",
    "pleiades watchtower expedition", "sanctuary incident", "wolgarm incident",
    "destruction of chaosflame", "battle of aihiya swamp", "アイヒア湿地帯攻防戦",
    "battle of castour field", "カスツール平原の戦い", "battle of redonas plateau",
    "battle of the trias domain", "トリアス領の戦い", "emergence of kugelschreiber castle",
    "great escape", "大逃走", "invasion of the royal castle", "raid of argyle manor",
    "silver flower dance of picoutatte", "ピックタットの銀華乱舞",
    "subjugation of the blight dragon", "邪龍討滅戦", "fall of guaral",
    "siege on the abellux castle",
}

# Yanlış kategoride bulunan geçerli kayıtlar: (eski_cat, anahtar) -> (yeni_cat, hedef_tr)
RELOCATE_ENTRIES: Dict[Tuple[str, str], Tuple[str, str]] = {
    ("abilities", "剣奴孤島"): ("locations", "Gladyatör Adası"),
    ("abilities", "剣狼"): ("terms", "Kılıç Kurdu"),
    ("abilities", "屍剣豪"): ("terms", "Kadavra Kılıç Ustası"),
    ("abilities", "背剣者"): ("terms", "Kılıç Sırtlayan"),
    ("terms", "菜月・昴"): ("characters", "Subaru Natsuki"),
    ("terms", "菜月・昂"): ("characters", "Subaru Natsuki"),
    ("terms", "ベアトリーゼ"): ("characters", "Beatrice"),
    ("terms", "ラム・メイザース"): ("characters", "Ram Mathers"),
    ("terms", "ナツキ・シュバルツ"): ("characters", "Natsuki Schwarz"),
    ("terms", "Natsuki Schwartz"): ("characters", "Natsuki Schwartz"),
    ("terms", "Frederica Tinsel"): ("characters", "Frederica Tinsel"),
    ("terms", "ベっちん"): ("characters", "Bettchin"),
    ("terms", "メイエルズ"): ("characters", "Meyers"),
    ("terms", "アイリス"): ("characters", "Iris"),
    ("terms", "ヴィータ"): ("characters", "Vita"),
    ("terms", "アル・クラリスタ"): ("abilities", "Al Clarista"),
    ("terms", "アル・クラウゼリア"): ("abilities", "Al Clauseria"),
    ("terms", "アイスブランドアーツ"): ("abilities", "Buz Kılıcı Sanatları"),
    ("terms", "アイスブランド・アーツ"): ("abilities", "Buz Kılıcı Sanatları"),
    ("terms", "コンプレス・アゴニー"): ("abilities", "Compress Agony"),
    ("terms", "魂婚呪"): ("abilities", "Ruh Evliliği Laneti"),
    ("terms", "茨の呪い"): ("abilities", "Diken Laneti"),
    ("terms", "水の羽衣亭"): ("locations", "Su Tüyü Hanı"),
}

# Japonca metinde sözlükte yer almaması gereken sıradan günlük kelimeler, zamirler, deyimler ve diyaloglar
COMMON_JP_STOPWORDS: Set[str] = {
    "お前", "自分", "他人", "あの人", "その人", "彼女", "彼女たち", "彼ら", "人間", "女の子", "男の子",
    "美女", "何か", "全て", "すべて", "大抵", "本来", "当然", "特別", "絶対", "不明", "不可解", "存在",
    "強い", "強者", "走る", "選ぶ", "閉じる", "溶けて", "見られた", "生きている", "信じてる",
    "やり直せる", "思い通りになる", "知れ渡っていた", "育たなさそう", "目を離しておけない",
    "死んでくれるか", "死に直して", "致命傷を負った", "同じシリーズの次巻",
    "１時間目", "２時間目", "二番目", "七番", "一名", "二人分", "一歩", "指先", "薬指",
    "血管", "石塊", "砂風", "夜泣き", "外れ", "甘さ", "空想", "実感", "価値", "才能",
    "後悔", "破壊", "否定", "短縮", "圧縮", "対処", "保険", "交渉", "試験", "試練",
    "記憶", "名前", "運命", "幸福", "不幸", "人生", "暴力", "恐怖", "希望", "信仰",
    "正義", "勇気", "節制", "思慮", "謙虚", "怒り", "黄色", "灰色", "見えない",
    "チェック", "チャンネル", "いめーじ", "すろーぷ", "でーと", "でぃてーる",
    "いれぎゅらー", "ぱーふぇくと", "えんたーていめんと", "ショッキング", "ママ",
    "いい子", "愚か者", "臆病者", "問題児", "落伍者", "異常者", "危険人物", "足手まとい",
    # Bağlamsız 『...』 taramasıyla sızan sıradan kelimeler / yanlış çeviriler / diyalog parçaları
    "割り物", "無音", "迷子", "決壊", "崩落", "遠回り", "婚姻", "支持者", "反逆者",
    "差別主義者", "冷血漢", "亜人趣味", "愛息", "愛娘", "司書", "女好き", "主従",
    "肉食獣", "物見", "容れ物", "死穴", "幼児化", "不殺", "殺さず", "悪足掻き",
    "服毒自殺", "自画自賛", "刷り込み", "舞台装置", "晴れ舞台", "明日の明日", "画線法",
    "喰い", "墓所", "老苦", "極彩色", "長っ舌", "奈落", "共感覚", "人誑し",
    "オセロ", "トーキョータワー", "スペシャルフォース", "花嫁", "賢人", "聖女",
    "執行者", "観覧者", "礼賛者", "跳躍者", "美食", "怪腕", "色付き", "腑分け",
    "攻撃色", "流法", "魔都", "城塞都市", "時間遡行", "異世界召喚", "英雄幻想",
    "最優", "魔女", "皇太子", "最も", "優れたる", "騎士", "魔法", "戦士", "怪物",
    "本物", "偽物", "領域", "選択肢", "殺意", "正夢", "夢物語", "初対面", "初再会",
    "初めて再会", "幸運", "盟約", "無敵", "謀反", "転移", "非戦闘員", "剣技",
    "謎の屋敷", "星下", "殺人は", "オットーくん", "オットーさん", "姫さん", "お師様",
    "きゃーわーいーいー", "オットー兄ィらしいぜ", "強く生きろよ", "それは僕も思いますね",
    "そんな殺生な", "決まりを壊してもいいよ", "タイミングだけはいい男ね",
    "どこかで見たような幸せ", "みんな仲良く", "自分探しの旅", "仲間たちの生存時間",
    "試験内容", "存在しなかった足場", "特別アレルギー", "一致団結パワー",
    "ゼロカラツギハグイセカイセイカツ", "出戻ったウィップフロック", "棚上げするカグリコン",
    "見違えたクルルキアック", "ベア子・尻ウォー", "異世界ウォンテッド",
    "オズムンドの躊躇い", "パックの真似っ子", "私の騎士様", "コンプレス", "アゴニー",
    "幼女使い", "入れ替え人形", "棒振り", "角四つ", "三つ首", "隠し弾", "巨眼",
    "ルバス・キツナ", "ツキバ・ルスナ", "スツバ・ルキナ", "ルツス・キナバ",
    "バキツ・ルスナ", "ナツキ・スバル偽装殺人事件",
}

# İngilizce sıradan tekil kelimeler veya jenerik figüran kayıtları
COMMON_EN_STOPWORDS: Set[str] = {
    "one", "world", "crowd", "chin", "ton", "old man", "captain", "boss",
    "terminology", "magic", "spirit", "dragon", "curse", "undead", "witch",
    "security guard", "regulus's wife", "liliana's mother", "liliana's father",
    "admirer", "diva", "random attacker", "world timeline", "number 184",
    "his excellency", "emilia's mother", "lupugana",
}

# Bilinen yanlış/tutarsız çevirilerin kesin kanonik düzeltmeleri: (cat, src) -> tr
CANONICAL_FIXES: Dict[Tuple[str, str], str] = {
    # Büyük Günahlar & Cadılar (tutarlı kanonik terminoloji)
    ("terms", "暴食"): "Oburluk",
    ("terms", "強欲"): "Açgözlülük",
    ("terms", "怠惰"): "Tembellik",
    ("terms", "憤怒"): "Öfke",
    ("terms", "色欲"): "Şehvet",
    ("terms", "傲慢"): "Kibir",
    ("terms", "嫉妬"): "Kıskançlık",
    ("terms", "憂鬱"): "Melankoli",
    ("terms", "虚飾"): "Kibirbazlık",
    ("terms", "Witch of Pride"): "Kibir Cadısı",
    ("terms", "傲慢の魔女"): "Kibir Cadısı",
    ("terms", "Witch of Vanity"): "Kibirbazlık Cadısı",
    ("terms", "Witch of Vainglory"): "Kibirbazlık Cadısı",
    ("terms", "虚飾の魔女"): "Kibirbazlık Cadısı",
    ("terms", "虚飾ルート"): "Kibirbazlık Rotası",
    ("terms", "Witch of Gluttony"): "Oburluk Cadısı",
    ("terms", "暴食の魔女"): "Oburluk Cadısı",
    ("terms", "Warlock of Melancholy"): "Melankoli Büyücüsü",
    ("terms", "憂鬱の魔人"): "Melankoli Büyücüsü",
    # Oburluk üçlüsü & tutulma
    ("terms", "星食"): "Yıldız Tutulması",
    ("terms", "悪食"): "Tuhaf Yiyici",
    ("terms", "美食家"): "Gurme",
    ("terms", "飽食"): "Doygunluk",
    # Metia tutarlılığı
    ("terms", "Meteor"): "Metia",
    ("terms", "ミーティア"): "Metia",
    # Unvan ve kurum düzeltmeleri
    ("terms", "親竜王国"): "Ejderha Dostu Krallık",
    ("terms", "選帝の儀"): "İmparator Seçimi Töreni",
    ("terms", "灼熱公"): "Kavurucu Dük",
    ("terms", "モロー子爵"): "Vikont Moreau",
    ("terms", "Divine Protection"): "İlahi Koruma",
    ("terms", "聖域の盾"): "Sığınağın Kalkanı",
    ("terms", "逆鱗"): "Ejderha Pulu",
    ("terms", "魔獣の女王"): "Büyülü Canavar Kraliçesi",
    ("terms", "最悪の魔獣"): "En Korkunç Büyülü Canavar",
    ("terms", "悪辣翁"): "Zalim İhtiyar",
    ("terms", "虫籠族"): "Böcek Kafesi Kabilesi",
    ("terms", "アベルクスの奇跡"): "Abellux Mucizesi",
    ("terms", "マグリッツァの断頭台"): "Magrizza Giyotini",
    ("terms", "不死王の秘蹟"): "Ölümsüz Kralın Gizli Ayini",
    # İngilizce kalmış olay/grup isimleri
    ("terms", "Earth Spider"): "Toprak Örümceği",
    ("terms", "土蜘蛛"): "Toprak Örümceği",
    ("terms", "Ginunhive Armed Rebellion"): "Ginunhive Silahlı İsyanı",
    ("terms", "Imperial Civil War"): "İmparatorluk İç Savaşı",
    ("terms", "Pleiades Sealing Conflict"): "Pleiades Mühürleme Çatışması",
    ("terms", "Attack on Miload Manor"): "Miload Konağı Saldırısı",
    ("terms", "Loot House Incident"): "Çalıntı Mallar Deposu Olayı",
    ("terms", "Lugunican Subversive Conspiracy"): "Lugunica Yıkıcı Komplosu",
    ("terms", "Pleiades Watchtower Expedition"): "Pleiades Gözetleme Kulesi Seferi",
    ("terms", "Sanctuary Incident"): "Sığınak Olayı",
    ("terms", "Wolgarm Incident"): "Wolgarm Olayı",
    # Priestella yazım birliği
    ("locations", "Pristella City Hall"): "Priestella Belediye Binası",
    ("locations", "プリステラ市庁舎"): "Priestella Belediye Binası",
    ("locations", "Pristella Watergate"): "Priestella Su Kapısı",
    ("locations", "プリステラ水門"): "Priestella Su Kapısı",
    ("locations", "Pristella Plaza"): "Priestella Meydanı",
    ("locations", "プリステラ広場"): "Priestella Meydanı",
    # E.M.T / E.M.M nokta birliği (Katakana ・ yerine standart nokta)
    ("terms", "Ｅ・Ｍ・Ｔ"): "E.M.T",
    ("terms", "Ｅ・Ｍ・Ｍ"): "E.M.M",
    # Karakterler
    ("characters", "リゲル"): "Rigel",
}

# Bilerek aynı Türkçe karşılığı paylaşan geçerli eşanlamlı/yazım varyantları (audit false-positive önleyici)
ALLOWED_TR_SYNONYM_GROUPS: List[Set[str]] = [
    {"魔導具", "魔法器", "ミーティア"},
    {"大災", "大災厄"},
    {"竜の血", "龍の血"},
    {"プレアデス隊", "プレアデス戦団"},
    {"帝国の血", "帝族の血"},
    {"龍の眼", "龍眼"},
    {"アイスブランドアーツ", "アイスブランド・アーツ"},
    {"不死王の秘儀", "不死王の秘蹟"},
    {"菜月・昴", "菜月・昂"},
    {"剣奴島", "剣奴孤島"},
    {"星詠み", "星読み"},
    {"青き稲妻", "青き雷光"},
    {"黒狗", "Black Dog"},
    {"聖域の墓所", "魔女の墓所"},
    {"太陽姫", "Sun Princess"},
    {"白蜘蛛", "White Spider"},
    {"神龍教会", "Divine Dragon Church"},
    {"竜歴石", "Dragon History Stone"},
    {"虫籠族", "Insect Cage Tribe"},
    {"ガオラル", "グァラル"},
    {"伝心の加護", "念話の加護"},
    {"プレアデス", "プレイアデス"},
]

_UNTRANSLATED_TITLE_RE = re.compile(
    r"\b(Viscount|Baroness|Baron|Marquis|Countess|Duke|Duchess|Emperor|Empress|"
    r"Kingdom|Empire|Incident|Rebellion|Conspiracy|Expedition|Conflict|"
    r"Attack on|Battle of|Witch of|Sin Archbishop|Divine Protection|Authority of)\b"
)


def is_corrupted_or_sentence_key(key: str, val: str) -> bool:
    """Anahtarın bir terim değil, cümle/diyalog veya bozuk parça olup olmadığını denetler."""
    k = key.strip()
    v = val.strip()
    if not k or not v:
        return True

    bad_chars = ("。", "、", "！", "？", "!", "?", "…", "――", "——", "『", "』", "「", "」", "～", "~")
    if any(c in k for c in bad_chars) or any(c in v for c in ("――", "——", "『", "』", "...")):
        return True

    if re.search(
        r"(ッ{2,}|ぁ{2,}|ぉ{2,}|えええ|あああ|おおお|ッス|っちゃ|かしら|だーぁ|たまーぇ|ですわ|だぜ|だな|だろ|じゃねえ|ください|ました|らしいぜ|思います)",
        k,
    ):
        return True

    # Cümle edat yapısı (yalnız 'の' iyelik içeren gerçek terimler korunur)
    if re.search(r"[ァ-ヶ一-龯](は|が|を|に|へ|で|と|から|なら|たら)[ァ-ヶ一-龯ぁ-ん]", k):
        if k not in {
            "死に戻り", "扉渡り", "風除け", "矢避け", "星詠み", "星読み", "魂洗い",
            "名前喰い", "記憶喰い", "血染めの花嫁", "精霊喰らい", "飛竜繰り", "飛竜乗り",
            "腸狩り", "虎狩", "魔獣使い", "陽剣使い", "目利きの加護", "風見の加護",
            "集める加護", "刈り取りの加護",
        }:
            return True

    # Edatla biten yarım Japonca parçalar (örn. "殺人は")
    if re.search(r"[ァ-ヶ一-龯](は|が|を|に|へ|で|と|も|の)$", k):
        return True

    low_k = k.lower()
    if low_k.endswith((" of", " and", " the", " of the", "-", "-like")):
        return True
    if " and " in low_k or " of the first" in low_k:
        return True
    if re.search(r"[a-z][A-Z]", k) and "McMahon" not in k:
        return True

    if "(" in k or ")" in k or "（" in k or "）" in k:
        return True

    return False


def _is_allowed_synonym_set(keys: List[str]) -> bool:
    key_set = set(keys)
    return any(key_set.issubset(group) for group in ALLOWED_TR_SYNONYM_GROUPS)


def audit_glossary_data(data: dict) -> Dict[str, List[str]]:
    """Sözlük verisini 5 kategoride denetler; bulunan sorunları raporlar."""
    issues: Dict[str, List[str]] = {
        "corrupted_or_sentence": [],
        "stopwords": [],
        "untranslated_in_tr": [],
        "duplicate_jp_to_same_tr": [],
        "target_has_cjk": [],
        "case_or_typo": [],
    }

    for cat in ("characters", "locations", "abilities", "terms"):
        entries = data.get(cat, {})
        if not isinstance(entries, dict):
            continue

        tr_to_jp: Dict[str, List[str]] = defaultdict(list)

        for k, v in entries.items():
            k_c = str(k).strip()
            v_c = str(v).strip()
            low_k = k_c.lower()

            if is_corrupted_or_sentence_key(k_c, v_c):
                issues["corrupted_or_sentence"].append(f"[{cat}] {k_c} => {v_c}")

            if cat == "characters" and (low_k in BAD_CHARACTER_WORDS or k_c in BAD_CHARACTER_JP):
                issues["stopwords"].append(f"[{cat}] {k_c} => {v_c}")
            elif cat != "characters" and (k_c in COMMON_JP_STOPWORDS or low_k in COMMON_EN_STOPWORDS):
                issues["stopwords"].append(f"[{cat}] {k_c} => {v_c}")

            if _CJK_RE.search(v_c):
                issues["target_has_cjk"].append(f"[{cat}] {k_c} => {v_c}")

            if cat in ("terms", "abilities", "locations") and _UNTRANSLATED_TITLE_RE.search(v_c):
                issues["untranslated_in_tr"].append(f"[{cat}] {k_c} => {v_c}")

            if cat != "characters" and re.search(r"[a-zçğıöşü][A-ZÇĞİÖŞÜ]", v_c):
                issues["case_or_typo"].append(f"[{cat}] {k_c} => {v_c}")

            if _CJK_RE.search(k_c) and cat in ("terms", "abilities", "locations"):
                tr_to_jp[v_c.lower()].append(k_c)

        for tr_low, jp_keys in tr_to_jp.items():
            if len(jp_keys) >= 2 and not _is_allowed_synonym_set(jp_keys):
                issues["duplicate_jp_to_same_tr"].append(
                    f"[{cat}] '{tr_low}' <= {jp_keys}"
                )

    return issues


def atomic_write_json(path: Path, data: dict) -> None:
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        os.replace(temp_name, path)
    finally:
        Path(temp_name).unlink(missing_ok=True)


def sanitize_glossary_data(data: dict) -> Tuple[dict, List[Tuple[str, str, str]], int]:
    """Sözlük sözlüğünü (dict) bellek içinde temizler; (yeni_veri, silinenler, düzeltilen_sayı) döner."""
    cleaned: Dict[str, Dict[str, str]] = {
        "characters": {},
        "locations": {},
        "abilities": {},
        "terms": {},
        "honorifics": dict(data.get("honorifics", {})),
    }

    removed_log: List[Tuple[str, str, str]] = []
    fixed_count = 0

    # 1. CHARACTERS Temizliği
    for k, v in data.get("characters", {}).items():
        k_clean = str(k).strip()
        v_clean = str(v).strip()
        low_k = k_clean.lower()

        if low_k in MOVE_CHAR_TO_TERMS:
            cleaned["terms"][k_clean] = v_clean
            continue

        if low_k in BAD_CHARACTER_WORDS or k_clean in BAD_CHARACTER_JP:
            removed_log.append(("characters", k_clean, v_clean))
            continue

        if any(x in low_k for x in ("gunshuu", "hitobito", "no tsuma", "no haha", "no chichi", "anchisukiru")):
            removed_log.append(("characters", k_clean, v_clean))
            continue

        if is_corrupted_or_sentence_key(k_clean, v_clean):
            removed_log.append(("characters", k_clean, v_clean))
            continue

        cleaned["characters"][k_clean] = v_clean

    # 2. LOCATIONS, ABILITIES, TERMS Temizliği + Kategori Taşıma
    for cat in ("locations", "abilities", "terms"):
        for k, v in data.get(cat, {}).items():
            k_clean = str(k).strip()
            v_clean = str(v).strip()
            low_k = k_clean.lower()

            if k_clean in COMMON_JP_STOPWORDS or low_k in COMMON_EN_STOPWORDS:
                removed_log.append((cat, k_clean, v_clean))
                continue

            if is_corrupted_or_sentence_key(k_clean, v_clean):
                removed_log.append((cat, k_clean, v_clean))
                continue

            reloc = RELOCATE_ENTRIES.get((cat, k_clean))
            if reloc is not None:
                new_cat, new_tr = reloc
                cleaned[new_cat][k_clean] = new_tr
                fixed_count += 1
                continue

            cleaned[cat][k_clean] = v_clean

    # 3. Kesin kanonik çeviri düzeltmeleri
    for (cat, src_k), tr_v in CANONICAL_FIXES.items():
        old_val = cleaned[cat].get(src_k)
        if old_val != tr_v:
            fixed_count += 1
        cleaned[cat][src_k] = tr_v

    meta = dict(data.get("meta", {}))
    meta["preserve_honorifics"] = meta.get("preserve_honorifics", True)
    meta["version"] = "6.0"
    meta["description"] = "Re:Zero EN/JP -> TR Verified Master Glossary"

    final_data = {
        "meta": meta,
        "characters": cleaned["characters"],
        "locations": cleaned["locations"],
        "abilities": cleaned["abilities"],
        "terms": cleaned["terms"],
        "honorifics": cleaned["honorifics"],
    }
    return final_data, removed_log, fixed_count


def sanitize_glossary(glossary_path: Path = GLOSSARY_PATH, audit_only: bool = False) -> int:
    if not glossary_path.exists():
        print(f"Hata: {glossary_path} bulunamadı!")
        return 2

    with open(glossary_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    if audit_only:
        issues = audit_glossary_data(data)
        total_issues = sum(len(v) for v in issues.values())
        print("============================================================")
        print(f"SÖZLÜK KALİTE DENETİM RAPORU ({glossary_path.name})")
        print(f"Toplam bulgu: {total_issues}")
        print("------------------------------------------------------------")
        for kind, items in issues.items():
            print(f"  - {kind:<26}: {len(items)}")
            for sample in items[:25]:
                print(f"      * {sample}")
            if len(items) > 25:
                print(f"      ... (+{len(items) - 25} daha)")
        print("============================================================")
        return 1 if total_issues > 0 else 0

    before_counts = {cat: len(data.get(cat, {})) for cat in CATEGORIES}
    total_before = sum(before_counts.values())

    final_data, removed_log, fixed_count = sanitize_glossary_data(data)
    atomic_write_json(glossary_path, final_data)

    after_counts = {cat: len(final_data.get(cat, {})) for cat in CATEGORIES}
    total_after = sum(after_counts.values())

    print("============================================================")
    print("✓ SÖZLÜK CERRAHİ TEMİZLİĞİ TAMAMLANDI!")
    print(f"  Temizlik Öncesi Toplam : {total_before} kayıt")
    print(f"  Silinen Hatalı/Sıradan : {len(removed_log)} kayıt")
    print(f"  Düzeltilen/Taşınan     : {fixed_count} kayıt")
    print(f"  Kalan Temiz Terim      : {total_after} kayıt")
    print("------------------------------------------------------------")
    for cat in CATEGORIES:
        print(f"  - {cat:<12}: {before_counts[cat]:>4} -> {after_counts[cat]:>4}")
    print("============================================================")

    post_issues = audit_glossary_data(final_data)
    rem_issues = sum(len(v) for v in post_issues.values())
    print(f"  Temizlik Sonrası Denetim Bulgusu: {rem_issues}")
    if rem_issues:
        for kind, items in post_issues.items():
            for sample in items[:10]:
                print(f"    [!] {kind}: {sample}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="EMT Translator Sözlük Temizleyici ve Denetçisi")
    parser.add_argument("--path", type=Path, default=GLOSSARY_PATH, help="glossary.json yolu")
    parser.add_argument("--audit", action="store_true", help="Değişiklik yapmadan yalnızca kalite denetimi yap")
    args = parser.parse_args()
    return sanitize_glossary(args.path, audit_only=args.audit)


if __name__ == "__main__":
    raise SystemExit(main())
