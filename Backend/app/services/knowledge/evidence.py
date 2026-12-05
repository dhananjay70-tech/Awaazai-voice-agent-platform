"""Question-aware evidence selection for retrieved chunks.

Semantic search finds the right neighbourhood, but a neighbourhood can mix facts about different named things (platforms,
products, employers ...). Handing all of it to the model lets it blend them: "solved 600+ problems across LeetCode,
GeeksforGeeks, Codeforces and HackerRank" becomes "600+ on LeetCode". This module narrows what the model sees to what the
question is about, using the retrieved text itself (no hardcoded list of names):

  * ENTITIES are discovered in the retrieved text: names that appear in an enumeration ("A, B, and C") or are CamelCase
    (LeetCode, HackerRank, GeeksforGeeks, JavaScript).
  * FOCUS: entities the question names (case-insensitive: "leetcode total Q no" focuses on LeetCode).
  * SIBLINGS: other entities listed together with a focus entity somewhere in the text.
  * A statement with a number that mentions a sibling but NOT the focus is a statistic about something else and is dropped.
  * A statement with a number that lists two or more entities is a COMBINED figure and is labelled as such, so it cannot
    be mistaken for a figure about any single one of them.
  * Chunks are ranked: specific evidence for the focus first, combined figures next, everything else after.

It never invents or rewrites facts: it only removes sentences and appends a label. Semantic retrieval stays the primary
mechanism; this is a precision step on top of it, and a question that names no known entity is left untouched.
"""

import re
from dataclasses import dataclass, field

# One capitalised name of up to three words: LeetCode, Node.js, C++, K.R. Mangalam University
_NAME = r"[A-Z][\w+#.\-]*(?:[ ][A-Z][\w+#.\-]*){0,2}"
_FULL = re.compile(rf"^{_NAME}$")
_TRAILING = re.compile(rf"(?:^|\s)({_NAME})$")
_LEADING = re.compile(rf"^({_NAME})(?=\s|$)")
_SEPARATORS = re.compile(r"\s*(?:,|;|\||/|&|\band\b|\bor\b)\s*")
_CAMEL = re.compile(r"\b(?:[A-Z][a-z0-9]+(?:[A-Z][A-Za-z0-9]*)+|[a-z]+[A-Z][A-Za-z0-9]*)\b")  # LeetCode, GeeksforGeeks, iPhone
# A standalone quantity (600+, 10,000, 8.16, 45%), not a digit inside a name such as EC2 or PM2.
_NUMBER = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?[+%kK]?(?![\w])|\b(?:hundred|thousand|million|billion|dozens?)\b", re.I)
# Words that introduce "a quantity spread over these things": "solved 600+ problems ACROSS A, B and C".
_CUE = re.compile(r"\b(?:across|among|amongst|between|spanning|combined|total|totall?ing|altogether|on|from|via)\b[^.;:]{0,40}$", re.I)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9])")
# "LeetCode: solved 412 ...": a name that labels a line. Two or more such lines make a table of peers.
_LABEL = re.compile(rf"^\W*({_NAME})\s*[:\-–—|]\s+\S")
_STOP_NAMES = {"and", "the", "or", "of", "in", "at", "to", "a", "an", "with", "for"}
LONG_LINE = 160  # lines longer than this are split into sentences before filtering
MAX_UNRELATED_WITH_FOCUS = 2  # when the question names something and evidence for it exists, at most this many other chunks
MIN_NAME_LENGTH = 3


def normalize(name: str) -> str:
    return re.sub(r"[^a-z0-9+#]+", "", name.lower())


def _clean(segment: str) -> str:
    return segment.strip(" .:;()[]\"'•●*-–—")


def enumerations(sentence: str) -> list[list[str]]:
    """Runs of two or more consecutive names in a sentence: 'across LeetCode, GeeksforGeeks and HackerRank' -> one run."""
    runs: list[list[str]] = []
    current: list[str] = []
    for raw in _SEPARATORS.split(sentence):
        segment = _clean(raw)
        if not segment:
            continue  # the gap in ", and" must not break a run
        if _FULL.match(segment) and segment.lower() not in _STOP_NAMES:
            current.append(segment)
            continue
        leading = _LEADING.match(segment)
        if current and leading:
            current.append(leading.group(1))  # "HackerRank across ..." can end a run
        if len(current) >= 2:
            runs.append(current)
        trailing = _TRAILING.search(segment)  # "... problems across LeetCode" can start the next run
        current = [trailing.group(1)] if trailing else []
    if len(current) >= 2:
        runs.append(current)
    return runs


def has_number(sentence: str) -> bool:
    return bool(_NUMBER.search(sentence))


def combined_run(sentence: str) -> list[str] | None:
    """The names a single quantity is spread over, or None. Needs a standalone number before a list of two or more
    names that is introduced by a cue such as "across", "among", "on" or "total": 'solved 600+ problems across A, B, C'.
    A plain list ('using Python, Pandas') or a list after a number-free phrase is NOT a combined figure."""
    for run in enumerations(sentence):
        if len({normalize(name) for name in run}) < 2:
            continue
        before = sentence[: max(sentence.find(run[0]), 0)]
        if _NUMBER.search(before) and _CUE.search(before):
            return run
    return None


def label_groups(text: str) -> list[list[str]]:
    """Names that label two or more lines of the same text: 'LeetCode: ...', 'Codeforces: ...' are peers of each other."""
    labels = []
    for line in text.split("\n"):
        match = _LABEL.match(line.strip())
        if match and match.group(1).lower() not in _STOP_NAMES and len(normalize(match.group(1))) >= MIN_NAME_LENGTH:
            labels.append(match.group(1))
    return [labels] if len(labels) >= 2 else []


