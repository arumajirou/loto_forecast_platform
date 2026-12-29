"""Which natural language a text is written in, as far as the thinking modes need to know."""

from __future__ import annotations

import re

NONE = "記号だけ"
# Words that are also common in English or as names in formulas (no, y) are left out.
_COMMON = {
    "英語": "the is of and to so we it that this then not are with for need if from".split(),
    "スペイン語": "el la los las de que es en por para con una un se entonces si".split(),
    "ドイツ語": "der die das und ist ein eine von zu mit nicht den also wir es sind dann".split(),
}


def language_of(text: str) -> str:
    """Kana mean Japanese and Hangul Korean; Han characters without kana mean Chinese. A few such
    characters inside a long English text do not count. Other texts go by their common words."""
    kana = len(re.findall(r"[\u3040-\u30ff]", text))
    hangul = len(re.findall(r"[\uac00-\ud7a3]", text))
    han = len(re.findall(r"[\u4e00-\u9fff]", text))
    words = re.findall(
        r"[^\W\d_]+", re.sub(r"[\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7a3]", " ", text)
    )
    # An English word is worth about two characters of these scripts.
    if kana + hangul + han >= max(4, len([w for w in words if len(w) > 1])):
        if hangul > kana + han:
            return "韓国語"
        return "日本語" if kana * 10 >= han else "中国語"
    lowered = [w.casefold() for w in words]
    counts = {name: sum(w in common for w in lowered) for name, common in _COMMON.items()}
    best = max(counts, key=lambda name: counts[name])
    return best if counts[best] >= 3 else NONE
