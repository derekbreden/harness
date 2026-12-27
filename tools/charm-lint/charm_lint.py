#!/usr/bin/env python3
"""v0.3 deterministic syntax, multi-plane, & speech-prep checker for Derek's command language.

Reads registered bare charm names from memory/global/charms.md and multi-plane
spoken/thought/spelled entries from spoken_lexicon.json (seeded with `Im a`),
distinguishes static Syntax Errors (E1xx) and Parse/Lexical Warnings (W2xx) from
Binding (B3xx) and Runtime (R4xx) failures, separates tapped vs. voice-transcribed
channels, parses spoken spells ("speak a spell … end spell"), exposes bare charm
invocations in the AST, renders speech-safe text (`--speak natural|expanded`),
and defaults to soft-warn (non-blocking) per Derek's `warn` charm ("Tell the
user but do not stop them."). Zero external dependencies.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

DEFAULT_CHARMS_PATH = (
    Path(__file__).resolve().parents[2] / "memory" / "global" / "charms.md"
)
DEFAULT_LEXICON_PATH = Path(__file__).resolve().parent / "spoken_lexicon.json"

# Paired delimiters checked for strict LIFO nesting.
# Ordered longest-first so (( matches before (, *** before ** before *, etc.
PAIRED_OPENERS = [
    ("[[", "]]", "charm"),
    ("((", "))", "double_paren"),
    ("!!", "!!", "constraint"),
    ("~~", "~~", "strike"),
    ("***", "***", "emph3"),
    ("**", "**", "emph2"),
    ("(", ")", "paren"),
    ("“", "”", "smart_quote"),
]

# Contexts where empty form literals [[]] or (()) are valid syntax mentions.
META_LITERAL_CONTEXT_RE = re.compile(
    r"\b(?:document|format|pattern|syntax|notation|use\s+of|without|with|called|"
    r"empty|literal|brackets?|parens?|parenthes(?:is|es)|charm|mark|delimiters?|"
    r"form|wrap(?:ped)?|inside|means?)\b",
    re.IGNORECASE,
)

# `()` followed by what the mark is, or is for: he is naming it, not leaving it empty.
EMPTY_PAREN_NAMED_RE = re.compile(r"\(\)\s+(?:as|is|are|means?|marks?|for)\b", re.IGNORECASE)

# Prepositions / meta frames where a bare charm is clearly mentioned, not invoked.
# A reference dates an earlier use. Even "on Tuesday" after it cannot call it.
PRIOR_USE_RE = re.compile(r"\b(?:last\s+true|(?:was|is)\s+the\s+first)\s+$", re.IGNORECASE)
# Paired quotes, without treating the apostrophes in I'm, I'd or a possessive as openers.
SINGLE_QUOTES_RE = re.compile(
    r"(?<!\w)'(?!\s)(?:[^'\n]|(?<=\w)'(?=\w))*'(?!\w)|‘(?:[^‘’\n]|(?<=\w)’(?=\w))*’(?!\w)"
)


def _names_command(before: str, after: str, name: str, charms: Sequence[str]) -> bool:
    """Test this occurrence only. The same line may also use the command."""
    # The two names in a comparison needn't be called. A command
    # following the comparison, even on this line, still counts.
    defined = r"[ \t]+(?:mean\b|are[ \t]+(?:aliases|the[ \t]+(?:combination|same))\b)"
    if (re.match(r"[ \t]*={2,3}[ \t]*[\w-]+", after)
            or re.search(r"[\w-]+[ \t]*={2,3}[ \t]*$", before)
            or re.match(r"[ \t]+(?:or|and)[ \t]+[\w-]+" + defined, after, re.I)
            or (re.search(r"[\w-]+[ \t]+(?:or|and)[ \t]+$", before, re.I)
                and re.match(defined, after, re.I))):
        return True
    # Both names in “point X at Y” are mentions. “Point me at photos” can
    # still use photos, since the other word is not a command.
    other = (re.match(r"\s+at\s+([\w-]+)", after, re.I) if re.search(r"\bpoint\s+$", before, re.I)
             else re.search(r"\bpoint\s+([\w-]+)\s+at\s+$", before, re.I))
    if other and any(other[1].casefold() == word.casefold() for word in charms):
        return True
    if name.casefold() == "fix" and re.search(r"\b(?:the|a|this|that|my|your|our|do not|don['’]t|did you)\s+$", before, re.I):
        return True
    return bool(
        re.search(r"\b(?:the|a|this|that|my|your|our)\s+command\s+$", before, re.I)
        or (re.search(r"\b(?:the|a|this|that|my|your|our)\s+$", before, re.I)
            and re.match(r"\s+(?:command|charm)\b", after, re.I))
        or (re.search(r"\bwhat\s+does\s+$", before, re.I) and re.match(r"\s+(?:mean|do)\b", after, re.I))
        or (re.search(r"\bwhat\s+is\s+$", before, re.I) and re.match(r"\s*\?", after))
    )


META_MENTION_BEFORE_RE = re.compile(
    r"\b(?:about|word|called|term|charm|keyword|key\s+word|means?|meaning\s+of|"
    r"define|defining|defined|like|thought|use\s+of|format\s+for|new|bare)\s+$",
    re.IGNORECASE,
)

# Auxiliaries/infinitives that signal a truncated sentence when at final EOF.
TRUNCATED_TAIL_RE = re.compile(
    r"\b(?:and\s+I\s+intend\s+to|I\s+intend\s+to|in\s+order\s+to|so\s+that\s+I|"
    r"going\s+to|trying\s+to|want\s+to|need\s+to|have\s+to)\s*$",
    re.IGNORECASE,
)

# Classic slipped-verb / broken-syntax pairs (static lexical/syntax catch).
BROKEN_AUX_RE = re.compile(
    r"\b(?:could|would|should|might|must|can|will)\s+to\b",
    re.IGNORECASE,
)

# Known lexical/spelling-ambiguity patterns (static W206).
LEXICAL_AMBIGUITY_PATTERNS: List[Tuple[re.Pattern[str], str]] = [
    (
        re.compile(r"\b(?:agent|button|word|line|file|item|note)[’']s\s+(?:have|are|were|can|don[’']t|aren[’']t|seem|reach)\b", re.IGNORECASE),
        "possessive apostrophe before plural verb — keep intact in a spell and complete homework across transcripts and frames before treating as unintentional",
    ),
    (
        re.compile(r"\bget\s+remember\s+why\b", re.IGNORECASE),
        "'get remember why' beside 'git remember why' — keep intact in a spell and complete homework across transcripts and frames before treating as unintentional",
    ),
]

# Multi-verb / preposition chain detector (for W202):
# Require a whole word (not a hyphen prefix like `re-process`) and no commas/dashes breaking the clause.
CHAIN_LINK_RE = re.compile(
    r"\b(?:to|for|on)\s+[a-z]{3,}\b(?!-)",
    re.IGNORECASE,
)

# Explicit handler following a completion hole `…` / `...`.
HOLE_HANDLER_RE = re.compile(
    r"(?:…|\.\.\.)\s*(?:explain|tell|finish|fill|complete|connect|show|answer|clarify|parse)\b",
    re.IGNORECASE,
)

# Assignment `LHS = RHS` (outside URLs, code, or >= / <= / == / !=).
EQUALS_OP_RE = re.compile(r"(?<![=!<>])=(?![=>])")

# Paragraph-leading empty `()` followed by non-assignment prose (dictation landed outside parens).
PREFIX_EMPTY_PAREN_RE = re.compile(
    r"^([ \t]*)\(\)(?:[ \t]+(?!=)(\S)|\s*\n[ \t]*(?!=)(\S))"
)

# Explicit cues marking a block as voice-transcribed dictation.
VOICE_CUE_RE = re.compile(
    r"\b(?:voice[- ]transcribed|voice\s+dictat(?:ed|ion)|transcribed\s+(?:rant|message|note|stream)|end\s+spell)\b",
    re.IGNORECASE,
)

# Spoken spell markers inside voice-transcribed blocks (e.g. "That was the spell, end spell.").
SPOKEN_END_SPELL_RE = re.compile(
    r"(?:\bthat\s+was\s+(?:the\s+)?spell\b[,.:;]?\s*|(?:[,;]\s*)?)\bend\s+spell\b[.,!?]?",
    re.IGNORECASE,
)
SPOKEN_START_SPELL_RE = re.compile(
    r"(?:\b(?:speak\s+a|start|begin)\s+spell\b|\b(?:because\s+)?that\s+is\s+a\s+spell\b)[.:,]?\s*",
    re.IGNORECASE,
)


@dataclass
class Diagnostic:
    code: str
    severity: str  # "error" (E1xx) | "warning" (W2xx)
    phase: str     # "syntax" | "disambiguate"
    line: int
    col: int
    span: str
    message: str
    suggestion: Optional[str] = None
    channel: str = "tapped"
    blocking: bool = False


@dataclass
class Node:
    kind: str
    text: str
    line: int
    col: int
    children: List["Node"] = field(default_factory=list)
    channel: str = "tapped"

    def to_sexp(self) -> str:
        if not self.children:
            return f"({self.kind} {json.dumps(self.text, ensure_ascii=False)})"
        inner = " ".join(c.to_sexp() for c in self.children)
        return f"({self.kind} {inner})"


@dataclass
class ChannelBlock:
    start_line: int
    end_line: int
    start_pos: int
    end_pos: int
    channel: str  # "tapped" | "voice"
    reason: str   # "default" | "explicit_tapped" | "explicit_voice" | "prefix_empty_paren" | "voice_cue"
    prefix_empty_paren_pos: Optional[int] = None


@dataclass
class LexiconEntry:
    key: str
    thought: str
    acoustic_ipa: str
    heard_asr: List[str]
    spelled_tapped: str
    tts_natural: str
    tts_expanded: str
    intonation_cues: Dict[str, object] = field(default_factory=dict)
    status: str = "draft-v0.1"


@dataclass
class MultiPlaneMatch:
    key: str
    surface: str
    kind: str  # "multiplane_token" (tapped) | "asr_projection" (voice)
    channel: str
    line: int
    col: int
    thought: str
    spelled_tapped: str
    acoustic_ipa: str
    tts_natural: str
    tts_expanded: str
    intonation_cues: Dict[str, object] = field(default_factory=dict)
    in_spoken_spell: bool = False


@dataclass
class BareCharmMatch:
    charm: str
    surface: str
    line: int
    col: int
    channel: str
    in_spoken_spell: bool = False


@dataclass
class SpokenSpell:
    line: int
    col: int
    text: str
    marker: str
    multiplane_matches: List[MultiPlaneMatch] = field(default_factory=list)
    bare_charms: List[BareCharmMatch] = field(default_factory=list)


@dataclass
class LintResult:
    root: Node
    diagnostics: List[Diagnostic]
    channels: List[ChannelBlock]
    spoken_spells: List[SpokenSpell]
    multiplane_matches: List[MultiPlaneMatch] = field(default_factory=list)
    bare_charms: List[BareCharmMatch] = field(default_factory=list)
    policy: str = "soft-warn"
    blocking: bool = False


def load_spoken_lexicon(lexicon_path: Path = DEFAULT_LEXICON_PATH) -> List[LexiconEntry]:
    """Load multi-plane spoken/thought/spelled entries from spoken_lexicon.json."""
    if not lexicon_path.exists():
        return [
            LexiconEntry(
                key="Im a",
                thought="I am a",
                acoustic_ipa="/aɪm ə/",
                heard_asr=["I'm a", "I’m a"],
                spelled_tapped="Im a",
                tts_natural="I'm a",
                tts_expanded="I am a",
            )
        ]
    data = json.loads(lexicon_path.read_text(encoding="utf-8"))
    entries: List[LexiconEntry] = []
    for raw in data.get("entries", []):
        entries.append(
            LexiconEntry(
                key=str(raw["key"]),
                thought=str(raw["thought"]),
                acoustic_ipa=str(raw.get("acoustic_ipa", "")),
                heard_asr=[str(x) for x in raw.get("heard_asr", [])],
                spelled_tapped=str(raw["spelled_tapped"]),
                tts_natural=str(raw.get("tts_natural", raw["spelled_tapped"])),
                tts_expanded=str(raw.get("tts_expanded", raw["thought"])),
                intonation_cues=dict(raw.get("intonation_cues", {})),
                status=str(raw.get("status", "draft-v0.1")),
            )
        )
    return entries


def _pattern_for_phrase(phrase: str) -> re.Pattern[str]:
    """Compile a boundary-aware regex for a multi-word token that may include apostrophes."""
    escaped = r"\s+".join(re.escape(part) for part in phrase.strip().split())
    return re.compile(rf"(?<!\w){escaped}(?!\w)", re.IGNORECASE)


def _bare_charm_pattern(cname: str) -> re.Pattern[str]:
    """Compile the regex that finds one registered charm used bare.

    A name that ends in a mark (`word.`) is the charm only when it is the whole
    line. `\b` cannot close after a period, and inside a sentence the same
    letters ("the right word.") are ordinary prose.
    """
    if cname and not (cname[-1].isalnum() or cname[-1] == "_"):
        return re.compile(rf"(?m)^{re.escape(cname)}(?=[ \t]*$)", re.IGNORECASE)
    return re.compile(rf"\b{re.escape(cname)}\b", re.IGNORECASE)


def _scan_multiplane_in_span(
    span_text: str,
    base_line: int,
    base_col: int,
    channel: str,
    lexicon: Sequence[LexiconEntry],
    in_spoken_spell: bool = False,
) -> List[MultiPlaneMatch]:
    """Find multi-plane lexicon matches in a text span (tapped spelling or voice ASR projection)."""
    matches: List[MultiPlaneMatch] = []
    seen_spans: set[Tuple[int, int]] = set()
    for entry in lexicon:
        if channel == "tapped":
            candidates = [(entry.spelled_tapped, "multiplane_token")]
        else:
            candidates = [(entry.spelled_tapped, "multiplane_token")] + [
                (asr_form, "asr_projection") for asr_form in entry.heard_asr
            ]
        for surface_pat, kind in candidates:
            pat = _pattern_for_phrase(surface_pat)
            for m in pat.finditer(span_text):
                key_span = (m.start(), m.end())
                if key_span in seen_spans:
                    continue
                seen_spans.add(key_span)
                rel_line = span_text.count("\n", 0, m.start())
                if rel_line == 0:
                    ln, col = base_line, base_col + m.start()
                else:
                    last_nl = span_text.rfind("\n", 0, m.start())
                    ln = base_line + rel_line
                    col = m.start() - last_nl
                matches.append(
                    MultiPlaneMatch(
                        key=entry.key,
                        surface=m.group(0),
                        kind=kind,
                        channel=channel,
                        line=ln,
                        col=col,
                        thought=entry.thought,
                        spelled_tapped=entry.spelled_tapped,
                        acoustic_ipa=entry.acoustic_ipa,
                        tts_natural=entry.tts_natural,
                        tts_expanded=entry.tts_expanded,
                        intonation_cues=dict(entry.intonation_cues),
                        in_spoken_spell=in_spoken_spell,
                    )
                )
    matches.sort(key=lambda x: (x.line, x.col))
    return matches


def _scan_bare_charms_in_span(
    span_text: str,
    base_line: int,
    base_col: int,
    channel: str,
    charms: Sequence[str],
    in_spoken_spell: bool = False,
) -> List[BareCharmMatch]:
    """Find bare registered charm invocations in a short span (e.g. inside a spoken spell)."""
    hits: List[BareCharmMatch] = []
    # Spoken spans do not go through the delimiter stack. Keep the original offsets.
    span_text = SINGLE_QUOTES_RE.sub(lambda m: "\ufffc" * len(m[0]), span_text)
    span_text = re.sub(r'"[^"\n]*"|“[^”\n]*”|\x60[^\x60\n]*\x60', lambda m: "\ufffc" * len(m[0]), span_text)
    for cname in charms:
        if cname in ("...", "…"):
            continue
        cpat = _bare_charm_pattern(cname)
        for cm in cpat.finditer(span_text):
            before = span_text[: cm.start()]
            if PRIOR_USE_RE.search(before) or _names_command(before, span_text[cm.end():], cname, charms) or META_MENTION_BEFORE_RE.search(before):
                continue
            rel_line = span_text.count("\n", 0, cm.start())
            if rel_line == 0:
                ln, col = base_line, base_col + cm.start()
            else:
                last_nl = span_text.rfind("\n", 0, cm.start())
                ln = base_line + rel_line
                col = cm.start() - last_nl
            hits.append(
                BareCharmMatch(
                    charm=cname,
                    surface=cm.group(0),
                    line=ln,
                    col=col,
                    channel=channel,
                    in_spoken_spell=in_spoken_spell,
                )
            )
    hits.sort(key=lambda x: (x.line, x.col))
    return hits


def render_for_speech(
    raw_text: str,
    mode: str = "natural",
    lexicon: Optional[Sequence[LexiconEntry]] = None,
) -> str:
    """v0.1 hear-a-spell speech preprocessor: render spelled text for natural or expanded TTS."""
    if mode not in ("natural", "expanded"):
        raise ValueError(f"Unsupported speech mode: {mode!r} (expected 'natural' or 'expanded')")
    text = strip_attached_metadata(raw_text)
    entries = list(lexicon if lexicon is not None else load_spoken_lexicon())

    # 1. Translate structural spell operators into speech-friendly phrasing/pauses
    # An ending attached to the stem is spoken as part of the same word.
    out = re.sub(r"([a-zA-Z])\(\((er|est)\)\)(?!\w)", r"\1\2", text)
    out = re.sub(r"~~.*?~~", "", out, flags=re.DOTALL)
    out = re.sub(r"\[\[(.*?)\]\]", r"\1", out)
    out = re.sub(r"\(\(\s*(.*?)\s*\)\)", r", \1,", out)
    out = re.sub(r"!!\s*(.*?)\s*!!", r"\1", out)
    out = re.sub(r"\*\*\*([^*]+?)\*\*\*", r"\1", out)
    out = re.sub(r"\*\*([^*]+?)\*\*", r"\1", out)
    out = re.sub(r"(?<!\w)\*([^*]+?)\*(?!\w)", r"\1", out)
    out = re.sub(r"\s*<<[^\n]*", "", out)

    # 2. Project multi-plane lexicon entries to requested spoken surface
    for entry in entries:
        replacement = entry.tts_natural if mode == "natural" else entry.tts_expanded
        targets = [entry.spelled_tapped]
        if mode == "expanded":
            targets.extend(entry.heard_asr)
        for target in targets:
            pat = _pattern_for_phrase(target)
            out = pat.sub(replacement, out)

    # 3. Clean up whitespace while preserving stanza breaks
    cleaned_lines = []
    for ln in out.splitlines():
        ln = re.sub(r"[ \t]{2,}", " ", ln).strip()
        ln = re.sub(r"\s+,", ",", ln)
        cleaned_lines.append(ln)
    return "\n".join(cleaned_lines).strip()


def load_registered_charms(charms_path: Path = DEFAULT_CHARMS_PATH) -> List[str]:
    """Load bare charm names from `## <name>` headings in memory/global/charms.md."""
    if not charms_path.exists():
        return ["charm", "sleep", "photos", "love", "Oy vey", "...", "…"]
    names: List[str] = []
    for raw_line in charms_path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^##\s+(.+?)\s*$", raw_line)
        if not m:
            continue
        heading = m.group(1).strip()
        # Split aliases like "... / …"
        for part in re.split(r"\s*/\s*", heading):
            p = part.strip()
            if p:
                names.append(p)
    return names


def strip_attached_metadata(text: str) -> str:
    """Strip Think's synthetic attachment footer and [Chat Mode] wrapper if present."""
    text = re.sub(
        r"^\[Attached:.*?\]\s*\n+", "", text, flags=re.DOTALL
    )
    text = re.sub(
        r"^\[Chat Mode — Intellectual Partner\].*?^---\s*\n+",
        "",
        text,
        flags=re.DOTALL | re.MULTILINE,
    )
    text = re.sub(
        r"\n+\[Attached files on Mac:.*$", "", text, flags=re.DOTALL
    )
    return text.strip()


