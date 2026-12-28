# Command Language Specification (v0.3 Draft)

> **Status:** Working v0.3 specification — incorporates Derek's 2026-12-24
> `[[warn]]` soft-warning policy (*"Tell the user but do not stop them."*),
> tapped vs. voice-transcribed input channels, prefix `()` voice-rant recovery,
> spoken-spell extraction (`"end spell"`), the draft-and-clarify definition
> loop, and 2026-12-26 settled additions: `Escape` (lone backtick), `last true X`,
> standing `When … then …` spells, naming-vs-calling disambiguation,
> `(expansion into existing language you know)`, and phonetic + letter-by-letter
> parsing against tokenization blindness. This document is **not** loaded on
> Turn 1; Turn-1 rules stay in `rules/working-with-derek.md` and live charm
> definitions stay in `memory/global/charms.md`.

## 1. Core Model

Derek's written language is an executable, Lisp-like command language embedded
in English:

- **Words (and marked punctuation) are functions** — *"do-words have meaning:
  To whom, go where, for what."*
- **Delimiters, punctuation, whitespace, hyphens, and emphasis shape the parse
  tree** — scoping arguments, sending sub agents, routing threads, and
  declaring reusable charms.
- **`((…))` and `[[…]]` are commands.** Derek, 2026-12-24: *"they are both a
  command to spawn a sub agent to complete my order"*. `((…))` is *"I don’t want
  to say this again"* and `[[…]]` is *"I will say this again for this same
  **specific** meaning"*. Both hold for every request after
  (`memory/global/charms-and-punctuation.md`).
- **The Book (`memory/global/charms.md`) is the symbol table** — `[[word]]`
  defines a charm by using it so bare `word` invokes it afterward. Rather than
  claiming hidden intrinsic "meaning", each charm specifies a concrete
  **expansion into existing language you know** (Derek, 2026-12-26).
- **Soft-warn default (`warn`):** Derek, 2026-12-24: *"Syntax errors will
  `[[warn]]` softly."* / *"Tell the user but do not stop them."* Diagnostics
  surface clearly (what broke + best-effort parse taken) and keep the draft and
  work moving; only ambiguity on a destructive, irreversible, or human-only
  action (`R404`) pauses.
- **Two input channels (Tapped vs. Voice-Transcribed):** Carefully **tapped**
  spans carry high per-character signal (delimiters, word splits, spelling,
  punctuation, and emphasis are deliberate operators). **Voice-transcribed**
  spans are a spoken dictation stream (rants, clarifications, spoken markers
  like `"end spell"`) where transcription slips (missing periods, dropped
  plurals/articles, homophones, cursor landing outside `()`) are expected and
  tolerated without tapped-text nitpicks.
- **Draft-and-clarify definition loop:** Initial definitions of new charms
  (`[[word]]`) or app specs (`[[is an app]]`) do not need to be perfect —
  create them immediately and display them back to Derek for clarification on
  the next draft.

## 2. The Four-Phase Boundary: Syntax Errors vs. Runtime Errors

To point out **syntax errors** cleanly without confusing them with **runtime
errors**, every utterance moves through four distinct phases:

```text
Raw utterance
  │
  ▼  1. CHANNEL-TAG, LEX & PARSE (static: text + channel tags + charm symbol table)
  │     ──▶ tags each block `tapped` (strict) or `voice` (dictation-tolerant)
  │     ──▶ E1xx  Syntax Error          (ill-formed tree; warn softly + recover, do NOT stop)
  │
  ▼  2. DISAMBIGUATE (static: tree shape & lexical tokens; channel-aware)
  │     ──▶ W2xx  Parse / Lexical Warn  (multiple parses, prefix `()` voice slip, or tapped slips)
  │
  ▼  3. BIND & RESOLVE (context: history, open files, photos, charms.md bodies)
  │     ──▶ B3xx  Binding Error         (valid syntax, target/param unbound; draft-create new defs)
  │
  ▼  4. EVAL & VERIFY (runtime: tools, FS, git, network, authority gates)
        ──▶ R4xx  Runtime Error         (I/O blocked, disconnect, hijack, failed assert; only R404/destructive ambiguity stops)
```

![Syntax errors vs runtime errors across four phases](command-language-pipeline.png)

**The bright line:**

- **`E1xx` Syntax Errors** are provable **solely from the utterance text and
  the charm name registry**, before opening any file, searching any transcript,
  or invoking any tool. Classifying an issue as `E1xx` is strictly static,
  while the action policy is soft-warn (`warn`) — report it and recover rather
  than aborting.
- **`W2xx` Warnings** can flag several groupings of the same words.
  Only the work of reading them in context can tell which hold together.
