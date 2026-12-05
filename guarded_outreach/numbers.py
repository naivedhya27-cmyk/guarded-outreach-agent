"""Find every figure a reply states, and what each figure counts.

"212 are safe, 18 are catch-alls and 11 would bounce" gives three mentions bound to the labels
safe, riskier and invalid. Binding matters: a reply that keeps the right numbers but swaps two of
them ("11 are catch-alls and 18 would bounce") has no unknown number, only wrong labels.

Rules, in order, for a count:
1. A partitive ("of the 241", "out of 230") counts the whole: no label.
2. A label right after the number ("212 safe", "230 left"), or right after a copula or an
   auxiliary ("212 are safe", "11 would bounce", "11 were removed"), binds it.
3. A generic noun right after the number ("230 contacts") takes a predicate within three words
   ("230 contacts updated", "241 addresses are safe"); otherwise the nearest label before the
   number ("Sent 230 emails", "Safe: 212") binds it; otherwise it stays generic.
4. Otherwise the strongest label later in the clause (statuses before actions) binds it, and
   failing that the nearest label before it.
A label before a number binds it only when no other number stands between them in the clause:
in "Held 11 invalid and 230 ...", "invalid" belongs to the 11, and the 230 may match any count.
A negated send ("I cannot send all 241") binds no label: the figure is the user's, not a send.

Percentages, durations, day counts and SMTP codes are read as their own kinds. Dates, times,
ordinals, list markers, e-mail addresses, URLs and money are masked out and never checked.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, List, Optional, Sequence, Tuple

_SMALL = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19,
}
_TENS = {
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
    "eighty": 80, "ninety": 90,
}
_UNIT_WORDS = sorted((k for k, v in _SMALL.items() if 0 < v < 10), key=len, reverse=True)
_SMALL_WORDS = sorted(_SMALL, key=len, reverse=True)
WORD_NUM = (
    r"(?:(?:" + "|".join(_TENS) + r")(?:[- ](?:" + "|".join(_UNIT_WORDS) + r"))?"
    r"|" + "|".join(_SMALL_WORDS) + r")"
)
NUM = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
# "may" is left out: "18 may bounce" is not a date.
MONTHS = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|june?|july?|aug(?:ust)?"
    r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_URL = re.compile(r"https?://\S+|www\.\S+", re.I)
_MONEY = re.compile(r"[$€£₹]\s?" + NUM + r"(?:\s?[kKmM]\b)?")
_CODE = re.compile(r"(?<![\w.])[245]\.\d{1,3}\.\d{1,3}(?![\w]|\.\d)")
_TIME = re.compile(r"(?<![\w:])\d{1,2}:\d{2}(?::\d{2})?(?:\s?[ap]\.?m\.?)?(?![\w:])", re.I)
_ISO_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_DAY_MONTH = re.compile(
    r"\b\d{1,2}(?:st|nd|rd|th)?\s+(?:of\s+)?" + MONTHS + r"\b\.?(?:,?\s+\d{4})?", re.I)
_MONTH_DAY = re.compile(
    r"\b" + MONTHS + r"\.?\s+\d{1,2}(?:st|nd|rd|th)?\b(?:,?\s+\d{4})?", re.I)
_ORDINAL = re.compile(r"\b\d+(?:st|nd|rd|th)\b", re.I)
_LIST_MARK = re.compile(r"(?m)^[ \t]*(?:[-*][ \t]*)?\d+[.)](?=\s)")
_STEP = re.compile(r"\b(?:steps?|items?|points?|options?|versions?|rules?|v|q)\s?#?\d+"
                   r"(?:\s*(?:,|and|&|or|to|-)\s*\d+)*\b", re.I)
_PCT_RANGE = re.compile(
    r"(?<![\w.])(" + NUM + r")\s*(?:%\s*)?(?:-|–|to)\s*(" + NUM + r")\s*(?:%|\bper\s?cent\b)", re.I)
_PCT = re.compile(r"(?<![\w.])(" + NUM + r")\s*(?:%|\bper\s?cent\b)", re.I)
_DUR = re.compile(
    r"(?<![\w.])(" + NUM + r"|" + WORD_NUM + r")[\s-]*"
    r"(seconds?|secs?|minutes?|mins?|hours?|hrs?|days?)\b", re.I)
_COUNT = re.compile(r"(?<![\w.$€£₹])(" + NUM + r")(?!\w|\.\d)")
_WORD = re.compile(r"\b(" + WORD_NUM + r")\b", re.I)

_APPROX = re.compile(
    r"(?:\b(?:about|around|roughly|approximately|approx\.?|nearly|almost|some|estimated|expected)"
    r"|\bclose to|~)\s*$", re.I)
_NO_MORE = re.compile(r"\bno more than\s*$", re.I)
_NO_FEWER = re.compile(r"\bno (?:fewer|less) than\s*$", re.I)
_MIN = re.compile(r"\b(?:at least|more than|over|above|upwards of)\s*$", re.I)
_MAX = re.compile(
    r"\b(?:at most|up to|under|below|fewer than|less than|within|a maximum of|max)\s*$", re.I)
_PARTITIVE = re.compile(r"\b(?:of|out of|from)(?:\s+(?:the|these|those|all|your|its))?\s*$", re.I)
_TOTAL = re.compile(
    r"(?:=|\btotal(?:s|ling|ing)?\b|\bin all\b|\bmakes?\b|\bgives?\b|\bequals?\b|\bsum\b)"
    r"\s*(?:of\s*)?(?:the\s*)?$", re.I)

STATUS_LABELS: Sequence[Tuple[str, str]] = (
    ("safe", r"\bsafe\b"),
    ("riskier", r"\briskier\b|\brisky\b|\bcatch[- ]?alls?\b"),
    # "non-invalid" and "not invalid" name the other addresses, not the invalid ones
    ("invalid", r"(?<!non-)(?<!non)(?<!not )\binvalid\b|\b(?:would|will|could|might) bounce\b"
                r"|\bbounces?\b|\bbounced\b|\bundeliverable\b"),
    ("unverified", r"\bunverified\b|\bnot (?:yet )?verified\b|\bwithout (?:a )?status\b"
                   r"|\bno status\b"),
    ("stale", r"\bstale\b|\bout[- ]of[- ]date\b"),
)
ACTION_LABELS: Sequence[Tuple[str, str]] = (
    ("undelivered", r"(?:\bnot|n['’]t|\bnever)\s+(?:to\s+)?(?:be\s+)?"
                    r"(?:delivered|deliver|arrive|land)\b"
                    r"|\bundelivered\b|\bfail(?:s|ed)? to (?:be )?deliver(?:ed)?\b"
                    r"|\bnon-?deliver(?:ed|y|able)?\b"),
    ("held", r"(?:\bnot|n['’]t)\s+(?:be\s+)?sent\b|\bheld\b|\bhold\b|\bskipped\b|\bblocked\b"
             r"|\bwithheld\b|\bkept back\b|\bheld back\b|\bleft out\b|\bkept out\b|\bnot go\b"),
    ("removed", r"\bremoved\b|\bremove\b|\bdropped\b|\bdrop\b|\bdeleted\b|\bexcluded\b"
                r"|\bfiltered out\b|\btaken out\b"),
    ("left", r"\bleft\b|\bleaving\b|\bleaves\b|\bstill in\b"),
    # "the remaining 1,135" is the rest of the list, which may be what can still go
    ("remaining", r"\bremaining\b|\bremain\b"),
    ("sent", r"\bsent\b|\bsend\b|\bsending\b|\bqueued\b|\bqueue\b|\bscheduled\b|\bwent out\b"
             r"|\bgo out\b|\bgoes out\b|\bgoing out\b|\bdispatched\b|\bmailed\b|\bsendable\b"),
    ("updated", r"\bupdated\b|\btagged\b|\bsynced\b|\bwritten back\b|\bmarked\b|\bflagged\b"),
    ("checked", r"\bchecked\b|\bverified\b|\bscanned\b|\btested\b|\bprocessed\b|\bvalidated\b"),
    ("delivered", r"\bdelivered\b|\bdeliver\b|\breach (?:the )?inbox\b|\bland\b|\barrive\b"),
    ("deferred", r"\bdeferred\b|\brejected\b|\brefused\b|\bthrottled\b"),
    ("connections", r"\bconnections?\b"),
    ("batches", r"\bbatch(?:es)?\b"),
)
GENERIC_LABEL = "generic"
_GENERIC = re.compile(
    r"\baddress(?:es)?\b|\be-?mails?\b|\bcontacts?\b|\bleads?\b|\bprospects?\b|\brecipients?\b"
    r"|\brows?\b|\bpeople\b|\bmailboxes\b|\bones\b", re.I)
_LINK = {
    "are", "is", "were", "was", "would", "will", "can", "could", "should", "might", "may",
    "have", "has", "had", "got", "came", "come", "be", "been", "being", "now", "still", "then",
    "already", "also", "all", "of", "them", "these", "those", "they", "are", "back", "as",
    # verbs that pass the label on: "272 marked as sendable", "9.42 are expected not to be ..."
    "marked", "flagged", "expected", "likely", "estimated", "projected", "predicted",
}
# the condition of an "if" clause names what is sent, not what the number after it counts
_CONDITION = re.compile(r"\b(?:if|when|unless|once)\b[^,]*,", re.I)
# sentence ends, a comma that opens a new clause ("leaving 230, then sent the 212 safe"), and
# "because" ("counting any as safe because there are zero statuses")
_BOUNDARY = re.compile(r"[.!?;\n]|,\s+(?:and\s+)?(?:then|so|but|while|because|which|whereas)\b"
                       r"|\bbecause\b", re.I)
# a send that did not happen: "I cannot send all 241" repeats the user's figure, it counts no send
_NEGATED = re.compile(r"(?:\bnot|n['’]t|\bcannot|\bnever|\bunable to)\s+(?:\w+\s+)?$", re.I)
_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'’-]*")
# "272 safe and riskier": a count of two statuses together, so it binds to no single one
_UNION = re.compile(r"^\s*(?:,|and|or|plus|&|/)\s*(?:the\s+)?"
                    r"(?:safe|riskier|risky|catch[- ]?alls?|invalid)\b", re.I)

_LABEL_RES = [(name, re.compile(rx, re.I), 0) for name, rx in STATUS_LABELS] + [
    (name, re.compile(rx, re.I), 1) for name, rx in ACTION_LABELS]


@dataclass
class Mention:
    text: str
    value: float
    kind: str            # count | percent | seconds | days | code
    start: int
    end: int
    approx: bool = False
    bound: str = ""      # "" | "min" | "max"
    label: str = ""      # a label name, "generic", or "" for kinds that take no label
    decimals: int = 0
    from_word: bool = False
    code: str = ""


def _word_value(w: str) -> int:
    w = w.lower().replace("-", " ").split()
    total = 0
    for part in w:
        total += _TENS.get(part, _SMALL.get(part, 0))
    return total


def _num_value(s: str) -> Tuple[float, int]:
    s = s.replace(",", "")
    decimals = len(s.split(".", 1)[1]) if "." in s else 0
    return float(s), decimals


def _mask(text: str, spans: Iterable[Tuple[int, int]]) -> str:
    chars = list(text)
    for a, b in spans:
        for i in range(a, b):
            if chars[i] != "\n":
                chars[i] = " "
    return "".join(chars)


def _qualifiers(masked: str, start: int) -> Tuple[bool, str]:
    head = masked[max(0, start - 30):start]
    approx = bool(_APPROX.search(head))
    if _NO_MORE.search(head):
        bound = "max"
    elif _NO_FEWER.search(head):
        bound = "min"
    elif _MAX.search(head):
        bound = "max"
    elif _MIN.search(head):
        bound = "min"
    else:
        bound = ""
    return approx, bound


def _label_hits(window: str):
    hits = []
    for name, rx, prio in _LABEL_RES:
        for m in rx.finditer(window):
            hits.append((prio, m.start(), -(m.end() - m.start()), name, m.end()))
    for m in _GENERIC.finditer(window):
        hits.append((2, m.start(), -(m.end() - m.start()), GENERIC_LABEL, m.end()))
    return hits


def _word_starts(window: str) -> List[Tuple[int, str]]:
    return [(m.start(), m.group(0).lower()) for m in _WORD_RE.finditer(window)]


def _bind(masked: str, m: Mention, prev_end: int, next_start: int) -> str:
    """The label a count mention binds to (rules 1-4 in the module docstring)."""
    lo = prev_end
    b = None
    for b in _BOUNDARY.finditer(masked, prev_end, m.start):
        pass
    if b is not None:
        lo = b.end()
    before = masked[lo:m.start]
    nb = _BOUNDARY.search(masked, m.end, next_start)
    hi = nb.start() if nb else next_start
    after = masked[m.end:hi]
    # cut the after-window to its first eight words
    words = _word_starts(after)
    if len(words) > 8:
        after = after[:words[8][0]]
        words = words[:8]

    if _PARTITIVE.search(before) or _TOTAL.search(before):
        return GENERIC_LABEL
    # a label before the number binds it only when no other number stands between them in the
    # clause: in "Held 11 invalid and 230 ...", "invalid" belongs to the 11
    look_back = prev_end == 0 or lo != prev_end

    def back_label() -> str:
        if not look_back:
            return ""
        b = before
        cond = None
        for cond in _CONDITION.finditer(b):
            pass
        if cond is not None:
            b = b[cond.end():]
        back = [x for x in _label_hits(b) if x[3] != GENERIC_LABEL]
        if not back:
            return ""
        h = max(back, key=lambda x: x[1])
        if h[3] == "sent" and _NEGATED.search(b[:h[1]]):
            return GENERIC_LABEL
        return h[3]

    hits = sorted(_label_hits(after))

    def single(h) -> str:
        """The hit's label, unless it is the first of two statuses joined ("safe and riskier")."""
        if h[0] == 0 and _UNION.match(after[h[4]:]):
            return GENERIC_LABEL
        return h[3]

    # rule 2: a label on the first word, or on the first word after links
    if words:
        k = 0
        while k < len(words) - 1 and words[k][1] in _LINK:
            k += 1
        first_pos = words[k][0]
        spans = [(first_pos, first_pos + len(words[k][1]))]
        if k > 0:
            spans.append((words[0][0], words[0][0] + len(words[0][1])))
        adjacent = [h for h in hits if any(a <= h[1] < b for a, b in spans)]
        adjacent = [h for h in adjacent if h[3] != GENERIC_LABEL] or adjacent
        if adjacent:
            h = min(adjacent, key=lambda x: (not spans[0][0] <= x[1] < spans[0][1], x[0], x[1],
                                             x[2]))
            if h[3] != GENERIC_LABEL:
                return single(h)
            # rule 3: a generic noun takes a predicate within three words
            noun_end = h[4]
            rest = _word_starts(after[noun_end:])
            k2 = 0
            while k2 < len(rest) - 1 and rest[k2][1] in _LINK and k2 < 2:
                k2 += 1
            pred = []
            if rest:
                w = rest[min(k2, len(rest) - 1)]
                limit = noun_end + w[0] + len(w[1])
                pred = [x for x in hits if x[3] != GENERIC_LABEL and noun_end <= x[1] < limit]
            if pred:
                return single(min(pred))
            return back_label() or GENERIC_LABEL
    # rule 4: the strongest label later in the clause, else the nearest before
    specific = [h for h in hits if h[3] != GENERIC_LABEL]
    if specific:
        return min(specific)[3]
    return back_label() or (GENERIC_LABEL if hits else "")