def _line_col(text: str, pos: int) -> Tuple[int, int]:
    line = text.count("\n", 0, pos) + 1
    last_nl = text.rfind("\n", 0, pos)
    col = pos + 1 if last_nl == -1 else pos - last_nl
    return line, col


def _in_code_fence_lines(lines: Sequence[str]) -> List[bool]:
    in_fence = False
    flags: List[bool] = []
    for ln in lines:
        if ln.strip().startswith("```"):
            flags.append(True)
            in_fence = not in_fence
        else:
            flags.append(in_fence)
    return flags


def _segment_channels(
    text: str,
    lines: Sequence[str],
    fence_flags: Sequence[bool],
    channel_override: str = "auto",
) -> Tuple[List[ChannelBlock], List[str]]:
    """Pass 0: segment paragraph blocks into `tapped` vs `voice` channels."""
    line_channels = ["tapped"] * len(lines)
    blocks: List[ChannelBlock] = []

    line_starts: List[int] = []
    off = 0
    for ln in lines:
        line_starts.append(off)
        off += len(ln) + 1

    raw_spans: List[Tuple[int, int]] = []
    cur_start: Optional[int] = None
    for idx, ln in enumerate(lines):
        is_skip = fence_flags[idx] or not ln.strip() or ln.lstrip().startswith(">")
        if is_skip:
            if cur_start is not None:
                raw_spans.append((cur_start, idx - 1))
                cur_start = None
        else:
            if cur_start is None:
                cur_start = idx
    if cur_start is not None:
        raw_spans.append((cur_start, len(lines) - 1))

    for s_idx, e_idx in raw_spans:
        s_pos = line_starts[s_idx]
        e_pos = line_starts[e_idx] + len(lines[e_idx])
        block_text = text[s_pos:e_pos]
        pm = PREFIX_EMPTY_PAREN_RE.match(block_text)
        prefix_pos: Optional[int] = None

        if channel_override == "tapped":
            ch, reason = "tapped", "explicit_tapped"
        elif channel_override == "voice":
            ch, reason = "voice", "explicit_voice"
            if pm:
                prefix_pos = s_pos + len(pm.group(1))
        else:
            if pm:
                ch, reason = "voice", "prefix_empty_paren"
                prefix_pos = s_pos + len(pm.group(1))
            elif VOICE_CUE_RE.search(block_text):
                ch, reason = "voice", "voice_cue"
            else:
                ch, reason = "tapped", "default"

        blocks.append(
            ChannelBlock(
                start_line=s_idx + 1,
                end_line=e_idx + 1,
                start_pos=s_pos,
                end_pos=e_pos,
                channel=ch,
                reason=reason,
                prefix_empty_paren_pos=prefix_pos,
            )
        )
        for li in range(s_idx, e_idx + 1):
            line_channels[li] = ch

    return blocks, line_channels