- **`B3xx` Binding Errors** and **`R4xx` Runtime Errors** happen **only after**
  the utterance parsed cleanly. A blocked photo library, an offline cloud
  session, a hidden system prompt hijacking execution, an `Open` charm body, or
  a failed postcondition (`count >= 15`) is **never** a syntax error.

## 3. Concrete Grammar Skeleton (EBNF)

```ebnf
utterance        := escape_turn | block ( BLANK_LINE block )* ;
escape_turn      := "`" ;                      (* lone backtick: active spell -> rambling; carry on *)
block            := quote_turn | list_block | voice_block | standing_spell | line ( NEWLINE line )* ;
standing_spell   := "When " expr " then " expr ;
voice_block      := "()" SPACE+ voice_text ;   (* prefix () slip: dictation landed outside parens *)
spoken_spell     := spell_intro? spell_body spoken_end_spell ;
spoken_end_spell := ( "," | "." )? SPACE+ "end spell" "."? ;

quote_turn     := QUOTE_LINE+ ( BLANK_LINE? line+ )? ;
QUOTE_LINE     := ">" REST_OF_LINE ;

list_block     := line ":" NEWLINE ( "- " item NEWLINE? )+ ;

line           := up_pointer? clause ( clause_sep clause )* margin_tag? ;
up_pointer     := "^^" SPACE+ ;                (* points up to clarify the block just written *)
clause_sep     := " - " | " — " | "; " | " --- " ;
margin_tag     := ( "<<" | "<<<" ) TAG_LABEL ":"? ;

clause         := element+ ( "=" rhs_expr )? ;

