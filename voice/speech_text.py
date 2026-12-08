#
# SPDX-License-Identifier: BSD 2-Clause License
#

"""Turn text into wording that NeuTTS can speak naturally.

Two sources feed NeuTTS and both need this treatment:

- Tool replies from the submarine simulator, written for a screen: unit abbreviations
  ("280 C"), symbols ("%"), zero-padded bearings ("040") and the vessel prefix ("HMS").
- Phonellm's own replies, which can contain long numbers ("12345") and the same symbols.

Long digit runs are read digit by digit ("12345" -> "one two three four five"), because that is
how serials, IDs and codes are spoken. Shorter numbers ("60", "100") are left for the TTS engine
to read as words. Pure standard library, so it has no dependencies.
"""

import re

_DIGIT_WORDS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"]
_TEENS = ["ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen",
          "eighteen", "nineteen"]
_TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]

# Numbers up to this many digits are spoken as words ("60" -> "sixty"). Longer runs such as
# "12345" are spoken digit by digit, the way codes and serials are read out.
MAX_WORDED_DIGITS = 3

# Bearings and headings are read digit by digit: "040" -> "zero four zero".
_BEARING = re.compile(r"\b(bearing|course|heading)(\s+)(\d{3})\b", re.IGNORECASE)

_UNITS = [
    (re.compile(r"(\d)\s*°\s*C\b"), r"\1 degrees Celsius"),
    (re.compile(r"(\d)\s*C\b"), r"\1 degrees Celsius"),
    (re.compile(r"(\d)\s*%"), r"\1 percent"),
    (re.compile(r"(\d)\s*km\b"), r"\1 kilometres"),
    (re.compile(r"(\d)\s*m\b"), r"\1 metres"),
    (re.compile(r"(\d)\s*kn\b"), r"\1 knots"),
    (re.compile(r"(\d)\s*kPa\b"), r"\1 kilopascals"),
    (re.compile(r"\bkn\b"), "knots"),
]

# Thousands separators inside a number: "12,345" -> "12345" so the whole number is spelled out.
_THOUSANDS = re.compile(r"(?<=\d),(?=\d{3}\b)")
# Every number, including decimals ("19.5"). A sentence-ending dot is not part of a number.
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_LETTER_DIGIT = re.compile(r"(?<=[A-Za-z])(?=\d)")

_VESSEL_PREFIX = re.compile(r"\bHMS\b")

# Symbols and markup that do not survive speech. Brackets and similar become a pause.
_PAUSE_CHARS = re.compile(r"[()\[\]{}<>|]")
_DASHES = re.compile(r"\s*[—–]\s*|\s+-\s+")
_STRAY_SYMBOLS = re.compile(r"[*_#`~^]+")
_SPACE_BEFORE_PUNCT = re.compile(r"\s+([,.;:!?])")


def _spell_bearing(match: re.Match) -> str:
    digits = " ".join(_DIGIT_WORDS[int(d)] for d in match.group(3))
    return f"{match.group(1)}{match.group(2)}{digits}"


def _under_thousand_words(n: int) -> str:
    """0-999 as English words: 60 -> "sixty", 280 -> "two hundred and eighty"."""
    if n < 10:
        return _DIGIT_WORDS[n]
    if n < 20:
        return _TEENS[n - 10]
    if n < 100:
        tens, ones = divmod(n, 10)
        return _TENS[tens] + (f"-{_DIGIT_WORDS[ones]}" if ones else "")
    hundreds, rest = divmod(n, 100)
    head = f"{_DIGIT_WORDS[hundreds]} hundred"
    return f"{head} and {_under_thousand_words(rest)}" if rest else head


def _digits_as_words(digits: str) -> str:
    """Each digit on its own: "12345" -> "one two three four five"."""
    return " ".join(_DIGIT_WORDS[int(ch)] for ch in digits)


def _spell_number(match: re.Match) -> str:
    """Speak a number: short ones as words, long digit runs one digit at a time.

    "60" -> "sixty", "280" -> "two hundred and eighty", "12345" -> "one two three four five",
    "19.5" -> "nineteen point five".
    """
    whole, _, fraction = match.group(0).partition(".")
    if len(whole) <= MAX_WORDED_DIGITS:
        spoken = _under_thousand_words(int(whole))
    else:
        spoken = _digits_as_words(whole)
    if fraction:
        spoken += " point " + _digits_as_words(fraction)
    return spoken


def _rewrite(text: str) -> str:
    """Apply every speech rewrite without trimming or adding punctuation."""
    text = _BEARING.sub(_spell_bearing, text)
    text = _THOUSANDS.sub("", text)
    for pattern, replacement in _UNITS:
        text = pattern.sub(replacement, text)
    text = _LETTER_DIGIT.sub(" ", text)  # "C7" -> "C 7" so the letter is not run into the number
    text = _NUMBER.sub(_spell_number, text)
    text = _VESSEL_PREFIX.sub("H M S", text)
    text = text.replace("&", " and ")
    text = _DASHES.sub(", ", text)
    text = _PAUSE_CHARS.sub(", ", text)
    text = _STRAY_SYMBOLS.sub("", text)
    text = _SPACE_BEFORE_PUNCT.sub(r"\1", text)
    text = re.sub(r"(,\s*){2,}", ", ", text)
    return re.sub(r"\s+", " ", text)


def to_speech(text: str | None) -> str:
    """Rewrite a complete reply as speakable English, ending with punctuation."""
    if not text:
        return ""
    text = _rewrite(text).strip(" ,")
    if text and text[-1] not in ".!?":
        text += "."
    return text


def speakable_fragment(text: str | None) -> str:
    """Rewrite a streamed piece of LLM output for NeuTTS.

    Pipecat sends the TTS service one sentence-sized piece at a time, so this keeps the piece's
    leading and trailing spaces and does not add punctuation. Joining the pieces still reads right.
    """
    if not text:
        return ""
    leading = " " if text[:1].isspace() else ""
    trailing = " " if text[-1:].isspace() else ""
    body = _rewrite(text).strip(" ,")
    return f"{leading}{body}{trailing}" if body else ""


def speakable_result(result: dict) -> dict:
    """Return a copy of a tool result with every text field made speakable."""
    cleaned = dict(result)
    for key in ("reply", "pending_confirmation"):
        if isinstance(cleaned.get(key), str):
            cleaned[key] = to_speech(cleaned[key])
    return cleaned