def _extract_spoken_spells(text: str, block: ChannelBlock) -> List[SpokenSpell]:
    """Extract spoken spell bodies closed by 'end spell' inside a voice block."""
    block_text = text[block.start_pos : block.end_pos]
    spells: List[SpokenSpell] = []
    search_floor = 0
    for end_m in SPOKEN_END_SPELL_RE.finditer(block_text):
        prefix = block_text[search_floor : end_m.start()]
        starts = list(SPOKEN_START_SPELL_RE.finditer(prefix))
        if starts:
            rel_start = search_floor + starts[-1].end()
            raw_body = prefix[starts[-1].end() :]
        else:
            p = prefix.rstrip()
            lead_m = re.match(r"^\s*(?:\(\)|[(])\s*", p)
            lead_skip = lead_m.end() if lead_m else 0
            p_clean = p[lead_skip:]
            breaks = list(re.finditer(r"[.!?]\s+", p_clean[:-1] if len(p_clean) > 1 else ""))
            if breaks:
                rel_start = search_floor + lead_skip + breaks[-1].end()
                raw_body = p_clean[breaks[-1].end() :]
            else:
                rel_start = search_floor + lead_skip
                raw_body = p_clean
        body = raw_body.strip()
        if body:
            lead_ws = len(raw_body) - len(raw_body.lstrip())
            ln, col = _line_col(text, block.start_pos + rel_start + lead_ws)
            spells.append(SpokenSpell(line=ln, col=col, text=body, marker=end_m.group(0).strip()))
        search_floor = end_m.end()
    return spells


