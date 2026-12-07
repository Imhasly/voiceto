"""Transcript post-processing (SPEC section 7). Pure logic, applied in a fixed order."""

from __future__ import annotations

import re

from .config import TextConfig

# Speech models' well-known outputs for silence / noise.  Compared after normalisation
# (lower-case, punctuation stripped, whitespace collapsed, consecutive repeats collapsed).
HALLUCINATIONS = frozenset(
    {
        "thank you",
        "thanks",
        "thank you very much",
        "thanks for watching",
        "thank you for watching",
        "thanks for listening",
        "thank you for listening",
        "you",
        "bye",
        "bye bye",
        "goodbye",
        "the end",
        "subtitles by the amara org community",
        "subscribe",
        "please subscribe",
        "see you next time",
        "see you in the next video",
        "i'm sorry",
        "so",
        "oh",
        "mm",
        "hmm",
        "um",
        "uh",
    }
)

# Spoken phrase -> punctuation mark.  The phrases honoured at the end of a line come from
# TextConfig.end_marks (default: "full stop", "question mark").  "period" and "comma" are
# common nouns, so unless listed they are only honoured when the engine put a comma or full
# stop in front of them (", period"), which is how a spoken pause plus command comes out.
END_MARKS = {
    "full stop": ".",
    "period": ".",
    "comma": ",",
    "question mark": "?",
    "exclamation mark": "!",
}
PUNCTUATED_MARKS = ("period", "comma")

_FILLER_RE = re.compile(r"(?<![\w'-])(?:u+m+|u+h+|er+m+|h+m+|m+hm+)(?![\w'-])\s*,?", re.IGNORECASE)
_NEWLINE_RE = re.compile(r"[ \t]*,?[ \t]*\bnew[ \t]+(line|paragraph)\b[.,;:!?]*[ \t]*", re.IGNORECASE)
_TAG_RE = re.compile(r"^\s*(?:\[[^\]]*\]|\([^)]*\))\s*[.!?]*\s*$")  # "[BLANK_AUDIO]", "(silence)"
_WORD_RE = re.compile(r"\w")


def process(text: str, cfg: TextConfig, *, near_silent: bool = False) -> str:
    """Apply every rule of SPEC section 7 in order and return the text to insert."""
    text = text.strip()
    if not text or is_noise(text):
        return ""
    if near_silent and (is_hallucination(text) or is_single_word(text)):
        return ""  # a lone word out of near-silence is noise (real replies are far louder)
    if cfg.remove_fillers:
        text = remove_fillers(text)
    if not _WORD_RE.search(text):
        return ""
    if cfg.voice_commands:
        text = apply_voice_commands(text, cfg.end_marks)
    text = apply_replacements(text, cfg.replacements)
    if cfg.voice_commands:  # after the replacements: a corrected name ends up inside the address
        text = apply_spoken_dots(text)
    text = text.lstrip().rstrip(" \t")  # keep a trailing newline from "new line"
    if not text:
        return ""
    if cfg.auto_capitalise:
        text = capitalise_first(text)
    if cfg.append_space and not text.endswith("\n"):
        text += " "
    return text


def normalise(text: str) -> str:
    text = re.sub(r"[^\w\s']+", " ", text.lower())
    return re.sub(r"\s+", " ", text).strip()


def collapse_repeats(text: str) -> str:
    """'you you you' -> 'you'; 'thank you thank you' -> 'thank you' (runs of 1-4 words)."""
    for n in (4, 3, 2, 1):
        pattern = rf"\b((?:\w+\s+){{{n - 1}}}\w+)(?:\s+\1\b)+"
        text = re.sub(pattern, r"\1", text)
    return text


def is_hallucination(text: str) -> bool:
    return collapse_repeats(normalise(text)) in HALLUCINATIONS


def is_single_word(text: str) -> bool:
    return len(normalise(text).split()) <= 1


def is_noise(text: str) -> bool:
    """A bracketed tag such as [BLANK_AUDIO] or (silence), or no word characters at all."""
    return bool(_TAG_RE.match(text)) or not _WORD_RE.search(text)


