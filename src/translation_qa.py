"""Zero-quota rule-based post-translation quality checks and faithful proofread guard."""

import re
from typing import Optional

_CJK_RE = re.compile(r"[\u3040-\u309f\u30a0-\u30ff\u3400-\u4dbf\u4e00-\u9fff]")
_ASCII_WORD_RE = re.compile(r"\b[A-Za-z]{2,}\b")
_EN_FUNCTION_WORDS = frozenset({
    "the", "and", "that", "with", "from", "this", "they", "would", "could", "should",
    "there", "their", "which", "about", "into", "have", "been", "were", "what", "when",
    "where", "while", "because", "through", "before", "after", "without", "within",
    "between", "against", "though", "although", "however", "something", "nothing",
    "everything", "someone", "himself", "herself", "themselves", "already", "still",
    "never", "always", "didn", "wasn", "weren", "couldn", "wouldn", "shouldn",
})


_EN_DIALOGUE_LEAK_RE = re.compile(
    r"(?:"
    r"\b(?:that['’]s\s+(?:right|true|all|fine|it|why|not|what)"
    r"|of\s+course"
    r"|i\s+see"
    r"|wait\s+a\s+(?:minute|second|moment)"
    r"|hold\s+on"
    r"|never\s+mind"
    r"|no\s+way"
    r"|come\s+on"
    r"|let['’]s\s+go"
    r"|oh\s+no"
    r"|you\s+know"
    r"|by\s+the\s+way"
    r"|excuse\s+me"
    r"|what\s+the\s+hell"
    r"|thank\s+you"
    r"|i['’]m\s+sorry)\b"
    r"|(?<![A-Za-zğüşöçıİĞÜŞÖÇ])(?:tch|tsk)(?![A-Za-zğüşöçıİĞÜŞÖÇ])"
    r")",
    re.IGNORECASE,
)
_SEPARATOR_ONLY_RE = re.compile(r"^[\s\*\-\—\―\=\~\+\_◊◆◇□■●○△▽※✦✧★☆]+$")
_DASH_BEFORE_SUFFIX_RE = re.compile(r"(――|——)(['’][A-Za-zğüşöçıİĞÜŞÖÇ]+)")


def normalize_turkish_punctuation(text: str) -> str:
    """Normalize leftover Japanese quotes/dashes into clean Turkish typography."""
    if not text:
        return text
    stripped = text.strip()
    if not stripped or _SEPARATOR_ONLY_RE.match(stripped):
        return text

    out = text
    # Strip Japanese brackets right inside already-quoted ASCII quotes: "「...」" -> "..."
    out = re.sub(r'(["“])[「『]+', r'\1', out)
    out = re.sub(r'[」』]+(["”])', r'\1', out)
    # Convert remaining Japanese corner brackets to standard Turkish double quotes.
    out = out.translate(str.maketrans({"「": '"', "」": '"', "『": '"', "』": '"'}))
    # Fix malformed dash-before-Turkish-apostrophe collisions like "Arbalest――'in".
    out = _DASH_BEFORE_SUFFIX_RE.sub(r"\2", out)
    # Convert Japanese double horizontal bar / double em-dash to a single em-dash.
    out = re.sub(r"―{2,}|—{2,}", "—", out)
    return out


def has_partial_english_leak(orig_text: str, trans_text: str, source_type: str) -> bool:
    """Detect untranslated English clauses or interjections leaked inside a Turkish translation."""
    t_clean = (trans_text or "").strip()
    if not t_clean:
        return False

    # Catch unmistakable short English dialogue/interjection leaks in both WCT and Syosetu.
    o_low = (orig_text or "").lower()
    for match in _EN_DIALOGUE_LEAK_RE.finditer(t_clean):
        leaked = match.group(0).lower()
        if source_type == "wct" or leaked not in o_low:
            return True

    if len(t_clean) < 35:
        return False
    words = [w.lower() for w in _ASCII_WORD_RE.findall(t_clean)]
    if len(words) < 6:
        return False
    func_hits = sum(1 for w in words if w in _EN_FUNCTION_WORDS)
    # Require multiple unambiguous English function words so character names never trigger.
    if func_hits >= 4 and (func_hits / len(words)) >= 0.18:
        return True
    # Check for a contiguous run of 5+ English words containing at least 2 function words.
    tokens = re.findall(r"[A-Za-zğüşöçıİĞÜŞÖÇ]+", t_clean)
    run = []
    for tok in tokens:
        if tok.isascii() and tok.isalpha():
            run.append(tok.lower())
        else:
            if len(run) >= 5 and sum(1 for w in run if w in _EN_FUNCTION_WORDS) >= 2:
                return True
            run = []
    if len(run) >= 5 and sum(1 for w in run if w in _EN_FUNCTION_WORDS) >= 2:
        return True
    return False


def is_severely_truncated(orig_text: str, trans_text: str, source_type: str) -> bool:
    """Detect severe summarization or dropped clauses compared to the source paragraph."""
    o_clean = (orig_text or "").strip()
    t_clean = (trans_text or "").strip()
    if not o_clean or not t_clean:
        return True
    if source_type == "wct":
        if len(o_clean) >= 180 and len(t_clean) < int(len(o_clean) * 0.24):
            return True
    else:
        # Japanese is denser than Turkish; Turkish output is typically longer than Japanese input.
        if len(o_clean) >= 90 and len(t_clean) < int(len(o_clean) * 0.35):
            return True
    return False


def find_translation_issue(orig_text: str, trans_text: str, source_type: str) -> Optional[str]:
    """Return an issue code if a translated paragraph fails zero-quota QA, else None."""
    t_clean = (trans_text or "").strip()
    if not t_clean:
        return "empty"
    if _CJK_RE.search(t_clean):
        return "untranslated_cjk"
    if has_partial_english_leak(orig_text, t_clean, source_type):
        return "partial_english_leak"
    if is_severely_truncated(orig_text, t_clean, source_type):
        return "truncated_or_summarized"
    return None
