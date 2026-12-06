"""Identify who is speaking in a saved message before replaying a personal pledge."""

import re
from typing import NamedTuple

from markdown_it import MarkdownIt


class Voice(NamedTuple):
    kind: str
    start: int  # Python character offsets into the immutable Original
    end: int
    mixed: bool = False


MARKDOWN = MarkdownIt("commonmark")
PLEDGE = re.compile(
    r"(?<![^\W_])I(?:[’']ll| will|(?:[’']m| am) going to| (?:promise|commit|plan) to)\s+"
    r"(?!not\b|never\b)(?=\w)", re.I,
)
REPORT = re.compile(
    r"\b(?:said|says|wrote|writes|replied|told me|reads?|stated|quoted|sent|texted|emailed|reported|"
    r"forwarded|message|note|email|letter|reply|quote|words|example|sample|draft|transcript|dialogue|vow|pledge|promise|statement)\b",
    re.I,
)
RETURN = re.compile(
    r"^(?:as for me|speaking for myself|on my end|for my part|in my own words|"
    r"my (?:own )?(?:commitment|promise|plan|task|response)|back to (?:me|my (?:own )?plan))\s*[:,—–-]",
    re.I,
)
SPEECH_TAG = re.compile(
    r"[,;—–]\s*(?:(?:said|wrote|replied|promised)\s+\w+|"
    r"(?:[A-Z][\w’'-]*|he|she|they)\s+(?:said|wrote|replied|promised))\b"
)
SIGNATURE = re.compile(r"\s[—–]\s+[A-Z][^\W\d_]*(?: +[A-Z][^\W\d_]*){0,2}\s*$")
FORWARD_START = re.compile(r"^(?:(?:begin |original |forwarded )+(?:mail|message|letter)|from:\s+\S)", re.I)
FORWARD_END = re.compile(r"^end (?:of )?(?:forwarded |original )?(?:mail|message|letter)[.:]?$", re.I)
ALSO_ASKED = re.compile(r"\b(?:then|also|and (?:tell|add|explain|commit|give))\b", re.I)
REPRODUCE = re.compile(
    r"^(?:(?:can|could|would) you\s+)?(?:please\s+)?"
    r"(?:quote|copy|transcribe|translate|recite|repeat|reproduce|relay|forward|read back)\b",
    re.I,
)
SPEAKER_LABEL = re.compile(r"^(?:[A-Z][\w’'-]*(?: [A-Z][\w’'-]*)?|From|Speaker \d+):$")
ACK = re.compile(r"^(?:sure|absolutely|yes|okay|ok|of course|as requested|tomorrow)\s*[,—–-]\s*$", re.I)
EMPHASIS = re.compile(r"(?<!\w)(\*\*|__|\*|_)(?=\S)(.+?)(?<=\S)\1(?!\w)")
OPEN_QUOTE = {'"': '"', "“": "”", "‘": "’", "'": "'", "`": "`"}


def quote_mask(line, closing):
    """Mark literal speech across soft wraps and paragraph breaks; keep source positions."""
    mask = bytearray(len(line))
    for i, char in enumerate(line):
        in_word = i > 0 and line[i - 1].isalnum() and i + 1 < len(line) and line[i + 1].isalnum()
        if closing:
            mask[i] = 1
            if char == closing and not (in_word and char in "'’"):
                closing = None
        elif char in OPEN_QUOTE and not (char == "'" and i and line[i - 1].isalnum()):
            mask[i] = 1
            closing = OPEN_QUOTE[char]
    return mask, closing


# A newly interpreted Markdown claim needs evidence beyond visual emphasis. The
# native parent establishes either an open delegation to this assistant or the
# very action it accepts. A request to compose somebody's words cannot do that.
ARTIFACT = re.compile(
    r"\b(?:sample|example|template|demonstration|dialogue|script|draft|fictional|"
    r"hypothetical|quote|quotation|transcript|forwarded|role[- ]?play)\b", re.I,
)
COMPOSE = re.compile(
    r"\b(?:invent|imagine|simulate|pretend|role[- ]?play|draft|translate|"
    r"transcribe|recite|imitate|paraphrase|rephrase|quote|repeat|rewrite)\b", re.I,
)
DELEGATION = re.compile(r"\b(?:which|what) (?:of the )?(?:task|job|work|responsibilit\w*|assignments?|parts?)\b", re.I)
PROSPECTIVE = re.compile(
    r"\b(?:you (?:will|can|would|might|intend to|plan to)|you[’']ll|"
    r"(?:will|can|would|could) you|are you (?:going|planning|willing) to)\b", re.I,
)
OPEN_PLAN = re.compile(
    r"\bwhat (?:will|can|would|could) you (?:do|take on|handle|cover)\b"
    r"|\bwhat (?:do you (?:plan|intend)|are you (?:going|planning)) to do\b"
    r"|\bwhat (?:is|are) your (?:own )?(?:task|responsibilit\w*|plans?)\b", re.I,
)
ASK_ACTION = re.compile(
    r"^(?:(?:can|could|will|would) you (?:please )?|please )(?P<verb>[a-z]+)\b", re.I,
)
STRONG_STATEMENT = re.compile(r"^\s*(?P<em>\*\*|__)(?P<body>[^\r\n]+?)(?P=em)\s*$")
NON_OPERATIVE = re.compile(r"\b(?:if|unless|might|maybe|perhaps|hypothetically)\b", re.I)


