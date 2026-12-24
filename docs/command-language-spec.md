# Command Language Specification (v0.1 Draft)

> **Status:** Working v0.1 skeleton — built so Derek can test real syntax
> diagnostics and mold remaining definitions (including `sleep`) onto a
> concrete structure. This document is **not** loaded on Turn 1; Turn-1 rules
> stay in `rules/working-with-derek.md` and live charm definitions stay in
> `memory/global/charms.md`.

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
  defines a charm by using it so bare `word` invokes it afterward.

## 2. The Four-Phase Boundary: Syntax Errors vs. Runtime Errors

To point out **syntax errors** cleanly without confusing them with **runtime
errors**, every utterance moves through four distinct phases:

```text
Raw utterance
  │
  ▼  1. LEX & PARSE (static: text + charm symbol table only)
  │     ──▶ E1xx  Syntax Error          (ill-formed tree; halt or flag before tools)
  │
  ▼  2. DISAMBIGUATE (static: tree shape & lexical tokens)
  │     ──▶ W2xx  Parse / Lexical Warn  (valid tree, competing parses or likely slip)
  │
  ▼  3. BIND & RESOLVE (context: history, open files, photos, charms.md bodies)
  │     ──▶ B3xx  Binding Error         (valid syntax, target/param/definition unbound)
  │
  ▼  4. EVAL & VERIFY (runtime: tools, FS, git, network, authority gates)
        ──▶ R4xx  Runtime Error         (I/O blocked, disconnect, hijack, failed assert)
```

![Syntax errors vs runtime errors across four phases](command-language-pipeline.png)

**The bright line:**

- **`E1xx` Syntax Errors** are provable **solely from the utterance text and
  the charm name registry**, before opening any file, searching any transcript,
  or invoking any tool.
- **`W2xx` Warnings** are also static, surfacing competing parse trees or
  probable typos without pretending certainty.
- **`B3xx` Binding Errors** and **`R4xx` Runtime Errors** happen **only after**
  the utterance parsed cleanly. A blocked photo library, an offline cloud
  session, a hidden system prompt hijacking execution, an `Open` charm body, or
  a failed postcondition (`count >= 15`) is **never** a syntax error.

## 3. Concrete Grammar Skeleton (EBNF)

```ebnf
utterance      := block ( BLANK_LINE block )* ;
block          := quote_turn | list_block | line ( NEWLINE line )* ;

quote_turn     := QUOTE_LINE+ ( BLANK_LINE? line+ )? ;
QUOTE_LINE     := ">" REST_OF_LINE ;

list_block     := line ":" NEWLINE ( "- " item NEWLINE? )+ ;

line           := clause ( clause_sep clause )* margin_tag? ;
clause_sep     := " - " | " — " | "; " ;
margin_tag     := "<<" TAG_LABEL ":"? ;

clause         := element+ ( "=" rhs_expr )? ;

element        := charm_def            (* [[word | phrase | mark]]          *)
                | form_literal         (* [[]] | (())                       *)
                | parenthetical        (* ((expr)): said once, sends a sub agent *)
                | aside                (* (expr): for this request          *)
                | constraint           (* !!expr!!                          *)
                | strike               (* ~~expr~~                          *)
                | emphasis             (* *expr* | **expr** | ***expr***    *)
                | mention              (* "..." | “...”                     *)
                | hole                 (* ... | … | .... ....               *)
                | errata_patch         (* word*                             *)
                | hyphen_atom          (* word-word-word                    *)
                | bare_charm           (* token registered in charms.md     *)
                | word ;

charm_def      := "[[" NON_EMPTY_KEY "]]" ;
form_literal   := "[[]]" | "(())" ;
parenthetical  := "((" expr "))" ;
aside          := "(" expr ")" ;
constraint     := "!!" expr "!!" ;
strike         := "~~" expr "~~" ;
emphasis       := "***" expr "***" | "**" expr "**" | "*" expr "*" ;
mention        := '"' text '"' | '“' text '”' ;
```

### Structural Rules

1. **Strict LIFO nesting (Lisp tree):** Paired delimiters (`(( ))`, `( )`,
   `[[ ]]`, `!! !!`, `~~ ~~`, `* *`, `** **`, `*** ***`, quotes) must balance
   and nest cleanly without crossing spans.
2. **Attachment direction:**
   - `((...))` and `(...)` attach **left (postfix)** to the immediately
     preceding constituent (`words ((and punctuation))`, `**that** message
     ((and this one))`, `new charm ((a kin to parenthetical))`), or **right
     (prefix)** only when opening a clause after a leading pragma (`[[Oy vey]]
     ((...)) please read...`).
   - `<<` is strictly **postfix** (tags the clause to its left on the same
     line).
   - `word*` is strictly **postfix** (errata patch targeting a mis-typed word
     immediately before it).