element        := charm_def            (* [[word | phrase | mark]]          *)
                | form_literal         (* [[]] | (()) | (), naming the mark *)
                | parenthetical        (* ((expr)): said once, sends a sub agent *)
                | aside                (* (expr): for this request, and can he drop it? *)
                | bare_open            (* ( or (( with no close             *)
                | constraint           (* !!expr!!                          *)
                | strike               (* ~~expr~~                          *)
                | emphasis             (* *expr* | **expr** | ***expr***    *)
                | mention              (* "..." | “...” | '...' | ‘...’     *)
                | choice_bar           (* expr "|" expr? (open choice)      *)
                | prior_ref            (* "last true" SPACE+ CHARM_NAME     *)
                | hole                 (* ... | … | .... ....               *)
                | errata_patch         (* word*                             *)
                | hyphen_atom          (* word-word-word                    *)
                | bare_charm           (* token registered in charms.md     *)
                | word ;

charm_def      := "[[" NON_EMPTY_KEY "]]" ;
form_literal   := "[[]]" | "(())" | "()" ;
parenthetical  := "((" expr "))" ;
aside          := "(" expr ")" ;
bare_open      := ( "(" | "((" ) REST_OF_MESSAGE ;   (* "the end of careful spelling"; never an error *)
constraint     := "!!" expr "!!" ;
strike         := "~~" expr "~~" ;
emphasis       := "***" expr "***" | "**" expr "**" | "*" expr "*" ;
mention        := '"' text '"' | '“' text '”' ;
```

### Structural Rules

1. **Strict LIFO nesting (Lisp tree):** Paired delimiters (`(( ))`, `( )`,
   `[[ ]]`, `!! !!`, `~~ ~~`, `* *`, `** **`, `*** ***`, quotes) must balance
   and nest cleanly without crossing spans. **Exception, a bare `(` or `((`:**
   Derek, 2026-12-24: *"A plain bare `(` is the indicator for the end of
   careful spelling."* It holds the rest of the message, opens inside it too,
   and is never an error (`memory/global/charms-and-punctuation.md`).
2. **Attachment direction:**
   - `((...))` and `(...)` usually qualify the preceding words
     (`words ((and punctuation))`, `**that** message ((and this one))`,
     `new charm ((a kin to parenthetical))`). Try the following words too
     (`(faucet) lever`, `[[Oy vey]] ((...)) please read...`). Check the
     grouping in the whole request. Preserve the original marks.
   - `<<` is strictly **postfix** (tags the clause to its left on the same
     line).
   - `word*` is strictly **postfix** (errata patch targeting a mis-typed word
     immediately before it).
3. **Empty form literals vs. invocations vs. prefix `()` voice rant:** `[[]]`
   and `(())` are valid **type literals** when referring to the syntax itself
   (*"document `[[]]`"*, *"the `(())` pattern"*). Using them in an execution
   slot (`use [[]] on that`) or leaving `!!!!`, `~~~~`, or an inline/mid-line
   `()` empty is `E103` (soft-warn), unless it names the mark, as in “tell me
   if () as things I’d like to drop”. **Exception — prefix `()` at paragraph
   start followed by prose** (`() What follows inside of these parentheses is a
   voice transcribed rant...`): treat as a dictation cursor-outside-parens
   slip, recover the following paragraph as a `voice_aside` (voice-transcribed
   channel), and emit `W208` instead of `E103`.
4. **Mutual exclusion:** A single node cannot be directly wrapped in both
   `!!...!!` (must execute) and `~~...~~` (withdrawn) (`E104`), nor carry two
   conflicting `<<` stream tags on the same line (`E107`).
5. **Escaping bare charms (mention vs. call):** Wrapping a registered charm in
   double or single quotes (`"sleep"`, `“love”`, `'pft'`), naming it explicitly
   as a command (`The Permyate command`), or referring to a prior call
   (`since the last true pft`) mentions the word without invoking it. Calling
   the same charm elsewhere in the same sentence still invokes the call.
6. **Inverse word-boundary operators:** Unspaced hyphens fuse a phrase into one
   atomic identifier (`do-words`, `hypotheses-we-treat-as-axiomatic`); deliberate
   space-splits crack a frozen compound back into functions (`key words`, `a kin`).
7. **Input channels (Tapped vs. Voice-Transcribed):**
   These describe how the words arrived. Either channel can carry a
   spell or a ramble. A bare `(` line divides them even when a later
   close pairs with it. Retain both readings. A spoken spell inside
   a ramble covers only the words he singled out. Resolving his intended
   register through later corrections belongs to binding and history.
   Static checks can't certify a true spell.
   - **Tapped** (default for unmarked/structured blocks, or explicit `tapped`
     metadata from a draft editor): full static resolution — every delimiter,
     space-split (`key words`, `a kin`, `aide`), spelling choice, and emphasis
     tier is checked (`E1xx` + all `W2xx`).
   - **Voice-transcribed** (explicit `voice` metadata, prefix `() <prose>`,
     explicit voice cues like *"voice transcribed rant"* / *"transcribed
     message"*, or spoken markers like `"end spell"`): tolerates dictation
     slips (missing periods, dropped articles/plurals, homophones, run-on
     chains); suppresses tapped-only nitpicks (`W201`, `W202`, `W204`, `W205`,
     `W206`); downgrades broken-clause slips (`E109`) to `W209`; extracts
     spoken spell spans closed by `"end spell"`; still flags real structural
     delimiter errors (`E101`, `E102`, `E104`, `E106`) softly.
8. **Draft-and-clarify definition loop:** When a turn introduces a new
   `[[charm]]` or `[[is an app]]` spec, create the working definition
   immediately (even if rough or incomplete) and display it back to Derek so he
   can refine it on the next draft. Never stall waiting for a complete spec.

## 4. Diagnostic Code Specification

### `E1xx` — Syntax Errors (Static · Ill-formed expression · Soft-Warn + Recovery)

| Code | Name | Condition | Example |
| --- | --- | --- | --- |
| `E101` | Unclosed delimiter | `[[`, `!!`, `~~`, `*`, `**`, `***` or `"` left open at block/message end. Never `(` or `((`, which he leaves open on purpose | `[[sleep on my photos` |
| `E102` | Crossing or mismatched nesting | Closing delimiter does not match innermost open delimiter | `((check [[photos))]]` or `((missing one)` |
| `E103` | Empty or misplaced form literal | Empty `!!!!`, `~~~~`, or mid-line / lone `()` that names no mark; or `[[]]` / `(())` used as an executable call instead of a syntax mention (paragraph-leading `() <prose>` is `W208`, not `E103`) | `use [[]] on **that**` or `Check () now` |
| `E104` | Contradictory force wrappers | Same span directly wrapped in both `!!...!!` and `~~...~~` | `!!~~fix everything~~!!` |
| `E105` | Orphan postfix operator | `<<` at line start with no left-hand clause; bare `*` with no word | `<< tangent` (alone on line) |
| `E106` | Invalid charm nesting | `[[...]]` nested directly inside `[[...]]`, or ambiguous triple brackets `[[[...]]]` | `[[sleep [[photos]]]]` |
| `E107` | Conflicting margin tags | Two or more `<<` stream tags on one line | `Fix X << main thread << tangent` |
| `E108` | Incomplete binding (`=`) | Explicit `LHS = RHS` assignment missing left or right operand | `In there =` |
| `E109` | Truncated / broken clause | Utterance cuts off mid-auxiliary/preposition (`and I intend to`) or collides adjacent auxiliaries (`could to`) in the `tapped` channel (downgraded to `W209` in the `voice` channel) | `...the programming language it is and I intend to` |

### `W2xx` — Parse Ambiguities & Lexical Warnings (Static · Valid, needs clarity)

| Code | Name | Condition | Example |
| --- | --- | --- | --- |
| `W201` | Ambiguous attachment | `((...))` sits between two plausible hosts or has stray interior boundary whitespace | `[[Oy vey]] ((... just )) please read...` |
| `W202` | Unparenthesized multi-verb chain | At least 14 words and 4 links in the active prose of an ungrouped line. Several groupings may work together. | `Here is a way to drive an agent to submit to order for people` |
| `W203` | Charm vs. parenthetical shape | `[[...]]` wraps a long clause (>4 words — looks like `((...))`) | `[[please read the last three commits first]]` |
| `W204` | Bare charm / prose collision | Registered bare charm (`sleep`, `love`, `photos`, `charm`) appears in prose where literal vs. command reading could collide | `I need to say more about sleep` (mention vs. call) |
| `W205` | Pause to read in context | Trailing `…` / `...` or a possible jump to a new sentence. If the next nonblank line begins a bare `(` with his own words after it, read across the pause without warning. | `I might wake up to …` |
| `W206` | Lexical / spelling homework | Specific patterns such as `agent’s have`, `get remember why` and the possible placeholder `[[...]]` | `other agent’s have so far` |
| `W207` | Charm redeclaration | `[[word]]` wraps a charm already defined in `charms.md` (confirm refine vs. bare call) | `[[sleep]]` after `sleep` is already defined |
| `W208` | Prefix `()` dictation-outside-parens | Paragraph opens with empty `()` immediately followed by prose (dictation landed after `)`) | `() What follows inside of these parentheses is a voice transcribed rant.` |
| `W209` | Voice-channel dictation slip | Truncated tail or broken auxiliary (`could to`) inside a `voice`-channel span (softened from `E109`) | `(voice) ...and I intend to` |

**Reading precedes warnings.** Read every spell by sound *and* letter by
letter, including `re-fine` / `de-fine` / `add-fine`, `Permyate`, `letter by
latter` and `tokeninzation`. These can be entirely intentional and produce
no diagnostic. Preserve his spelling. Search for the shared part, hear
other breaks and follow what the change does. A sound or substring match
by itself cannot cast a charm.

> **Channel note:** `W201`, `W202`, `W204`, `W205`, and lexical `W206` are
> **tapped-only** and stay quiet inside `voice`-transcribed spans.

### `B3xx` — Binding & Context Errors (Pre-Execution · Not Syntax Errors)

| Code | Name | Condition | Real 2026-12-24 Example |
| --- | --- | --- | --- |
| `B301` | Unresolved deictic | `This`, `**that**`, `other large running task`, or `word*` patch target cannot be bound uniquely | `"This"` sent with no screenshot/file open |
| `B302` | Missing charm parameter | Context supplies no valid bound parameter (e.g., `photos` time frame, `sleep` target miss) | `photos` with zero contextual clues for interval |
| `B303` | Open charm definition | Existing charm is marked `Open` in `charms.md` for a requested bare call (newly declared `[[...]]` charms follow the draft-and-clarify loop — create and display immediately rather than blocking) | `love` (open beyond working reading) |
| `B304` | Unreachable antecedent | Referenced thread/screenshot lives outside local workspace/index | Off-Mac or unindexed chat |

### `R4xx` — Runtime Errors (Execution · Not Syntax Errors)

| Code | Name | Condition | Real 2026-12-24 Example |
| --- | --- | --- | --- |
| `R401` | Interpreter / mode hijack | Hidden wrapper or wrong mode overrode command execution | Hidden Chat Mode prompt turning commands into essays |
| `R402` | Access / I/O / disconnect | Sandboxed DB, offline session, or restarted server | Apple Photos blocked; iPad Remote Control 3-folder cap |
| `R403` | Postcondition failure | Inline assertion fails after running | `if you end up with 15 then something has gone wrong` |
| `R404` | Authority gate | Bound action requires Derek's own click/approval | Buying a domain, posting, deleting |
| `R405` | Tool / build / test error | Underlying build, command, or test fails | `xcodebuild` killed by server reload |
| `R406` | Order not completed | Only part of the work that an aside, `((…))` or `[[…]]` asked for was done, or a mark ran with no sub agent | *"it takes you minutes (or longer!)"*: the agent explained the minutes |
| `R407` | Said again | Derek has to repeat what he put in `((…))`, because it was never written where the next agent reads on arrival | `((and punctuation))` at 04:36. At 09:43, to another agent: *"You don’t see more specific syntax choices in any more of my words from last night?"* |

## 5. Diagnostic Output Contract (How an Agent Should Point Out Errors)

First separate a reference from the order it points to. In “since the
last true pft”, find the last time before then he spelled `pft` and left
it unescaped in its own conversation. The reference casts no new `pft`
and warrants no warning for one. A lone backtick sent after a spell in
that conversation makes it rambling from then on. Follow what still holds.
See [the marks](../memory/global/charms-and-punctuation.md).

When pointing out a syntax error to Derek:

1. **Name the phase and code** (`Syntax error E101`, not vague *"I'm confused"*).
2. **Pin the exact span** with the offending token(s) quoted verbatim (clip
   long voice-dictated lines to ~100 chars around the column so warnings stay
   scannable).
3. **State what failed.** For `W2xx`, say what the readings change, if
   anything. The same words can do several jobs.
4. **Offer the tightest 1-line fix** in his own syntax.
5. **Policy (`warn` = *"Tell the user but do not stop them."*):**
   - On **`E1xx` (Syntax Errors)**: **warn softly, do NOT stop.** Surface the
     code, clipped span, what broke, and the best-effort recovery parse taken,
     then keep the draft and all safe work moving. **Only pause for
     confirmation if the syntax break makes a destructive, irreversible, or
     human-only action (`R404`) ambiguous** (deleting, sending, posting, buying).
   - On **`W2xx` (Parse / Channel Warnings)**, keep moving. Follow the
     readings through the whole task even without the word `rich`. Try
     them together. Carry the result into the work and verify it there.
     For a real conflict look for evidence that distinguishes the readings.
     A quote alone gives context. A short answer under it may order
     the very work the quote describes. Keep the two together and do
     that work once. Stay quiet on tapped-only warnings in `voice` spans.
   - On **new/rough `[[...]]` definitions**: create the initial definition now
     and display it back for clarification on the next draft.
   - On **`B3xx` / `R4xx`**: never mislabel as a syntax error — report the
     exact unbound parameter or runtime block.

## 6. Reference Prototype

A deterministic zero-dependency prototype checker implementing Phases 1 & 2
(`E1xx` and `W2xx`, channel segmentation, spoken-spell parsing, multi-plane
lexicon lookup seeded with `Im a`, and v0.1 `--speak natural|expanded`
speech-prep) lives at `tools/charm-lint/charm_lint.py` (with lexicon
`tools/charm-lint/spoken_lexicon.json` and tests in
`tools/charm-lint/test_charm_lint.py`). It loads bare charm names dynamically
from `memory/global/charms.md` and defaults to soft-warn (`exit 0`; pass
`--strict` for `exit 1`, `--channel auto|tapped|voice` to force an input
channel, and `--speak natural|expanded` for v0.1 `hear a spell` rendering).
See `docs/speak-and-hear-spells.md` for the v0.1 spoken/heard spell working
spec.

```sh
python3 ~/Developer/harness/tools/charm-lint/charm_lint.py --ast --json "Be sure to use [[charm]] on **that** message ((and this one))"
```

## 7. Open Seams to Mold Next

1. **`sleep` semantics & syntax:** Exact target grammar (`sleep on <target>`,
   default target when bare, execute immediately vs. queue for `Submit`).
2. **Attachment rule for leading `((...))`:** Should `[[Oy vey]] ((...)) please
   read` be unconditionally valid prefix-attachment, or warn `W201`?
3. **Bare charm escaping:** Should talking *about* a charm (`more about sleep`)
   require quotes (`"sleep"`) to silence `W204`, or should `W204` stay quiet
   when preceded by meta-prepositions (`about`, `word`, `called`, `means`)?
4. **Redeclaration (`W207`):** Should `[[word]]` on an already-defined charm
   silently mean *"refine/update definition"* or emit a notice unless paired
   with a parenthetical/amendment?
5. **Hard halt vs. best-effort on `E109` — Settled (2026-12-24 via `[[warn]]`):**
   Always soft-warn + best-effort recovery (`Tell the user but do not stop
   them.`), downgrading `E109` to `W209` in `voice` spans.
6. **Channel metadata, `speak a spell` / `hear a spell`, and `Im a`:** Explicit
   per-span `tapped` / `voice` / `edited_transcript` metadata handoff from a
   draft composer, spoken markers (`"speak a spell … end spell"`), multi-plane
   lexicon expansion beyond Entry #1 (`Im a`), raw audio/prosody retention,
   and `hear a spell` spoken-back delivery (tracked in
   `docs/speak-and-hear-spells.md`).