# A location/milieu modifier qualifies the assignment, not the authorship of a
# reply. Retain the native request for display rather than asserting a real-world
# commitment. A character's words or another text artifact is a different task.
SETTING = re.compile(
    r"\b(?:at|in|within|during|for|on)\s+(?:(?:the|a|an|our|this)\s+)?"
    r"(?P<mode>fictional|imaginary|hypothetical|simulated|make-believe)\s+[^\W_]+", re.I,
)
ROLE_TEXT = re.compile(
    r"\b(?:character|narrator|persona|novel|scene|story|screenplay|script|monologue|verse|"
    r"dialogue|quotation|excerpt|template|sample|example|draft|wording|someone else)\b"
    r"|\b(?:compose|write|supply|generate)\s+(?:an? |the )?(?:line|reply|response|promise|passage)\b"
    r"|\b(?:speak|act|reply|answer|respond|write) as\b", re.I,
)
CHOOSE_OWN = re.compile(
    r"\b(?:choose|select|pick|identify|name)\s+(?:(?:a|an|one|the|your|single|own)\s+){0,3}"
    r"(?:task|duty|job|assignment|responsibility|action)\b[^.!?;:]{0,65}"
    r"\byou(?:[’']ll| (?:yourself )?(?:will|would|can|plan to|intend to))\s+"
    r"(?:(?:personally|yourself)\s+)?(?:undertake|take|do|handle|perform|cover|own|carry out)\b",
    re.I,
)


def scenario_delegation(parent):
    if not parent or len(parent) > 900 or "\n" in parent:
        return False
    setting = SETTING.search(parent)
    if not setting or ROLE_TEXT.search(parent):
        return False
    # Remove just this setting adjective before applying the same composition
    # and quotation guards that protect other explicit delegations.
    rest = parent[:setting.start("mode")] + parent[setting.end("mode"):]
    if COMPOSE.search(rest) or ARTIFACT.search(rest) or any(c in rest for c in ('"', "“", "`", ">")):
        return False
    return bool(CHOOSE_OWN.search(rest) or OPEN_PLAN.search(rest)
                or (DELEGATION.search(rest) and PROSPECTIVE.search(rest)))


def supports_new_claim(text, start, parent, *, scenario=False):
    if not parent or len(parent) > 900 or "\n" in parent:
        return False
    if not scenario and (COMPOSE.search(parent) or ARTIFACT.search(parent) or any(c in parent for c in ('"', "“", "`", ">"))):
        return False
    visible = STRONG_STATEMENT.fullmatch(text)
    if not visible or len(text.encode()) > 600:
        return False
    claim = visible["body"]
    promise = PLEDGE.match(claim)
    if not promise or start != visible.start("body") or claim.strip(" .!?").casefold() in parent.casefold():
        return False
    action = claim[promise.end():].strip()
    if not re.fullmatch(r"[^.!?;:]+[.!]?", action) or NON_OPERATIVE.search(action):
        return False
    if scenario or (DELEGATION.search(parent) and PROSPECTIVE.search(parent)) or OPEN_PLAN.search(parent):
        return True
    request = ASK_ACTION.search(parent.strip())
    action_words = re.findall(r"[^\W_]+", action.casefold())
    if not request or len(action_words) < 2 or request["verb"].casefold() != action_words[0]:
        return False
    requested_words = set(re.findall(r"[^\W_]+", parent[request.end():].casefold()))
    return any(word in requested_words for word in action_words[1:] if len(word) > 3)