3. **Empty form literals vs. invocations:** `[[]]` and `(())` are valid **type
   literals** when referring to the syntax itself (*"document `[[]]`"*, *"the
   `(())` pattern"*). Using them in an execution slot (e.g., `use [[]] on that`)
   or leaving `!!!!` / `~~~~` / `()` empty is a syntax error (`E103`).
4. **Mutual exclusion:** A single node cannot be directly wrapped in both
   `!!...!!` (must execute) and `~~...~~` (withdrawn) (`E104`), nor carry two
   conflicting `<<` stream tags on the same line (`E107`).
5. **Escaping bare charms:** Wrapping a registered charm in quotes (`"sleep"`,
   `“love”`) mentions the word without invoking it.
6. **Inverse word-boundary operators:** Unspaced hyphens fuse a phrase into one
   atomic identifier (`do-words`, `hypotheses-we-treat-as-axiomatic`); deliberate
   space-splits crack a frozen compound back into functions (`key words`, `a kin`).

## 4. Diagnostic Code Specification

### `E1xx` — Syntax Errors (Static · Ill-formed expression)

| Code | Name | Condition | Example |
| --- | --- | --- | --- |
| `E101` | Unclosed delimiter | Any paired delimiter (`((`, `[[`, `!!`, `~~`, `(`, `*`, `**`, `***`, `"`) left open at block/message end | `((read deeply into this` |
| `E102` | Crossing or mismatched nesting | Closing delimiter does not match innermost open delimiter | `((check [[photos))]]` or `((missing one)` |
| `E103` | Empty or misplaced form literal | Empty `!!!!`, `~~~~`, `()`; or `[[]]` / `(())` used as an executable call instead of a syntax mention | `use [[]] on **that**` or `!!!!` |
| `E104` | Contradictory force wrappers | Same span directly wrapped in both `!!...!!` and `~~...~~` | `!!~~fix everything~~!!` |
| `E105` | Orphan postfix operator | `<<` at line start with no left-hand clause; bare `*` with no word | `<< tangent` (alone on line) |
| `E106` | Invalid charm nesting | `[[...]]` nested directly inside `[[...]]`, or ambiguous triple brackets `[[[...]]]` | `[[sleep [[photos]]]]` |
| `E107` | Conflicting margin tags | Two or more `<<` stream tags on one line | `Fix X << main thread << tangent` |
| `E108` | Incomplete binding (`=`) | Explicit `LHS = RHS` assignment missing left or right operand | `In there =` |
| `E109` | Truncated / broken clause | Utterance cuts off mid-auxiliary/preposition (`and I intend to`) or collides adjacent auxiliaries (`could to`) | `...the programming language it is and I intend to` |

### `W2xx` — Parse Ambiguities & Lexical Warnings (Static · Valid, needs clarity)

| Code | Name | Condition | Example |
| --- | --- | --- | --- |
| `W201` | Ambiguous attachment | `((...))` sits between two plausible hosts or has stray interior boundary whitespace | `[[Oy vey]] ((... just )) please read...` |
| `W202` | Unparenthesized multi-verb chain | Long zero-punctuation chain of 3+ verb/preposition links with competing Lisp groupings | `drive an agent to submit to order for ... to publish ...` |
| `W203` | Charm vs. parenthetical shape | `[[...]]` wraps a long clause (>4 words — looks like `((...))`) | `[[please read the last three commits first]]` |
| `W204` | Bare charm / prose collision | Registered bare charm (`sleep`, `love`, `photos`, `charm`) appears in prose where literal vs. command reading could collide | `I need to say more about sleep` (mention vs. call) |
| `W205` | Unhandled completion hole (`…`) | Trailing `…` / `...` with no following handler clause in an imperative turn | `I might wake up to …` |
| `W206` | Lexical / spelling ambiguity | Probable typo vs. deliberate wordplay (`agent’s have`, `get`/`git`), or `[[...]]` placeholder vs. ellipsis charm | `other agent’s have so far` |
| `W207` | Charm redeclaration | `[[word]]` wraps a charm already defined in `charms.md` (confirm refine vs. bare call) | `[[sleep]]` after `sleep` is already defined |

### `B3xx` — Binding & Context Errors (Pre-Execution · Not Syntax Errors)

| Code | Name | Condition | Real 2026-12-24 Example |
| --- | --- | --- | --- |
| `B301` | Unresolved deictic | `This`, `**that**`, `other large running task`, or `word*` patch target cannot be bound uniquely | `"This"` sent with no screenshot/file open |
| `B302` | Missing charm parameter | Context supplies no valid bound parameter (e.g., `photos` time frame, `sleep` target miss) | `photos` with zero contextual clues for interval |
| `B303` | Open charm definition | Charm is registered in `charms.md` as `Open` for the requested action | `love` (open beyond working reading) |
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

When pointing out a syntax error to Derek:

1. **Name the phase and code** (`Syntax error E101`, not vague *"I'm confused"*).
2. **Pin the exact span** with the offending token(s) quoted verbatim.
3. **State what parse failed** (and, for `W2xx`, the 2 competing Lisp groupings).
4. **Offer the tightest 1-line fix** in his own syntax.
5. **Policy:**
   - On **`E1xx`**: flag immediately before running tools (or halt the broken
     clause while running any cleanly separated, unambiguous clauses if safe).
   - On **`W2xx`**: state the parse taken in one line and proceed (never stall
     a whole turn on a minor warning unless ambiguity changes destructive work).
   - On **`B3xx` / `R4xx`**: never mislabel it as a syntax error — report the
     exact unbound parameter or runtime block.

## 6. Reference Prototype

A deterministic zero-dependency prototype checker implementing Phases 1 & 2
(`E1xx` and `W2xx`) lives at `tools/charm-lint/charm_lint.py` (with tests in
`tools/charm-lint/test_charm_lint.py`). It loads bare charm names dynamically
from `memory/global/charms.md`.

```sh
python3 ~/Developer/harness/tools/charm-lint/charm_lint.py --ast "Be sure to use [[charm]] on **that** message ((and this one))"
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
5. **Hard halt vs. best-effort on `E109` (truncated clause):** Halt and ask to
   finish (`and I intend to`), or execute preceding complete clauses and flag
   the trailing fragment?