def _clip_source_line(
    src: str, col: int, span_len: int, max_width: int = 100
) -> Tuple[str, int, int]:
    """Return (display_line, caret_col_0based, caret_len) clipped cleanly around col."""
    idx = max(0, col - 1)
    if len(src) <= max_width:
        return src, idx, max(1, min(span_len, max(1, len(src) - idx)))
    left = max(0, idx - 20)
    right = min(len(src), left + max_width)
    if right == len(src):
        left = max(0, right - max_width)
    prefix = "…" if left > 0 else ""
    suffix = "…" if right < len(src) else ""
    snippet = prefix + src[left:right] + suffix
    caret_pos = len(prefix) + (idx - left)
    caret_len = max(1, min(span_len, len(snippet) - caret_pos))
    return snippet, caret_pos, caret_len


def _check_single_star_emphasis(
    line_text: str, line_no: int, diags: List[Diagnostic]
) -> None:
    """Check single `*...*` balance while allowing postfix errata `word*` and `**`/`***`."""
    # Mask out ***, **, and postfix word* (preceded by word char, followed by whitespace/punct/EOL,
    # when not closing an open *).
    masked = line_text
    # Mask backtick spans first so code ticks don't interfere
    masked = re.sub(r"`[^`]*`", lambda m: " " * len(m.group(0)), masked)
    # Remove ***...*** and **...** spans if balanced
    masked = re.sub(r"\*\*\*[^*]+?\*\*\*", lambda m: " " * len(m.group(0)), masked)
    masked = re.sub(r"\*\*[^*]+?\*\*", lambda m: " " * len(m.group(0)), masked)

    # Scan remaining single * tokens
    open_pos: Optional[int] = None
    i = 0
    n = len(masked)
    while i < n:
        if masked[i] == "*":
            # Skip any leftover ** or *** handled by main stack checker
            if i + 1 < n and masked[i + 1] == "*":
                while i < n and masked[i] == "*":
                    i += 1
                continue
            prev_ch = masked[i - 1] if i > 0 else " "
            next_ch = masked[i + 1] if i + 1 < n else " "
            # Bullet list item "* foo"
            if open_pos is None and line_text[:i].strip() == "" and next_ch == " ":
                i += 1
                continue
            # Bare orphan "*" surrounded by spaces
            if prev_ch.isspace() and (next_ch.isspace() or i == n - 1):
                diags.append(
                    Diagnostic(
                        code="E105",
                        severity="error",
                        phase="syntax",
                        line=line_no,
                        col=i + 1,
                        span="*",
                        message="Orphan '*' with no attached word or enclosed span",
                        suggestion="Attach directly to a word (`word*` for errata or `*word*` for emphasis)",
                    )
                )
                i += 1
                continue
            if open_pos is None:
                # Could be postfix errata `word*` (e.g. `everything*`)
                if prev_ch.isalnum() and (next_ch.isspace() or next_ch in ".,;:!?)"):
                    i += 1
                    continue
                open_pos = i
            else:
                open_pos = None
        i += 1

    if open_pos is not None:
        diags.append(
            Diagnostic(
                code="E101",
                severity="error",
                phase="syntax",
                line=line_no,
                col=open_pos + 1,
                span=line_text[open_pos : min(n, open_pos + 24)],
                message="Unclosed `*` emphasis span",
                suggestion="Add a matching closing `*`",
            )
        )