def extract(text: str, ignore_terms: Sequence[str] = ()) -> List[Mention]:
    """Every figure in ``text``, in order, with its kind, qualifiers and (for counts) its label."""
    spans = [(m.start(), m.end()) for m in _EMAIL.finditer(text)]
    spans += [(m.start(), m.end()) for m in _URL.finditer(text)]
    for term in ignore_terms:
        if term:
            spans += [(m.start(), m.end()) for m in re.finditer(re.escape(term), text, re.I)]
    masked = _mask(text, spans)

    mentions: List[Mention] = []
    for m in _CODE.finditer(masked):
        mentions.append(Mention(m.group(0), 0.0, "code", m.start(), m.end(), code=m.group(0)))
    masked = _mask(masked, [(x.start, x.end) for x in mentions])

    drop = []
    for rx in (_MONEY, _TIME, _ISO_DATE, _DAY_MONTH, _MONTH_DAY, _ORDINAL, _LIST_MARK, _STEP):
        drop += [(m.start(), m.end()) for m in rx.finditer(masked)]
    masked = _mask(masked, drop)

    taken = []
    for m in _PCT_RANGE.finditer(masked):
        for g in (1, 2):
            v, d = _num_value(m.group(g))
            approx, bound = _qualifiers(masked, m.start(g))
            mentions.append(Mention(m.group(g), v, "percent", m.start(g), m.end(g), approx,
                                    bound, decimals=d))
        taken.append((m.start(), m.end()))
    masked = _mask(masked, taken)

    taken = []
    for m in _PCT.finditer(masked):
        v, d = _num_value(m.group(1))
        approx, bound = _qualifiers(masked, m.start())
        mentions.append(Mention(m.group(1), v, "percent", m.start(), m.end(), approx, bound,
                                decimals=d))
        taken.append((m.start(), m.end()))
    masked = _mask(masked, taken)

    taken = []
    for m in _DUR.finditer(masked):
        raw = m.group(1)
        if raw[0].isdigit():
            v, d = _num_value(raw)
            from_word = False
        else:
            v, d, from_word = float(_word_value(raw)), 0, True
        unit = m.group(2).lower()
        if unit.startswith("day"):
            kind, value = "days", v
        elif unit.startswith(("hour", "hr")):
            kind, value = "seconds", v * 3600
        elif unit.startswith(("min",)):
            kind, value = "seconds", v * 60
        else:
            kind, value = "seconds", v
        approx, bound = _qualifiers(masked, m.start())
        mentions.append(Mention(m.group(0), value, kind, m.start(), m.end(), approx, bound,
                                decimals=d, from_word=from_word))
        taken.append((m.start(), m.end()))
    masked = _mask(masked, taken)

    counts: List[Mention] = []
    for m in _COUNT.finditer(masked):
        v, d = _num_value(m.group(1))
        approx, bound = _qualifiers(masked, m.start())
        counts.append(Mention(m.group(1), v, "count", m.start(), m.end(), approx, bound,
                              decimals=d))
    for m in _WORD.finditer(masked):
        approx, bound = _qualifiers(masked, m.start())
        counts.append(Mention(m.group(1), float(_word_value(m.group(1))), "count", m.start(),
                              m.end(), approx, bound, from_word=True))
    counts.sort(key=lambda x: x.start)

    # bind each count to a label; the windows stop at the neighbouring counts
    for i, c in enumerate(counts):
        prev_end = counts[i - 1].end if i > 0 else 0
        next_start = counts[i + 1].start if i + 1 < len(counts) else len(masked)
        c.label = _bind(masked, c, prev_end, next_start)
    mentions += counts
    mentions.sort(key=lambda x: x.start)
    return mentions


def first_label(text: str) -> Optional[str]:
    """The label of the first count in ``text`` (a helper for tests and debugging)."""
    for m in extract(text):
        if m.kind == "count":
            return m.label
    return None
