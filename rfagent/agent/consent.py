"""Reads the user's own reply after a plan sheet: 'approve', 'reject' or 'other'.

Used by the tool layer, so an approval depends on what the USER typed, not on what the LLM claims the user meant.
Fail-safe by design: only a message made up entirely of approval words counts as an approval. Questions, edits
('yes, but at 2.6 GHz') and unrelated text are 'other', so nothing runs on them without a new sheet or stated values.
"""
from __future__ import annotations

import re

_SUFFIX = re.compile(r"\n\n\[Reply in (?:English|Korean)\..*?\]\s*$", re.S)  # language hint appended by Agent.ask

# a refusal anywhere in the message
_HARD_REJECT = re.compile(
    r"\b(?:do\s*n[o']?t|don.t|never)\s+(?:\w+\s+)?(?:run|proceed|start|measure|go|execute|do\s+(?:it|this|that))\b"
    r"|\bnot\s+(?:yet|now|ok|okay|approved|confirmed)\b"
    r"|(?:^|[.,!;]\s*)(?:please\s+)?(?:stop|abort|cancel|halt|wait|hold\s+on)\b"
    r"(?!\s*(?:at|=|:|is|to)?\s*[-+−]?\d)(?!\s*(?:freq|power|pin|value|point))"
    r"|중지|중단|취소|멈춰|멈추|그만|하지\s*마|하지\s*말|잠깐|잠시만|기다려|(?:실행|진행|측정)\s*안\s*(?:해|함|할)",
    re.I)
# a bare 'no'; with new values or a part number it is a new request instead
_SOFT_REJECT = re.compile(r"^\s*(?:(?:no|nope|nah)(?![a-z])|아니(?!면)|아뇨|노노|싫)", re.I)
_NEW_REQUEST = re.compile(r"\d|\b(?:PA|LNA|FLT|PS|SW|ATT|DIV)-[A-E]\b", re.I)

_EN_CORE = {"yes", "yep", "yeah", "y", "ok", "okay", "sure", "proceed", "go", "confirm", "confirmed", "approve", "approved", "run", "lgtm"}
_EN_FILL = {"i", "we", "please", "ahead", "for", "it", "with", "the", "this", "that", "these", "those", "plan", "sheet", "as", "is", "are",
            "shown", "proposed", "now", "do", "all", "values", "conditions", "limits", "looks", "look", "sounds", "good", "fine", "great",
            "right", "correct", "perfect", "and", "thanks", "thank", "you", "lets", "let", "us", "s"}
_EN_PHRASE = re.compile(r"^(?:do it|(?:that |it |this )?(?:looks|sounds) (?:good|fine|right|great))$")
_VERB_END = r"(?:해|해요|해줘|해줘요|해주세요|해 ?주세요|하자|합시다|하세요|하시죠|하시면 됩니다|시켜|시켜줘|바랍니다|부탁해|부탁해요|부탁합니다|부탁드립니다|할게|할게요)?"
_KO_CORE = re.compile(rf"^(?:네+|넵|넹|예|응+|ㅇㅇ|ㅇㅋ|그래|그래요|좋아|좋아요|좋습니다|오케이|오키|맞아|맞아요|맞습니다"
                      rf"|(?:진행|실행|시작|승인){_VERB_END}|확인|확인했어|확인했어요|확인했습니다|확인함|확인완료|승인함|승인합니다|진행합니다)$")
_KO_FILL = re.compile(r"^(?:그대로|이대로|바로|계획대로|제안대로|계속|측정|측정해|측정해줘|측정해주세요|해|해줘|해주세요|주세요|부탁해|부탁해요|부탁합니다|부탁드립니다|완료)$")


def reply_kind(text: str) -> str:
    """'approve' | 'reject' | 'other'"""
    t = _SUFFIX.sub("", text or "").replace("’", "'").strip()
    if not t:
        return "other"
    if _HARD_REJECT.search(t):
        return "reject"
    if _SOFT_REJECT.search(t) and not _NEW_REQUEST.search(t):
        return "reject"
    if "?" in t or "？" in t:
        return "other"
    low = re.sub(r"\bplan\s+p\d{3}\b", "plan", t.lower())  # 'run plan P003'
    if re.search(r"\d", low):
        return "other"
    words = re.sub(r"[^\w\s']", " ", low).replace("'", " ").split()
    if not words:
        return "other"
    if _EN_PHRASE.match(" ".join(words)):
        return "approve"
    core = [w in _EN_CORE or bool(_KO_CORE.match(w)) for w in words]
    known = [c or w in _EN_FILL or bool(_KO_FILL.match(w)) for c, w in zip(core, words)]
    return "approve" if any(core) and all(known) else "other"