def analyze_utterance(
    raw_text: str,
    registered_charms: Optional[Sequence[str]] = None,
    channel: str = "auto",
    lexicon: Optional[Sequence[LexiconEntry]] = None,
) -> LintResult:
    """Parse an utterance into a rough AST with channel segmentation, spoken spells, multi-plane tokens, and E1xx/W2xx diagnostics."""
    text = strip_attached_metadata(raw_text)
    charms = list(
        registered_charms if registered_charms is not None else load_registered_charms()
    )
    entries = list(lexicon if lexicon is not None else load_spoken_lexicon())
    charms_lower = {c.lower(): c for c in charms}

    diags: List[Diagnostic] = []
    root = Node("utterance", text, 1, 1)

    # Offsets below advance by one character for each LF, including in CRLF.
    lines = text.split("\n")
    fence_flags = _in_code_fence_lines(lines)

    # ---- PASS 0: Segment paragraph blocks into tapped vs. voice channels ----
    blocks, line_channels = _segment_channels(text, lines, fence_flags, channel_override=channel)
    prefix_paren_blocks: Dict[int, ChannelBlock] = {
        b.prefix_empty_paren_pos: b
        for b in blocks
        if b.prefix_empty_paren_pos is not None
    }
    voice_containers: Dict[int, Node] = {}
    for blk in blocks:
        if blk.channel == "voice" and blk.prefix_empty_paren_pos is None:
            vnode = Node(
                "voice_block",
                text[blk.start_pos : blk.end_pos].strip(),
                blk.start_line,
                1,
                channel="voice",
            )
            root.children.append(vnode)
            voice_containers[blk.start_pos] = vnode

    def _channel_at(line_no: int) -> str:
        if 1 <= line_no <= len(line_channels):
            return line_channels[line_no - 1]
        return "tapped"

    # Build a masked copy for delimiter scanning:
    # - Skip quoted `> ...` lines and fenced code blocks (quoted text belongs to the prior speaker!)
    # - Skip inline backtick code spans
    scan_chars: List[str] = list(text)
    pos = 0
    for idx, ln in enumerate(lines):
        ln_len = len(ln)
        if fence_flags[idx] or ln.lstrip().startswith(">"):
            for k in range(pos, pos + ln_len):
                scan_chars[k] = " "
        else:
            # Mask inline `code`
            for m in re.finditer(r"`[^`]*`", ln):
                for k in range(pos + m.start(), pos + m.end()):
                    scan_chars[k] = " "
        pos += ln_len + 1  # +1 for '\n'
    scan = SINGLE_QUOTES_RE.sub(lambda m: "\ufffc" * len(m[0]), "".join(scan_chars))

    # ---- PASS 1: Strict LIFO paired-delimiter stack parser (E101, E102, E103, E104, E106, W208) ----
    # Track explicit open frames: (opener, closer, kind, start_pos, node)
    stack: List[Tuple[str, str, str, int, Node]] = []
    closed_nodes: List[Tuple[int, int, Node]] = []

    def _attach_node(node_pos: int, node: Node) -> None:
        if stack:
            stack[-1][4].children.append(node)
            return
        for blk in blocks:
            if blk.start_pos <= node_pos <= blk.end_pos and blk.start_pos in voice_containers:
                voice_containers[blk.start_pos].children.append(node)
                return
        root.children.append(node)

    i = 0
    n = len(scan)
    while i < n:
        # Prefix `() <prose>` dictation-outside-parens recovery (W208 instead of E103)
        if i in prefix_paren_blocks:
            blk = prefix_paren_blocks[i]
            ln, col = _line_col(text, i)
            recovered = text[i + 2 : blk.end_pos].strip()
            vnode = Node("voice_aside", recovered, ln, col, channel="voice")
            root.children.append(vnode)
            voice_containers[blk.start_pos] = vnode
            diags.append(
                Diagnostic(
                    code="W208",
                    severity="warning",
                    phase="disambiguate",
                    line=ln,
                    col=col,
                    span="()",
                    message="Dictated text landed outside prefix `()` — recovered following paragraph as a voice-transcribed aside",
                    suggestion="Place aside text inside `(...)` if tapping, or keep prefix `()` as a shorthand voice-rant marker",
                    channel="voice",
                    blocking=False,
                )
            )
            i += 2
            continue

        # Check triple brackets [[[ -> E106
        if scan.startswith("[[[", i):
            ln, col = _line_col(text, i)
            diags.append(
                Diagnostic(
                    code="E106",
                    severity="error",
                    phase="syntax",
                    line=ln,
                    col=col,
                    span="[[[",
                    message="Ambiguous triple bracket '[[[' — charms use double brackets `[[...]]`",
                    suggestion="Use `[[word]]` for a charm definition",
                )
            )
            i += 3
            continue

        # Check empty form literals [[]] and (())
        if scan.startswith("[[]]", i) or scan.startswith("(())", i):
            lit = scan[i : i + 4]
            ln, col = _line_col(text, i)
            node = Node("form_literal", lit, ln, col, channel=_channel_at(ln))
            _attach_node(i, node)
            closed_nodes.append((i, i + 4, node))
            # Check whether surrounding line is a meta mention or an execution slot
            line_text = lines[ln - 1]
            if not META_LITERAL_CONTEXT_RE.search(line_text):
                diags.append(
                    Diagnostic(
                        code="E103",
                        severity="error",
                        phase="syntax",
                        line=ln,
                        col=col,
                        span=lit,
                        message=f"Empty form literal `{lit}` used outside a syntax/meta context",
                        suggestion=f"Supply an inner expression (`{lit[:2]}...{lit[2:]}`) or mention it explicitly (e.g. 'the {lit} format')",
                    )
                )
            i += 4
            continue

        # Check empty !!!! or ~~~~
        if scan.startswith("!!!!", i) or scan.startswith("~~~~", i):
            tok = scan[i : i + 4]
            ln, col = _line_col(text, i)
            diags.append(
                Diagnostic(
                    code="E103",
                    severity="error",
                    phase="syntax",
                    line=ln,
                    col=col,
                    span=tok,
                    message=f"Empty delimiter pair `{tok}` has no enclosed expression",
                    suggestion=f"Wrap an expression inside `{tok[:2]}...{tok[2:]}`",
                )
            )
            i += 4
            continue

        # A run of three opens alone cannot distinguish (((a))b) from
        # (((a)b)). If a pair closes first, move the middle open to the
        # inner order. Preserve longest-first when all three close together.
        if (scan.startswith("))", i) and len(stack) >= 2
                and stack[-1][0] == "(" and stack[-2][0] == "(("
                and stack[-1][3] == stack[-2][3] + 2):
            end = i + 2
            while end < n and scan[end] == ")":
                end += 1
            if (end - i) % 2 == 0:
                start, outer = stack[-2][3:]
                inner_node = stack[-1][4]
                outer.kind = "paren"
                inner_node.kind = "double_paren"
                inner_node.col -= 1
                stack[-2] = ("(", ")", outer.kind, start, outer)
                stack[-1] = ("((", "))", inner_node.kind, start + 1, inner_node)

        # Check if current position closes the top of stack (for symmetric tokens like !!, ~~, ***, **)
        if stack and scan.startswith(stack[-1][1], i):
            opener, closer, kind, start_pos, node = stack.pop()
            inner = text[start_pos + len(opener) : i]
            node.text = inner
            node.channel = _channel_at(node.line)
            end_pos = i + len(closer)
            _attach_node(start_pos, node)
            closed_nodes.append((start_pos, end_pos, node))

            # Empty () check (mid-line or lone empty () remains E103, soft-warn, unless it names the mark)
            line_text = lines[node.line - 1]
            if kind == "paren" and inner.strip() == "" and not (
                META_LITERAL_CONTEXT_RE.search(line_text) or EMPTY_PAREN_NAMED_RE.search(line_text)
            ):
                diags.append(
                    Diagnostic(
                        code="E103",
                        severity="error",
                        phase="syntax",
                        line=node.line,
                        col=node.col,
                        span="()",
                        message="Empty parenthetical `()` has no inner instruction",
                        suggestion="Supply the words, or say what `()` is when naming the mark",
                    )
                )

            # Contradictory force wrappers: !!~~...~~!! or ~~!!...!!~~ (E104)
            if kind in ("constraint", "strike"):
                opposite = "strike" if kind == "constraint" else "constraint"
                stripped_inner = inner.strip()
                opp_tok = "~~" if opposite == "strike" else "!!"
                if (
                    stripped_inner.startswith(opp_tok)
                    and stripped_inner.endswith(opp_tok)
                    and len(stripped_inner) > 4
                ):
                    diags.append(
                        Diagnostic(
                            code="E104",
                            severity="error",
                            phase="syntax",
                            line=node.line,
                            col=node.col,
                            span=text[start_pos:end_pos],
                            message="Contradictory wrappers: same expression wrapped in both `!!...!!` (must execute) and `~~...~~` (withdrawn)",
                            suggestion="Separate the withdrawn impulse (`~~...~~`) from the surviving hard constraint (`!!...!!`)",
                        )
                    )

            # Nested [[...]] inside [[...]] check handled on open; check charm-specific warnings here:
            if kind == "charm":
                words_in_charm = inner.strip().split()
                if len(words_in_charm) > 4 and inner.strip().lower() not in charms_lower:
                    diags.append(
                        Diagnostic(
                            code="W203",
                            severity="warning",
                            phase="disambiguate",
                            line=node.line,
                            col=node.col,
                            span=text[start_pos:end_pos],
                            message=f"`[[...]]` wraps {len(words_in_charm)} words — looks like a parenthetical clause, not a charm key",
                            suggestion="Use `((...))` if he won't say it again, or shorten the `[[charm]]` key to 1–3 words",
                        )
                    )
                elif inner.strip() in ("...", "…"):
                    if node.channel == "tapped" and not any(frame[2] in ("quote", "smart_quote", "strike") for frame in stack):
                        diags.append(
                            Diagnostic(
                                code="W206",
                                severity="warning",
                                phase="disambiguate",
                                line=node.line,
                                col=node.col,
                                span=text[start_pos:end_pos],
                                message="`[[...]]` is ambiguous between the ellipsis charm (`...`) and a metasyntactic placeholder",
                                suggestion="If defining/invoking the ellipsis charm, state it; if showing syntax, use `[[]]`",
                            )
                        )
                elif inner.strip().lower() in charms_lower:
                    diags.append(
                        Diagnostic(
                            code="W207",
                            severity="warning",
                            phase="disambiguate",
                            line=node.line,
                            col=node.col,
                            span=text[start_pos:end_pos],
                            message=f"Charm `[[{inner.strip()}]]` is already defined in charms.md",
                            suggestion=f"Use bare `{inner.strip()}` to call it, or keep `[[{inner.strip()}]]` to refine its definition on this draft",
                        )
                    )

            # Double-paren attachment / trailing-space lint (W201, tapped-only)
            if kind == "double_paren" and _channel_at(node.line) == "tapped":
                if inner.endswith(" ") or inner.startswith(" "):
                    diags.append(
                        Diagnostic(
                            code="W201",
                            severity="warning",
                            phase="disambiguate",
                            line=node.line,
                            col=node.col,
                            span=text[start_pos:end_pos],
                            message="Leading/trailing space inside `((...))` — check whether attachment to left or right clause is intended",
                            suggestion="Tighten brackets around the sub-expression (`((expr))`) and bind clearly to its target",
                        )
                    )

            i = end_pos
            continue

        # Check if current position matches a CLOSER of a deeper open frame (crossing nesting -> E102)
        matched_deeper_closer = False
        for depth in range(len(stack) - 2, -1, -1):
            op_d, cl_d, kind_d, sp_d, node_d = stack[depth]
            # Only treat non-symmetric closers (]], )), ), ”) as definite crossing closers here
            if cl_d != op_d and scan.startswith(cl_d, i):
                top_op, top_cl, _, top_sp, top_node = stack[-1]
                ln, col = _line_col(text, i)
                diags.append(
                    Diagnostic(
                        code="E102",
                        severity="error",
                        phase="syntax",
                        line=ln,
                        col=col,
                        span=cl_d,
                        message=f"Crossing/mismatched nesting: saw `{cl_d}` (closing `{op_d}` at L{node_d.line}:{node_d.col}) while `{top_op}` (L{top_node.line}:{top_node.col}) is still open",
                        suggestion=f"Close `{top_cl}` before closing `{cl_d}`",
                    )
                )
                # Pop down to and including depth to recover cleanly
                while len(stack) > depth:
                    stack.pop()
                i += len(cl_d)
                matched_deeper_closer = True
                break
        if matched_deeper_closer:
            continue

        # Check stray non-symmetric closers (`]]`, `))`, `)`, `”`) with no opener (E102)
        stray_closer = None
        for op, cl, kind in PAIRED_OPENERS:
            if cl != op and scan.startswith(cl, i):
                # Allow `1)` numbered lists like `(1)` already matched, or `1)` without `(`:
                if cl == ")" and i > 0 and scan[i - 1].isdigit():
                    continue
                stray_closer = (op, cl)
                break
        if stray_closer:
            ln, col = _line_col(text, i)
            diags.append(
                Diagnostic(
                    code="E102",
                    severity="error",
                    phase="syntax",
                    line=ln,
                    col=col,
                    span=stray_closer[1],
                    message=f"Unexpected closing `{stray_closer[1]}` with no matching `{stray_closer[0]}`",
                    suggestion=f"Remove the stray `{stray_closer[1]}` or add its opening `{stray_closer[0]}`",
                )
            )
            i += len(stray_closer[1])
            continue

        # Check openers
        matched_opener = False
        for op, cl, kind in PAIRED_OPENERS:
            if scan.startswith(op, i):
                # Avoid false-positive trailing `!!` at end of sentence (e.g. `asking you!!`)
                # Treat `!!` as paired opener only if NOT preceded immediately by a word char without space,
                # OR if there is another `!!` later in the same paragraph.
                if op == "!!":
                    prev_ch = scan[i - 1] if i > 0 else " "
                    para_end = scan.find("\n\n", i + 2)
                    if para_end == -1:
                        para_end = n
                    has_later_close = "!!" in scan[i + 2 : para_end]
                    if prev_ch.isalnum() and not has_later_close:
                        # Trailing emotional `!!` (valid non-paired exclamation)
                        i += 2
                        matched_opener = True
                        break
                # Nested [[ inside [[ -> E106
                if kind == "charm" and any(f[2] == "charm" for f in stack):
                    ln, col = _line_col(text, i)
                    diags.append(
                        Diagnostic(
                            code="E106",
                            severity="error",
                            phase="syntax",
                            line=ln,
                            col=col,
                            span="[[",
                            message="Nested charm `[[...]]` inside another `[[...]]`",
                            suggestion="Compose charms sequentially (`[[a]] on [[b]]`) instead of nesting `[[` inside `[[`",
                        )
                    )
                ln, col = _line_col(text, i)
                node = Node(kind, "", ln, col)
                stack.append((op, cl, kind, i, node))
                i += len(op)
                matched_opener = True
                break
        if matched_opener:
            continue

        # Straight ASCII quotes "..." balance per paragraph (skip contractions — only double quote ")
        if scan[i] == '"':
            if stack and stack[-1][0] == '"':
                op, cl, kind, start_pos, node = stack.pop()
                node.text = text[start_pos + 1 : i]
                node.channel = _channel_at(node.line)
                _attach_node(start_pos, node)
                closed_nodes.append((start_pos, i + 1, node))
            else:
                ln, col = _line_col(text, i)
                stack.append(('"', '"', "quote", i, Node("mention", "", ln, col, channel=_channel_at(ln))))
            i += 1
            continue

        i += 1

    # Derek opens `(` and `((` without closing them, on purpose (2026-12-24: "my use of
    # opens without closes"). One left open holds the rest of his message and is never an
    # error. Any other mark left open is an E101. Innermost first, so each open lands
    # inside the open it was written in.
    continued_lines: set[int] = set()
    # A later close can finish an aside without moving the line where
    # careful spelling ended. Keep the paired node for the drop question.
    for start, end, node in closed_nodes:
        if (node.kind == "paren" and node.col == 1 and lines[node.line - 1].rstrip() == "("
                and scan[start + 1:end - 1].strip()):
            previous = node.line - 1
            while previous and not lines[previous - 1].strip():
                previous -= 1
            continued_lines.add(previous)
    unfinished_quote_or_strike = len(text)
    while stack:
        op, cl, kind, start_pos, node = stack.pop()
        if kind in ("quote", "smart_quote", "strike"):
            unfinished_quote_or_strike = start_pos
        if kind in ("paren", "double_paren"):
            node.kind = f"open_{kind}"
            node.text = text[start_pos + len(op) :].strip()
            node.channel = _channel_at(node.line)
            # A bare ( can carry the rest of a thought across a blank line.
            # Count only a leading, unclosed ( with words of his own after it.
            if (
                kind == "paren"
                and not lines[node.line - 1][: node.col - 1].strip()
                and scan[start_pos + 1 :].strip()
            ):
                previous = node.line - 1
                while previous and not lines[previous - 1].strip():
                    previous -= 1
                continued_lines.add(previous)
            _attach_node(start_pos, node)
            continue
        for child in node.children:  # keep what he wrote after the mark that is an error
            _attach_node(start_pos, child)
        preview = text[start_pos : min(n, start_pos + 28)].replace("\n", " ")
        diags.append(
            Diagnostic(
                code="E101",
                severity="error",
                phase="syntax",
                line=node.line,
                col=node.col,
                span=preview,
                message=f"Unclosed `{op}` — expected matching `{cl}` before end of message",
                suggestion=f"Add closing `{cl}`",
            )
        )

    # Extract spoken spells closed by "end spell" inside voice-channel blocks
    # and resolve multi-plane tokens + bare charms inside each spoken spell body.
    spoken_spells: List[SpokenSpell] = []
    multiplane_matches: List[MultiPlaneMatch] = []
    bare_charms: List[BareCharmMatch] = []
    spoken_spell_keys: set[Tuple[int, int, str]] = set()
    for blk in blocks:
        if blk.channel == "voice":
            extracted = _extract_spoken_spells(text, blk)
            container = voice_containers.get(blk.start_pos, root)
            for sp in extracted:
                sp_mp = _scan_multiplane_in_span(
                    sp.text, sp.line, sp.col, "voice", entries, in_spoken_spell=True
                )
                sp_bc = _scan_bare_charms_in_span(
                    sp.text, sp.line, sp.col, "voice", charms, in_spoken_spell=True
                )
                sp.multiplane_matches = sp_mp
                sp.bare_charms = sp_bc
                sp_node = Node("spoken_spell", sp.text, sp.line, sp.col, channel="voice")
                for mp in sp_mp:
                    sp_node.children.append(Node(mp.kind, mp.surface, mp.line, mp.col, channel="voice"))
                    multiplane_matches.append(mp)
                    spoken_spell_keys.add((mp.line, mp.col, mp.key))
                for bc in sp_bc:
                    sp_node.children.append(Node("bare_charm", bc.surface, bc.line, bc.col, channel="voice"))
                    bare_charms.append(bc)
                    spoken_spell_keys.add((bc.line, bc.col, bc.charm.lower()))
                container.children.append(sp_node)
                spoken_spells.append(sp)

    # ---- PASS 2: Line-level & clause-level operators (E105, E107, E108, E109, W201..W209) ----
    # Keep bracketed, quoted and withdrawn words out of bare calls.
    in_charm_or_mention = [False] * len(text)
    for sp, ep, nd in closed_nodes:
        if nd.kind in ("charm", "mention", "smart_quote", "strike"):
            for k in range(sp, min(ep, len(text))):
                in_charm_or_mention[k] = True

    char_offset = 0
    for idx, ln in enumerate(lines):
        line_no = idx + 1
        ch = line_channels[idx]
        stripped = ln.strip()
        if fence_flags[idx] or stripped.startswith(">") or not stripped:
            char_offset += len(ln) + 1
            continue

        # Single-star emphasis / orphan `*`
        _check_single_star_emphasis(ln, line_no, diags)

        # `<<` margin tags: E105 (orphan at start), E107 (conflicting multiple tags)
        tag_matches = list(re.finditer(r"<<", ln))
        if tag_matches:
            if ln[: tag_matches[0].start()].strip() == "":
                diags.append(
                    Diagnostic(
                        code="E105",
                        severity="error",
                        phase="syntax",
                        line=line_no,
                        col=tag_matches[0].start() + 1,
                        span="<<",
                        message="Orphan postfix `<<` margin tag with no preceding clause on this line",
                        suggestion="Place `<< <tag>` at the end of the clause it labels",
                    )
                )
            if len(tag_matches) > 1:
                diags.append(
                    Diagnostic(
                        code="E107",
                        severity="error",
                        phase="syntax",
                        line=line_no,
                        col=tag_matches[1].start() + 1,
                        span=ln[tag_matches[1].start() :],
                        message="Multiple `<<` margin tags on one line",
                        suggestion="Keep one `<< <role>` tag per line or split into separate lines",
                    )
                )

        # `=` explicit binding completeness (E108) — ignore URLs (`?a=b`) and markdown code
        ln_no_urls = re.sub(r"https?://\S+", lambda m: " " * len(m.group(0)), ln)
        ln_no_urls = re.sub(r"`[^`]*`", lambda m: " " * len(m.group(0)), ln_no_urls)
        for eq_m in EQUALS_OP_RE.finditer(ln_no_urls):
            lhs = ln_no_urls[: eq_m.start()].strip()
            rhs = ln_no_urls[eq_m.end() :].strip()
            if not lhs or not rhs:
                diags.append(
                    Diagnostic(
                        code="E108",
                        severity="error",
                        phase="syntax",
                        line=line_no,
                        col=eq_m.start() + 1,
                        span=ln.strip(),
                        message="Incomplete `=` binding — requires both left-hand and right-hand terms",
                        suggestion="Write `X = Y` with both sides supplied",
                    )
                )

        # Broken auxiliary collisions (`could to`): E109 in tapped, W209 in voice
        for bm in BROKEN_AUX_RE.finditer(ln):
            if ch == "tapped":
                diags.append(
                    Diagnostic(
                        code="E109",
                        severity="error",
                        phase="syntax",
                        line=line_no,
                        col=bm.start() + 1,
                        span=bm.group(0),
                        message=f"Missing verb in `{bm.group(0)}` — broken auxiliary-to-infinitive sequence",
                        suggestion="Keep intact in a spell and complete homework (transcripts, my self, frames) before treating as unintentional",
                    )
                )
            else:
                diags.append(
                    Diagnostic(
                        code="W209",
                        severity="warning",
                        phase="disambiguate",
                        line=line_no,
                        col=bm.start() + 1,
                        span=bm.group(0),
                        message=f"Voice-channel dictation slip on `{bm.group(0)}` — tolerated without halting",
                        suggestion=f"Intended `{bm.group(0).split()[0]} use to` (if tapped)",
                    )
                )

        # Multi-plane lexicon scan across both tapped (`Im a`) and voice (`I'm a` ASR projection) lines
        line_mp = _scan_multiplane_in_span(ln, line_no, 1, ch, entries, in_spoken_spell=False)
        for mp in line_mp:
            abs_pos = char_offset + (mp.col - 1)
            if abs_pos < len(in_charm_or_mention) and in_charm_or_mention[abs_pos]:
                continue
            if (mp.line, mp.col, mp.key) in spoken_spell_keys:
                continue
            multiplane_matches.append(mp)
            _attach_node(abs_pos, Node(mp.kind, mp.surface, mp.line, mp.col, channel=ch))

        # Tapped-only lexical, chain, hole, and bare-charm-in-prose checks (quiet in voice spans)
        if ch == "tapped":
            # Keep columns intact. A quote or a withdrawn phrase cannot supply
            # a link, interrupt a chain with its punctuation, or join two words.
            active = "".join(
                char if pos < unfinished_quote_or_strike and not in_charm_or_mention[pos]
                and char == scan[pos] == ln_no_urls[pos - char_offset]
                else "\ufffc"
                for pos, char in enumerate(ln, char_offset)
            )
            # Lexical / spelling ambiguities (W206)
            for pat, desc in LEXICAL_AMBIGUITY_PATTERNS:
                for lm in pat.finditer(active):
                    diags.append(
                        Diagnostic(
                            code="W206",
                            severity="warning",
                            phase="disambiguate",
                            line=line_no,
                            col=lm.start() + 1,
                            span=lm.group(0),
                            message=f"Lexical ambiguity on `{lm.group(0)}`: {desc}",
                        )
                    )

            # Unparenthesized multi-verb / preposition chain (W202)
            if not any(tok in active for tok in ("(", ")", "[[", "]]", ":", ",", " - ", " — ")):
                chain_hits = list(CHAIN_LINK_RE.finditer(active))
                if len(chain_hits) >= 4 and len(active.replace("\ufffc", " ").split()) >= 14:
                    diags.append(
                        Diagnostic(
                            code="W202",
                            severity="warning",
                            phase="disambiguate",
                            line=line_no,
                            col=chain_hits[0].start() + 1,
                            span=chain_hits[0].group(),
                            message="Several readings may fit. Follow each through and try them together.",
                        )
                    )

            # Unhandled completion hole `…` / `...` (W205)
            # Skip `.... ....` opening double-take and `[[...]]`
            pause = re.search(r"(?:…|\.\.\.)\s*$", ln)
            if pause and not stripped.startswith("...."):
                if line_no not in continued_lines:
                    diags.append(
                        Diagnostic(
                            code="W205",
                            severity="warning",
                            phase="disambiguate",
                            line=line_no,
                            col=pause.start() + 1,
                            span=pause.group().rstrip(),
                            message="The line ends in a pause",
                            suggestion="Read both sides of the pause for what the writer left to the reader",
                        )
                    )
            elif re.search(r"(?:…|\.\.\.)\s+[A-Z]", ln) and not HOLE_HANDLER_RE.search(ln):
                hm = re.search(r"(?:…|\.\.\.)\s+[A-Z]", ln)
                if hm and not ln.lstrip().startswith("..."):
                    diags.append(
                        Diagnostic(
                            code="W205",
                            severity="warning",
                            phase="disambiguate",
                            line=line_no,
                            col=hm.start() + 1,
                            span=ln[max(0, hm.start() - 16) : min(len(ln), hm.end() + 16)],
                            message="Mid-sentence completion hole `…` pivots directly to a new sentence without a handler",
                            suggestion="Check whether you meant the reader to fill the hole before answering what follows",
                        )
                    )

            # Bare registered charm collision check (W204)
            for cname in charms:
                if cname in ("...", "…"):
                    continue
                cpat = _bare_charm_pattern(cname)
                for cm in cpat.finditer(scan[char_offset:char_offset + len(ln)]):
                    abs_pos = char_offset + cm.start()
                    if abs_pos < len(in_charm_or_mention) and in_charm_or_mention[abs_pos]:
                        continue
                    before = ln[: cm.start()]
                    after = ln[cm.end() :]
                    if PRIOR_USE_RE.search(before) or _names_command(before, after, cname, charms):
                        continue
                    # Clear command invocation patterns (`sleep on`, `use charm on`) -> bare charm call, never W204
                    is_explicit_call = bool(
                        re.match(r"^\s+on\b", after, re.IGNORECASE)
                        or re.search(r"\buse\s+$", before, re.IGNORECASE)
                    )
                    # Clear meta-discussion (`more about sleep`, `word love`) -> suggest quotes if strict
                    if not is_explicit_call and META_MENTION_BEFORE_RE.search(before):
                        diags.append(
                            Diagnostic(
                                code="W204",
                                severity="warning",
                                phase="disambiguate",
                                line=line_no,
                                col=cm.start() + 1,
                                span=cm.group(0),
                                message=f"Bare charm `{cname}` used in prose/mention position (not an invocation)",
                                suggestion=f'Wrap as `"{cm.group(0)}"` if you want an unambiguous mention instead of a bare charm call',
                            )
                        )
                    else:
                        bc = BareCharmMatch(
                            charm=cname,
                            surface=cm.group(0),
                            line=line_no,
                            col=cm.start() + 1,
                            channel=ch,
                            in_spoken_spell=False,
                        )
                        bare_charms.append(bc)
                        _attach_node(abs_pos, Node("bare_charm", bc.surface, bc.line, bc.col, channel=ch))

        char_offset += len(ln) + 1

    # Check truncated final sentence (E109 in tapped, W209 in voice)
    non_empty_lines = [
        (idx + 1, ln)
        for idx, ln in enumerate(lines)
        if ln.strip() and not fence_flags[idx] and not ln.lstrip().startswith(">")
    ]
    if non_empty_lines:
        last_no, last_ln = non_empty_lines[-1]
        tm = TRUNCATED_TAIL_RE.search(last_ln.rstrip())
        if tm:
            last_ch = _channel_at(last_no)
            if last_ch == "tapped":
                diags.append(
                    Diagnostic(
                        code="E109",
                        severity="error",
                        phase="syntax",
                        line=last_no,
                        col=tm.start() + 1,
                        span=tm.group(0),
                        message=f"Truncated clause ending on `{tm.group(0).strip()}` with no completing verb/object",
                        suggestion="Complete the trailing clause (or terminate with `…` if deliberately open)",
                    )
                )
            else:
                diags.append(
                    Diagnostic(
                        code="W209",
                        severity="warning",
                        phase="disambiguate",
                        line=last_no,
                        col=tm.start() + 1,
                        span=tm.group(0),
                        message=f"Voice-channel trail-off on `{tm.group(0).strip()}` — tolerated as dictation",
                        suggestion="Finish the trailing phrase if something was cut off",
                    )
                )

    for d in diags:
        d.channel = _channel_at(d.line)
        d.blocking = False

    # Sort diagnostics by line, col, severity (errors first)
    diags.sort(key=lambda d: (d.line, d.col, 0 if d.severity == "error" else 1, d.code))
    multiplane_matches.sort(key=lambda m: (m.line, m.col))
    bare_charms.sort(key=lambda b: (b.line, b.col))
    return LintResult(
        root=root,
        diagnostics=diags,
        channels=blocks,
        spoken_spells=spoken_spells,
        multiplane_matches=multiplane_matches,
        bare_charms=bare_charms,
        policy="soft-warn",
        blocking=False,
    )


