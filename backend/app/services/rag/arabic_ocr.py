"""
Repairs Arabic that OCR returned backwards, before it is indexed for search.

On some images (several synthetic ID cards among them) Tesseract reads Arabic as if it ran left to right:
every word comes out with its letters reversed ("ةيوهلا" for "الهوية") and the words of a line in visual order.
Search then cannot match an Arabic question. Field extraction has its own handling and is not changed here.

Whether a page is backwards is judged from letter positions that Arabic does not allow: no word starts with
ة or ى, and a word ending in "لا" is almost always a reversed "ال..." prefix. A page is repaired only when the
backwards signs clearly outnumber the normal ones, so correctly read pages are left exactly as they are.
"""
import re
from typing import List

ARABIC_LETTER = re.compile(r"[ء-ي]")
_LETTERS_ONLY = re.compile(r"[^ء-ي]")


def _core(word: str) -> str:
    return _LETTERS_ONLY.sub("", word)


def _signs(word: str) -> tuple:
    """(normal, backwards) evidence from one word."""
    core = _core(word)
    if len(core) < 3:
        return 0, 0
    normal = backwards = 0
    if core[0] in "ةى":
        backwards += 1
    if core[-1] in "ةى":
        normal += 1
    if core.startswith("ال") and len(core) > 3:
        normal += 1
    if core.endswith("لا") and len(core) > 3:
        backwards += 1
    return normal, backwards


def looks_backwards(words: List[str]) -> bool:
    normal = backwards = 0
    for w in words:
        if ARABIC_LETTER.search(w):
            n, b = _signs(w)
            normal += n
            backwards += b
    return backwards >= 2 and backwards >= 2 * normal


def _fix_misreads(word: str) -> str:
    """'!' or '|' or a stray '١' read for the letter alef next to Arabic letters."""
    word = re.sub(r"(?<=[ء-ي])[!١]|[!١](?=[ء-ي])", "ا", word)
    return word.strip("|")


def repair_backwards_arabic(words: List[str], line_ids: List[object]) -> List[str]:
    """
    Words of one page in reading order, with Arabic restored when the page was read backwards.
    `line_ids` gives each word's line, so runs of Arabic words are put back in order within their line only.
    """
    if not looks_backwards(words):
        return words
    # OCR can reverse most words of a line and still read one correctly: a word with its own evidence
    # follows it, a word without any follows the page
    fixed = []
    for w in words:
        if not ARABIC_LETTER.search(w):
            fixed.append(w)
            continue
        normal, backwards = _signs(w)
        fixed.append(_fix_misreads(w if normal > backwards else w[::-1]))
    out: List[str] = []
    i = 0
    while i < len(fixed):
        if ARABIC_LETTER.search(fixed[i]):
            j = i
            while j < len(fixed) and ARABIC_LETTER.search(fixed[j]) and line_ids[j] == line_ids[i]:
                j += 1
            out.extend(reversed(fixed[i:j]))
            i = j
        else:
            out.append(fixed[i])
            i += 1
    return out