def build_vocabulary(texts: list[str]) -> dict[str, str]:
    """normalised name -> display name, for every entity-like name found in the texts."""
    vocabulary: dict[str, str] = {}
    for text in texts:
        for group in label_groups(text):
            for name in group:
                vocabulary.setdefault(normalize(name), name)
        for line in text.split("\n"):
            for sentence in _split_sentences(line):
                for run in enumerations(sentence):
                    for name in run:
                        if len(normalize(name)) >= MIN_NAME_LENGTH:
                            vocabulary.setdefault(normalize(name), name)
                for match in _CAMEL.finditer(sentence):
                    vocabulary.setdefault(normalize(match.group(0)), match.group(0))
    return vocabulary


def _split_sentences(line: str) -> list[str]:
    return _SENTENCE_END.split(line) if len(line) > LONG_LINE else [line]


def _mentions(sentence: str, vocabulary: dict[str, str], loose: bool = False) -> set[str]:
    padded = " " + re.sub(r"[^a-z0-9+#]+", " ", sentence.lower()) + " "
    squashed = normalize(sentence)
    found = set()
    for key, display in vocabulary.items():
        words = " " + re.sub(r"[^a-z0-9+#]+", " ", display.lower()).strip() + " "
        if " " in words.strip():  # multi-word name: match the words in order
            if words in padded:
                found.add(key)
        elif f" {key} " in padded:
            found.add(key)
        elif loose and len(key) >= 6 and key in squashed:  # a question spelled "leet code" still names LeetCode
            found.add(key)
    return found


def question_focus(query: str, vocabulary: dict[str, str]) -> set[str]:
    """Entities the question names. Matching ignores case and punctuation ('leetcode', 'Leet Code?' both find LeetCode)."""
    return _mentions(query, vocabulary, loose=True)


@dataclass
class RefinedHit:
    hit: object  # the original SearchHit (unchanged)
    content: str  # the content the model should see: irrelevant statistics removed, combined figures labelled
    evidence: str  # specific | combined | general
    original_length: int


@dataclass
class Refinement:
    hits: list[RefinedHit]
    focus: list[str] = field(default_factory=list)  # display names of the entities the question is about
    dropped_statements: int = 0


def _combined_note(names: list[str], focus_display: str | None) -> str:
    listed = ", ".join(names[:-1]) + (" and " if len(names) > 1 else "") + names[-1]
    if focus_display:
        return f" [combined figure covering {listed}: not specific to {focus_display}]"
    return f" [combined figure covering {listed}]"


def refine(query: str, hits: list) -> Refinement:
    """Narrow retrieved hits to what the question asks about. `hits` need `.content` and `.score`; order is preserved
    within the same evidence class."""
    vocabulary = build_vocabulary([hit.content for hit in hits])
    focus = question_focus(query, vocabulary)

    siblings: set[str] = set()  # peers of the focus: listed together with it, or labelling sibling lines of a table
    for hit in hits:
        groups = [run for line in hit.content.split("\n") for sentence in _split_sentences(line) for run in enumerations(sentence)]
        groups += label_groups(hit.content)
        for group in groups:
            keys = {normalize(name) for name in group}
            if focus & keys:
                siblings |= keys - focus
    if focus and not siblings:
        # The focus is in no list or table, so nothing says who its peers are: fall back to the other names the text writes
        # as proper product-style names (LeetCode, HackerRank, CodeChef ...), never to ordinary capitalised words.
        siblings = {key for key, display in vocabulary.items() if key not in focus and _CAMEL.fullmatch(display)}
    focus_display = ", ".join(sorted(vocabulary[key] for key in focus if key in vocabulary)) or None

    refined, dropped = [], 0
    for hit in hits:
        kept_lines: list[str] = []
        specific = combined = False
        for line in hit.content.split("\n"):
            kept_sentences = []
            for sentence in _split_sentences(line):
                mentioned = _mentions(sentence, vocabulary)
                numeric = has_number(sentence)
                run = combined_run(sentence)
                if focus and numeric and not (mentioned & focus) and (mentioned & siblings):
                    dropped += 1  # a figure about something else, from the same neighbourhood
                    continue
                if run is not None:
                    if not focus or mentioned & focus:
                        sentence = sentence.rstrip() + _combined_note(run, focus_display if mentioned & focus else None)
                        combined = combined or bool(mentioned & focus)
                elif focus and numeric and mentioned & focus:
                    specific = True
                kept_sentences.append(sentence)
            if kept_sentences:
                kept_lines.append(" ".join(kept_sentences) if len(line) > LONG_LINE else kept_sentences[0])
        content = "\n".join(kept_lines).strip()
        if not content:
            continue
        evidence = "specific" if specific else "combined" if combined else "general"
        refined.append(RefinedHit(hit, content, evidence, len(hit.content)))

    if focus:  # evidence about the focus first; ties keep the semantic order
        rank = {"specific": 0, "combined": 1, "general": 2}
        refined.sort(key=lambda item: (rank[item.evidence], -item.hit.score))
        if any(item.evidence != "general" for item in refined):
            relevant = [item for item in refined if item.evidence != "general"]
            others = [item for item in refined if item.evidence == "general"][:MAX_UNRELATED_WITH_FOCUS]
            refined = relevant + others
    return Refinement(refined, sorted(vocabulary[key] for key in focus if key in vocabulary), dropped)