def remove_fillers(text: str) -> str:
    """Drop standalone um / uh / erm / hmm tokens, then tidy spaces and dangling commas."""
    cleaned, count = _FILLER_RE.subn("", text)
    if count == 0:
        return text
    return tidy(cleaned)


def tidy(text: str) -> str:
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"[ \t]+([,.!?;:])", r"\1", text)  # "it ." -> "it."
    text = re.sub(r",\s*(?=[,.!?;:])", "", text)  # ",." -> "."  ",," -> ","
    text = re.sub(r"^[\s,]+", "", text)
    text = re.sub(r"[\s,]+$", "", text)
    return text


def apply_voice_commands(text: str, end_marks: list[str] | None = None) -> str:
    """'new line' -> newline, 'new paragraph' -> blank line, trailing spoken end marks per line."""

    def _newline(match: re.Match[str]) -> str:
        return "\n" if match.group(1).lower() == "line" else "\n\n"

    text = _NEWLINE_RE.sub(_newline, text)
    marks = ["full stop", "question mark"] if end_marks is None else list(end_marks)
    return "\n".join(_apply_end_mark(line, marks) for line in text.split("\n"))


def _end_mark_patterns(end_marks: list[str]) -> list[re.Pattern[str]]:
    patterns = []
    always = [m for m in end_marks if m in END_MARKS]
    if always:
        alternatives = "|".join(re.escape(m) for m in always)
        patterns.append(re.compile(r"[ \t]*,?[ \t]*\b(" + alternatives + r")\b[ \t.,!?]*$", re.IGNORECASE))
    punctuated = [m for m in PUNCTUATED_MARKS if m not in always]
    if punctuated:
        alternatives = "|".join(re.escape(m) for m in punctuated)
        patterns.append(re.compile(r"[ \t]*[,.;:][ \t]*\b(" + alternatives + r")\b[ \t.,!?]*$", re.IGNORECASE))
    return patterns


def _apply_end_mark(line: str, end_marks: list[str]) -> str:
    for pattern in _end_mark_patterns(end_marks):
        match = pattern.search(line)
        if not match:
            continue
        mark = END_MARKS[match.group(1).lower()]
        base = line[: match.start()].rstrip()
        if base and not base.endswith(mark):
            base = base.rstrip(".,!?") + mark
        return base
    return line


# Spoken dots (SPEC section 7, step 4).  Parakeet already writes "gmail.com", "2.5" and
# "192.168.1.1" when the context is clear; these rules catch what it leaves as words.
DOMAIN_ENDINGS = frozenset({
    "com", "co", "uk", "org", "net", "io", "ai", "app", "dev", "gov", "edu", "ac", "info", "biz",
    "eu", "de", "fr", "es", "nl", "ie", "ch", "si", "au", "nz", "ca", "tv", "xyz", "ly", "gg",
})
FILE_EXTENSIONS = frozenset({
    "pdf", "doc", "docx", "xls", "xlsx", "csv", "ppt", "pptx", "txt", "md", "json", "toml", "yaml", "yml",
    "py", "js", "ts", "html", "css", "xml", "png", "jpg", "jpeg", "gif", "svg", "webp", "heic", "mp3", "mp4",
    "mov", "wav", "zip", "exe", "msi", "step", "stp", "stl", "dwg", "dxf", "iges", "igs", "sldprt", "sldasm",
    "f3d", "3mf", "psd",
})
# Words that come before "dot com" or "at example.com" without being part of the address.
NOT_ADDRESS_WORDS = frozenset({
    "a", "an", "the", "to", "at", "of", "in", "on", "for", "and", "or", "is", "was", "are", "be", "my", "your",
    "our", "their", "his", "her", "its", "this", "that", "via", "from", "with", "by", "go", "visit", "like", "as",
    "it", "me", "you", "him", "us", "them", "up", "out", "online", "here", "there", "look", "see", "check",
})
_LABEL = r"[A-Za-z0-9](?:[\w-]*[A-Za-z0-9])?"
_DIGIT_DOT_RE = re.compile(r"(\d)[ \t]+dot[ \t]+(?=\d)", re.IGNORECASE)
_ELLIPSIS_RE = re.compile(r"[ \t]*\bdot[ \t]+dot[ \t]+dot\b[.,]?", re.IGNORECASE)
_DOT_CHAIN_RE = re.compile(rf"(?<![\w.@])(?:{_LABEL}[ \t]+)?dot[ \t]+{_LABEL}(?:[ \t]+dot[ \t]+{_LABEL})*(?![\w])",
                           re.IGNORECASE)
