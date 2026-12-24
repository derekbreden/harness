#!/usr/bin/env python3
"""v0.1 deterministic syntax & parse-ambiguity checker (Phases 1 & 2) for Derek's command language.

Reads registered bare charm names from memory/global/charms.md and distinguishes
static Syntax Errors (E1xx) and Parse/Lexical Warnings (W2xx) from Binding (B3xx)
and Runtime (R4xx) failures. Zero external dependencies.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

DEFAULT_CHARMS_PATH = (
    Path(__file__).resolve().parents[2] / "memory" / "global" / "charms.md"
)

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

# Prepositions / meta frames where a bare charm is clearly mentioned, not invoked.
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
        re.compile(r"\bEvery\s+aide\b", re.IGNORECASE),
        "'aide' vs 'aside' — likely typing slip (though 'aide' = helper also reads)",
    ),
    (
        re.compile(r"\b(?:agent|button|word|line|file|item|note)[’']s\s+(?:have|are|were|can|don[’']t|aren[’']t|seem|reach)\b", re.IGNORECASE),
        "possessive apostrophe before plural verb — check plural vs intentional possessive",
    ),
    (
        re.compile(r"\bget\s+remember\s+why\b", re.IGNORECASE),
        "'get remember why' vs 'git remember why' — deliberate double-chord or voice dictation",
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


@dataclass
class Node:
    kind: str
    text: str
    line: int
    col: int
    children: List["Node"] = field(default_factory=list)

    def to_sexp(self) -> str:
        if not self.children:
            return f"({self.kind} {json.dumps(self.text, ensure_ascii=False)})"
        inner = " ".join(c.to_sexp() for c in self.children)
        return f"({self.kind} {inner})"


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


def lint_utterance(
    raw_text: str,
    registered_charms: Optional[Sequence[str]] = None,
) -> Tuple[Node, List[Diagnostic]]:
    """Parse an utterance into a rough AST and collect static E1xx errors & W2xx warnings."""
    text = strip_attached_metadata(raw_text)
    charms = list(
        registered_charms if registered_charms is not None else load_registered_charms()
    )
    charms_lower = {c.lower(): c for c in charms}

    diags: List[Diagnostic] = []
    root = Node("utterance", text, 1, 1)

    lines = text.splitlines()
    fence_flags = _in_code_fence_lines(lines)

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
    scan = "".join(scan_chars)

    # ---- PASS 1: Strict LIFO paired-delimiter stack parser (E101, E102, E103, E104, E106) ----
    # Track explicit open frames: (opener, closer, kind, start_pos, node)
    stack: List[Tuple[str, str, str, int, Node]] = []
    closed_nodes: List[Tuple[int, int, Node]] = []

    i = 0
    n = len(scan)
    while i < n:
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
            node = Node("form_literal", lit, ln, col)
            if stack:
                stack[-1][4].children.append(node)
            else:
                root.children.append(node)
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

        # Check if current position closes the top of stack (for symmetric tokens like !!, ~~, ***, **)
        if stack and scan.startswith(stack[-1][1], i):
            opener, closer, kind, start_pos, node = stack.pop()
            inner = text[start_pos + len(opener) : i]
            node.text = inner
            end_pos = i + len(closer)
            if stack:
                stack[-1][4].children.append(node)
            else:
                root.children.append(node)
            closed_nodes.append((start_pos, end_pos, node))

            # Empty () check
            if kind == "paren" and inner.strip() == "":
                diags.append(
                    Diagnostic(
                        code="E103",
                        severity="error",
                        phase="syntax",
                        line=node.line,
                        col=node.col,
                        span="()",
                        message="Empty parenthetical `()` has no inner instruction",
                        suggestion="Supply a scoped aside or use `(())` when mentioning the syntax",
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
                if len(words_in_charm) > 4:
                    diags.append(
                        Diagnostic(
                            code="W203",
                            severity="warning",
                            phase="disambiguate",
                            line=node.line,
                            col=node.col,
                            span=text[start_pos:end_pos],
                            message=f"`[[...]]` wraps {len(words_in_charm)} words — looks like a parenthetical clause, not a charm key",
                            suggestion="Use `((...))` for a per-request instruction, or shorten the `[[charm]]` key to 1–3 words",
                        )
                    )
                elif inner.strip() in ("...", "…"):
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
                            suggestion=f"Use bare `{inner.strip()}` to call it, or include an amendment if intentionally updating its definition",
                        )
                    )

            # Double-paren attachment / trailing-space lint (W201)
            if kind == "double_paren":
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
                if stack:
                    stack[-1][4].children.append(node)
                else:
                    root.children.append(node)
                closed_nodes.append((start_pos, i + 1, node))
            else:
                ln, col = _line_col(text, i)
                stack.append(('"', '"', "quote", i, Node("mention", "", ln, col)))
            i += 1
            continue

        i += 1

    # Anything left on stack is an E101 Unclosed delimiter!
    for op, cl, kind, start_pos, node in stack:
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

    # ---- PASS 2: Line-level & clause-level operators (E105, E107, E108, E109, W201..W206) ----
    # Precompute bracketed/quoted character spans so we don't fire bare-charm warnings inside [[...]] or "..."
    in_charm_or_mention = [False] * len(text)
    for sp, ep, nd in closed_nodes:
        if nd.kind in ("charm", "mention", "smart_quote"):
            for k in range(sp, min(ep, len(text))):
                in_charm_or_mention[k] = True

    char_offset = 0
    for idx, ln in enumerate(lines):
        line_no = idx + 1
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

        # Broken auxiliary collisions (`could to`) -> E109
        for bm in BROKEN_AUX_RE.finditer(ln):
            diags.append(
                Diagnostic(
                    code="E109",
                    severity="error",
                    phase="syntax",
                    line=line_no,
                    col=bm.start() + 1,
                    span=bm.group(0),
                    message=f"Missing verb in `{bm.group(0)}` — broken auxiliary-to-infinitive sequence",
                    suggestion=f"Supply the missing verb (e.g. `{bm.group(0).split()[0]} use to`)",
                )
            )

        # Lexical / spelling ambiguities (W206)
        for pat, desc in LEXICAL_AMBIGUITY_PATTERNS:
            for lm in pat.finditer(ln):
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
        if not any(tok in ln for tok in ("((", "))", "[[", "]]", "(", ")", ":", ",", " - ", " — ")):
            chain_hits = CHAIN_LINK_RE.findall(ln)
            if len(chain_hits) >= 4 and len(ln.split()) >= 14:
                diags.append(
                    Diagnostic(
                        code="W202",
                        severity="warning",
                        phase="disambiguate",
                        line=line_no,
                        col=1,
                        span=ln[:72] + ("…" if len(ln) > 72 else ""),
                        message=f"Unparenthesized chain with {len(chain_hits)} nested verb/preposition links ({', '.join(chain_hits[:4])}) — multiple Lisp groupings compete",
                        suggestion="Add `((...))` or line breaks if you want one grouping locked",
                    )
                )

        # Unhandled completion hole `…` / `...` (W205)
        # Skip `.... ....` opening double-take and `[[...]]`
        if re.search(r"(?:…|\.\.\.)\s*$", stripped) and not stripped.startswith("...."):
            if not stripped.endswith("))") and not stripped.endswith("]]"):
                diags.append(
                    Diagnostic(
                        code="W205",
                        severity="warning",
                        phase="disambiguate",
                        line=line_no,
                        col=len(ln) - 1,
                        span=stripped[-24:],
                        message="Trailing completion hole `…` with no following fill-handler",
                        suggestion="Add an explicit handler (e.g. `… explain what you see`) or finish the clause",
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
            cpat = re.compile(rf"\b{re.escape(cname)}\b", re.IGNORECASE)
            for cm in cpat.finditer(ln):
                abs_pos = char_offset + cm.start()
                if abs_pos < len(in_charm_or_mention) and in_charm_or_mention[abs_pos]:
                    continue
                before = ln[: cm.start()]
                after = ln[cm.end() :]
                # Clear command invocation patterns (`sleep on`, `use charm on`) -> not a collision
                if re.match(r"^\s+on\b", after, re.IGNORECASE):
                    continue
                if re.search(r"\buse\s+$", before, re.IGNORECASE):
                    continue
                # Clear meta-discussion (`more about sleep`, `word love`) -> suggest quotes if strict
                if META_MENTION_BEFORE_RE.search(before):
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

        char_offset += len(ln) + 1

    # Check truncated final sentence (E109)
    non_empty_lines = [
        (idx + 1, ln)
        for idx, ln in enumerate(lines)
        if ln.strip() and not fence_flags[idx] and not ln.lstrip().startswith(">")
    ]
    if non_empty_lines:
        last_no, last_ln = non_empty_lines[-1]
        tm = TRUNCATED_TAIL_RE.search(last_ln.rstrip())
        if tm:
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

    # Sort diagnostics by line, col, severity (errors first)
    diags.sort(key=lambda d: (d.line, d.col, 0 if d.severity == "error" else 1, d.code))
    return root, diags


def format_report(text: str, root: Node, diags: Sequence[Diagnostic], show_ast: bool = False) -> str:
    lines = strip_attached_metadata(text).splitlines()
    out: List[str] = []
    if show_ast:
        out.append("AST: " + root.to_sexp())
    errors = [d for d in diags if d.severity == "error"]
    warns = [d for d in diags if d.severity == "warning"]
    if not diags:
        out.append("OK: 0 syntax errors, 0 parse warnings (ready for Phase 3 Bind & Phase 4 Eval)")
        return "\n".join(out)
    out.append(f"RESULT: {len(errors)} syntax error(s), {len(warns)} parse warning(s)")
    for d in diags:
        tag = "ERROR" if d.severity == "error" else "WARN "
        out.append(f"  [{tag} {d.code}] L{d.line}:{d.col} — {d.message}")
        if 1 <= d.line <= len(lines):
            src = lines[d.line - 1]
            out.append(f"    | {src}")
            caret = " " * max(0, d.col - 1) + "^" * max(1, min(len(d.span), len(src) - d.col + 1))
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
        "--charms-file",
        type=Path,
        default=DEFAULT_CHARMS_PATH,
        help="Path to charms.md symbol table",
    )
    args = parser.parse_args(argv)
    raw = args.text if args.text is not None else sys.stdin.read()
    charms = load_registered_charms(args.charms_file)
    root, diags = lint_utterance(raw, charms)
    if args.json:
        print(
            json.dumps(
                {
                    "ast": root.to_sexp(),
                    "errors": [asdict(d) for d in diags if d.severity == "error"],
                    "warnings": [asdict(d) for d in diags if d.severity == "warning"],
                },
                indent=2,
                ensure_ascii=False,
            )
        )
    else:
        print(format_report(raw, root, diags, show_ast=args.ast))
    return 1 if any(d.severity == "error" for d in diags) else 0


if __name__ == "__main__":
    raise SystemExit(main())