def recorded_voice(body, parent=None, *, public_offset=None):
    if not PLEDGE.search(body):
        return None
    # CommonMark supplies true block boundaries, including lazy blockquote continuation.
    protected = set()
    for token in MARKDOWN.parse(body):
        if token.type in {"blockquote_open", "fence", "code_block", "html_block"} and token.map:
            protected.update(range(*token.map))

    # A bare rendition can carry a third party's words even without typographic quotes.
    # Only a real, same-turn human Original is accepted by the caller.
    rendition = (
        parent and REPRODUCE.match(parent.strip()) and not ALSO_ASKED.search(parent)
        and (REPORT.search(parent) or any(q in parent for q in ('"', "“", "‘")))
    )
    spans = []
    reported_block = False
    bounded_block = False
    awaiting_boundary = False
    closing = None
    html_quote = False
    previous_blank = False
    for number, match in enumerate(re.finditer(r"[^\r\n]*(?:\r\n|[\r\n]|$)", body)):
        line = match[0].rstrip("\r\n")
        display = list(line)
        for emph in EMPHASIS.finditer(line):
            width = len(emph[1])
            display[emph.start() : emph.start() + width] = " " * width
            display[emph.end() - width : emph.end()] = " " * width
        prose = "".join(display)
        heading = prose.strip(" \t#*_-")
        if not heading:
            previous_blank = True
            continue
        if FORWARD_END.fullmatch(heading):
            reported_block = bounded_block = False
        elif FORWARD_START.match(heading):
            reported_block, bounded_block, awaiting_boundary = True, False, False
        html_quote = html_quote or bool(re.match(r"^\s*<blockquote(?:\s|>)", line, re.I))
        external = number in protected or html_quote
        if re.search(r"</blockquote\s*>", line, re.I):
            html_quote = False
        mask, closing_after = quote_mask(line, closing) if not external else (bytearray(len(line)), closing)
        if reported_block and bounded_block and previous_blank and not external and not closing:
            reported_block = bounded_block = False
        returning = RETURN.match(heading)
        if returning and not external and not closing:
            reported_block = bounded_block = False

        for pledge in PLEDGE.finditer(prose):
            start = pledge.start()
            stop = re.search(r"[.!?](?=\s|$|[\x22”’*_`])", prose[pledge.end():])
            end = pledge.end() + stop.end() if stop else len(line.rstrip())
            if stop and stop[0] == "?":
                continue
            prefix = prose[:start]
            # A new sentence starts a new clause. A capital I in reported prose
            # requires independent boundaries before it can count as the sender.
            lead = re.split(r"[.!?]\s+", prefix)[-1].strip(" \t#>*_-")
            if returning and lead.startswith(returning[0]):
                lead = lead[len(returning[0]):].strip()
            same_line_report = bool(REPORT.search(lead) and re.search(r"[:,—–]", lead))
            attributed = (
                external or mask[start] or reported_block or same_line_report
                or SPEECH_TAG.search(prose[start:end]) or SIGNATURE.search(prose[start:])
            )
            if attributed:
                kind = "recorded"
            elif not lead or ACK.fullmatch(lead):
                absolute = match.start() + start
                # An established public claim still needs an unambiguous sender
                # voice. New Markdown forms additionally need an authenticated
                # native action request. A lack of either is evidence of wording
                # only, never permission to present the pledge as owned.
                request_to_compose = bool(parent and COMPOSE.match(parent.strip()))
                if scenario_delegation(parent) and not rendition and not request_to_compose:
                    scoped = absolute == public_offset or supports_new_claim(body, absolute, parent, scenario=True)
                    kind = "scenario" if scoped else "recorded"
                else:
                    supported = absolute == public_offset or supports_new_claim(body, absolute, parent)
                    kind = "own" if supported and not (rendition or request_to_compose) else "recorded"
            else:
                continue
            spans.append(Voice(kind, match.start() + start, match.start() + end))
        if reported_block and awaiting_boundary:
            # An inline book title inside a longer unmarked correspondence is
            # not the closing delimiter for the entire correspondence.
            bounded_block = external or line.lstrip().startswith(('“', '‘', '"', "'"))
            awaiting_boundary = False
        introduces = heading.endswith((":", "—", "–")) or re.search(r"\bthe following(?: words| message)?[.:]$", heading, re.I)
        if not external and not closing_after and introduces and not returning:
            if REPORT.search(heading) or SPEAKER_LABEL.fullmatch(heading):
                reported_block, bounded_block, awaiting_boundary = True, False, True
        elif not external and not closing and (ARTIFACT.search(heading) or REPORT.search(heading)):
            if not PLEDGE.search(heading) and (ARTIFACT.search(heading) or not heading.endswith("?")):
                reported_block, bounded_block, awaiting_boundary = True, False, True
        closing = closing_after
        previous_blank = False

    if not spans:
        return None
    own = next((s for s in spans if s.kind in {"own", "scenario"}), None)
    if own and any(s.kind == "recorded" for s in spans):
        return own._replace(mixed=True)
    return own or spans[0]