def lint_utterance(
    raw_text: str,
    registered_charms: Optional[Sequence[str]] = None,
    channel: str = "auto",
) -> Tuple[Node, List[Diagnostic]]:
    """Backwards-compatible wrapper returning (AST root, diagnostics)."""
    res = analyze_utterance(raw_text, registered_charms=registered_charms, channel=channel)
    return res.root, res.diagnostics


def format_report(
    text: str,
    root: Node,
    diags: Sequence[Diagnostic],
    show_ast: bool = False,
    strict: bool = False,
) -> str:
    lines = strip_attached_metadata(text).splitlines()
    out: List[str] = []
    if show_ast:
        out.append("AST: " + root.to_sexp())
    errors = [d for d in diags if d.severity == "error"]
    warns = [d for d in diags if d.severity == "warning"]
    if not diags:
        out.append("OK: 0 syntax errors, 0 parse warnings (ready for Phase 3 Bind & Phase 4 Eval)")
        return "\n".join(out)
    mode = "STRICT" if strict else "SOFT-WARN (non-blocking)"
    suffix = "" if (strict and errors) else " — proceeding with best-effort parse"
    out.append(f"{mode}: {len(errors)} syntax error(s), {len(warns)} warning(s){suffix}")
    for d in diags:
        tag = "SYNTAX" if d.severity == "error" else "WARN  "
        ch_suffix = f" ({d.channel})" if d.channel == "voice" else ""
        out.append(f"  [{tag} {d.code}] L{d.line}:{d.col}{ch_suffix} — {d.message}")
        if 1 <= d.line <= len(lines):
            src = lines[d.line - 1]
            snippet, caret_col, caret_len = _clip_source_line(src, d.col, len(d.span))
            out.append(f"    | {snippet}")
            caret = " " * caret_col + "^" * caret_len
            out.append(f"    | {caret}")
        if d.suggestion:
            out.append(f"    = fix: {d.suggestion}")
    return "\n".join(out)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check Derek's command language for static syntax errors (E1xx) and parse warnings (W2xx)."
    )
    parser.add_argument("text", nargs="?", help="Utterance text to lint (reads stdin if omitted)")
    parser.add_argument("--ast", action="store_true", help="Print S-expression AST")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    parser.add_argument(
        "--channel",
        choices=["auto", "tapped", "voice"],
        default="auto",
        help="Input channel mode (default: auto-detect tapped vs voice blocks)",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit 1 on E1xx syntax errors (default: exit 0 soft-warn per [[warn]])",
    )
    parser.add_argument(
        "--charms-file",
        type=Path,
        default=DEFAULT_CHARMS_PATH,
        help="Path to charms.md symbol table",
    )
    parser.add_argument(
        "--lexicon-file",
        type=Path,
        default=DEFAULT_LEXICON_PATH,
        help="Path to spoken_lexicon.json multi-plane lexicon",
    )
    parser.add_argument(
        "--speak",
        choices=["natural", "expanded"],
        default=None,
        help="Render utterance for speech output (hear a spell v0.1: 'natural' or 'expanded')",
    )
    args = parser.parse_args(argv)
    raw = args.text if args.text is not None else sys.stdin.read()
    charms = load_registered_charms(args.charms_file)
    entries = load_spoken_lexicon(args.lexicon_file)
    res = analyze_utterance(raw, charms, channel=args.channel, lexicon=entries)
    spoken_text = render_for_speech(raw, mode=args.speak, lexicon=entries) if args.speak else None
    errors = [d for d in res.diagnostics if d.severity == "error"]
    blocking = bool(args.strict and errors)
    if args.json:
        payload = {
            "policy": "strict" if args.strict else res.policy,
            "blocking": blocking,
            "ast": res.root.to_sexp(),
            "channels": [asdict(c) for c in res.channels],
            "spoken_spells": [asdict(s) for s in res.spoken_spells],
            "multiplane_matches": [asdict(m) for m in res.multiplane_matches],
            "bare_charms": [asdict(b) for b in res.bare_charms],
            "errors": [asdict(d) for d in errors],
            "warnings": [asdict(d) for d in res.diagnostics if d.severity == "warning"],
        }
        if spoken_text is not None:
            payload["spoken_text"] = spoken_text
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    elif spoken_text is not None:
        print(spoken_text)
    else:
        print(format_report(raw, res.root, res.diagnostics, show_ast=args.ast, strict=args.strict))
    return 1 if blocking else 0


if __name__ == "__main__":
    raise SystemExit(main())
