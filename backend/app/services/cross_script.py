"""
Compares names written in Arabic and in Latin letters by their consonants.

Vowels are mostly unwritten in Arabic and spelled freely in English, so "بركة"/"Barakah" and
"سالم"/"Salem" only agree on consonants. A trailing vowel is kept because it separates names such as
سالم (Salem) and سلمى (Salma).
"""
import re
from difflib import SequenceMatcher
from functools import lru_cache
from typing import List, Optional

from app.services.rag.arabic_normalizer import normalize_arabic_text

_AR = {
    "ب": "b", "ت": "t", "ث": "t", "ج": "j", "ح": "h", "خ": "k", "د": "d", "ذ": "d", "ر": "r", "ز": "z", "س": "s",
    "ش": "s", "ص": "s", "ض": "d", "ط": "t", "ظ": "z", "غ": "g", "ف": "f", "ق": "k", "ك": "k", "ل": "l", "م": "m",
    "ن": "n", "ه": "h", "پ": "b", "چ": "s", "ڤ": "f", "گ": "g",
}
_LATIN_PAIRS = [("sh", "s"), ("ch", "s"), ("kh", "k"), ("gh", "g"), ("th", "t"), ("dh", "d"), ("ph", "f"), ("ck", "k")]
_LATIN = {"c": "k", "q": "k", "p": "b", "v": "f", "x": "s"}

ARABIC = re.compile(r"[ء-ي]")
LATIN = re.compile(r"[a-z]", re.I)


def skeleton(word: str) -> str:
    """Consonants of one name word, with 'A' appended when it ends in a vowel."""
    word = normalize_arabic_text(word)
    if ARABIC.search(word):
        word = re.sub(r"[^ء-يپچڤگ]", "", word)
        if word.startswith("ال") and len(word) > 4:
            word = word[2:]
        ends_open = len(word) > 2 and word[-1] in "اهيء"
        body = word[:-1] if len(word) > 2 and word[-1] == "ه" else word
        out = "".join(_AR.get(ch, "") for ch in body)
    else:
        word = re.sub(r"[^a-z]", "", word)
        if word.startswith(("al", "el")) and len(word) > 4:
            word = word[2:]
        ends_open = len(word) > 2 and bool(re.search(r"(?:[aeiouy]|[aeiou]h)$", word))
        word = re.sub(r"(?<=[aeiou])h$", "", word)
        word = re.sub(r"c(?=[eiy])", "s", word)
        for pair, single in _LATIN_PAIRS:
            word = word.replace(pair, single)
        out = "".join(_LATIN.get(ch, ch) for ch in word if ch not in "aeiouyw")
    out = re.sub(r"(.)\1+", r"\1", out)
    return out + ("A" if ends_open and out else "")


def same_name(a: str, b: str) -> bool:
    """True when one word is Arabic, the other Latin, and both are plausibly the same name."""
    if bool(ARABIC.search(a)) == bool(ARABIC.search(b)):
        return False
    sa, sb = skeleton_cached(a), skeleton_cached(b)
    # Two consonants are too few to tell names apart
    return len(sa.rstrip("A")) >= 3 and sa == sb


def name_variants(token: str) -> List[str]:
    """Arabic attaches ل (for), ب (with) and و (and) to the following name."""
    out = [token]
    if ARABIC.match(token):
        out += [token[len(p):] for p in ("لل", "ل", "ب", "و", "ف") if token.startswith(p) and len(token) - len(p) >= 4]
    return out


@lru_cache(maxsize=20000)
def skeleton_cached(word: str) -> str:
    return skeleton(word)


def _words(name: str) -> List[str]:
    return [w for w in re.split(r"[\s\-.,]+", name) if w and w.lower() not in ("al", "el") and w != "ال"]


# Letters that transliteration mixes up
_LOOSE = str.maketrans({"z": "t", "d": "t", "s": "t", "j": "g", "h": "", "A": ""})


def _loose(word: str) -> str:
    return re.sub(r"(.)+", r"", skeleton(word).translate(_LOOSE))


def names_agree(latin: Optional[str], arabic: Optional[str]) -> bool:
    """Whether a Latin and an Arabic full name plausibly spell the same person."""
    if not latin or not arabic:
        return False
    a, b = _words(latin), _words(arabic)
    if len(a) != len(b):
        # "ABD ALLAH" / "عبدالله": the words may be joined differently, but none may be missing
        return "".join(map(_loose, a)) == "".join(map(_loose, b))
    for x, y in zip(a, b):
        sx, sy = _loose(x), _loose(y)
        if sx != sy and (min(len(sx), len(sy)) <= 2 or SequenceMatcher(None, sx, sy).ratio() < 0.74):
            return False
    return True