_EMAIL_RE = re.compile(
    rf"(?<![\w.@])([A-Za-z0-9][\w.+-]*(?:[ \t]+dot[ \t]+[A-Za-z0-9][\w.+-]*)*)[ \t]+at[ \t]+"
    rf"((?:{_LABEL}\.)+(?:{'|'.join(sorted(DOMAIN_ENDINGS))}))"
    r"(?!\w|\.\w)",  # a sentence's full stop may follow; another label may not
    re.IGNORECASE,
)
_EMAIL_CUE_RE = re.compile(r"\b(e-?mail|mail|address|contact|send|write|reach)\w*", re.IGNORECASE)


def apply_spoken_dots(text: str) -> str:
    """'example dot com' -> 'example.com', 'dot co dot uk' -> '.co.uk', 'report dot pdf' ->
    'report.pdf', '2 dot 5' -> '2.5', 'alex.hartwell at example.com' -> 'alex.hartwell@example.com',
    'dot dot dot' -> '...'.  A 'dot' followed by an ordinary word ('polka dot dress') is kept."""
    text = _DIGIT_DOT_RE.sub(r"\1.", text)
    text = _ELLIPSIS_RE.sub("...", text)
    text = _DOT_CHAIN_RE.sub(_join_dots, text)
    has_cue = bool(_EMAIL_CUE_RE.search(text))

    def _email(match: re.Match[str]) -> str:
        local = re.sub(r"[ \t]+dot[ \t]+", ".", match.group(1), flags=re.IGNORECASE)  # "alex dot hartwell"
        domain = match.group(2)
        if local.lower() in NOT_ADDRESS_WORDS or not ("." in local or has_cue):
            return match.group(0)  # "sign up at acme.co.uk", "more details at example.com"
        return f"{local}@{domain}".lower()

    return _EMAIL_RE.sub(_email, text)


def _join_dots(match: re.Match[str]) -> str:
    words = re.split(r"[ \t]+", match.group(0))
    first = None if words[0].lower() == "dot" else words[0]
    labels = [w for w in (words[1:] if first is not None else words) if w.lower() != "dot"]
    ending = labels[-1].lower()
    if ending not in DOMAIN_ENDINGS and ending not in FILE_EXTENSIONS:
        return match.group(0)
    if first is not None and first.lower() in NOT_ADDRESS_WORDS:
        return f"{first} ." + ".".join(labels).lower()  # "like a dot com" -> "like a .com"
    if first is None:
        return "." + ".".join(labels).lower()
    if ending in DOMAIN_ENDINGS:
        return ".".join([first, *labels]).lower()  # web addresses are written in lower case
    return ".".join([first, *labels[:-1]]) + "." + ending  # file name: keep the name, lower-case extension


def apply_replacements(text: str, table: dict[str, str]) -> str:
    """Case-insensitive whole-word replacements, in table order.  An all-lowercase target keeps
    the capital of a capitalised match ("Gonna" at a sentence start -> "Going to"); a target
    with capitals is written as given ("XAI" -> "xAI")."""
    for source, target in table.items():
        source = source.strip()
        if not source:
            continue
        pattern = r"(?<!\w)" + re.escape(source) + r"(?!\w)"

        def swap(match: re.Match[str], target: str = target) -> str:
            if target.islower() and match.group(0)[:1].isupper():
                return target[0].upper() + target[1:]
            return target

        text = re.sub(pattern, swap, text, flags=re.IGNORECASE)
    return text


def capitalise_first(text: str) -> str:
    if text and text[0].isalpha():
        return text[0].upper() + text[1:]
    return text

