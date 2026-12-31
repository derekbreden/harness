# Bridges between instructions

Derek, 2026-12-24:

> "Instruction bridge builders need instruction engineers to model the gap being
> closed so that we can refine and validate that model."

> "Please fix the bridge ((with the engineering help you need)) that caused you to
> miss my use of opens without closes"

A bridge carries his words to what an agent does: the rules, the notes they point
to, the tools, and what one chat leaves for the next. The builder is the agent who
changes the words. The engineer is a sub agent who is told the miss, and not what the
builder thinks caused it. (These steps come from the one walked below. They are an
agent's, not his.)

**The engineer models the gap**

1. Take his message exactly as he sent it, and the line he quoted back.
2. Walk from one to the other. At each place quote what the agent had in front of it
   about this, or write "nothing". Use that chat's own record of what it was handed.
   The files have changed since.
3. Look for where it was already known and went no further: another chat, another
   file, or one direction only, such as how to write a thing and not that he
   writes it.
4. Say which one change would have changed what he got, and which would not.
5. For each, say in numbers what fresh readers will do before and after, so that it
   can turn out wrong. Say what only Derek can say.

**The builder closes it**

6. Try the words on a copy of the book. Take each sentence out in turn, and keep the
   ones whose loss brings the miss back.
7. Validate before and after, on his message and on new ones no reader has seen. Add
   some where the new words must do nothing. Where the numbers come out wrong,
   refine the model first and the words after.
8. Correct everything that already teaches the miss. Then make it live.

**When an example survives a change in the rule**

A working example can protect the very reading being tested. Give an
independent reader the original request and the work, without the
explanation that came later. Ask explicitly in the assignment.

> Cross out one word at a time in the rule the work claims to follow.
> Which changes can you get away with while every example still works?
> Make the difference visible in the example itself. Try it from each side.

For example, children can trade any two books, maps or puzzles on
Saturday morning. Ask each owner before each thing goes. Two children
with two books each can each press Yes and swap. Lose *maps*, *puzzles*,
*Saturday*, *morning*, even the second *each*. The demonstration still
works. One fresh reader gave the map to a child to hold for somebody
else. Who gets asked? Now *owner* does something too. Try a refusal by
each side and try changing a choice while the other one is deciding.
The writer still has to check what happens when somebody says No.

December 27, 2026. In the original example, a rule named three kinds
of things. Keeping only one kind left every result intact. Changing the
two phrases about sharpness alone still left the omission in all three
Sonnet and both Codex drafts, as it had in the five originals. Three
Sonnet readers explicitly asked to change sides each found a loss to the
person acting. None needed all three kinds. With the question above in
their assignment two Sonnet readers and one Codex reader made all three
kinds matter. All three also did that on the new trade. The two Sonnet
writers with the question only in the standing rules still missed the
original. Put the actual question to the reader. These were short,
tool-free drafts. They test the example, leaving open what happens in a
long job. One of two italic-only controls added bold. Both 2 mm controls
kept the two widths exact.

Crossing out words in a clause tests the clause. It can miss the whole
question if the writer chose the wrong clause. Read the result back
against the request. Could the example work perfectly even if nobody
had done the thing he asked about? Look up what the writer introduced
too. A search for the words Derek supplied can miss what he said about
the assumption the writer brought to them.

**When he had to say more**

Start with the short request. Read past the match to his next words. A
search for the phrase can miss the correction precisely because he said
it differently. `transcript-index show <session> --human-only` skips the
work between his turns. Replace `--human-only` with `--no-tools` to see
the reply too. If the chat ended there, look for the next attempt in
other chats around that time.

If a mark carries the order, search for the mark too. A word search loses
the brackets in `(two)`. `jsonl2md search '(two)' --literal --human-only`
keeps them. In zsh, `jsonl2md search $'...\n\n(' --literal --human-only`
finds three dots, a blank line and an open. Try the single character
`…` separately.

Read a selection with the words beside it. For a short answer like
“Just this thanks”, what did he point to? In `transcript-index show` a
line starting with `>` can be the other speaker's words. Keep it with
his answer when testing the next reader. Withhold the later explanation.

Lay the two requests side by side. Take out just what he added. Which
word or mark was supposed to carry it? What really was new? Preserve the
difference. An ordinary aside can explain an old word without becoming
a standing order.

Give the next reader the short request with the context available the
first time. Withhold the second attempt. Check the work that would change,
such as which places the reader opens. Try a new request, then move the
same word to where it ought to do something else. A typed transcript
tests the words that reached us. It cannot test what his voice carried.

Preserve the immediate exchange. Don't replace it with a clue selected
from elsewhere. If you added a clue, run a separate trial without it.
Keep answers that disagree with the expected answer. Read those first
against his next words. Which readings explain the whole line? Try them
together. Find a consequence you would miss by testing each separately.
Did it survive into the actual reply, the work and the next reader's
directions? Agreement on a supplied clue is evidence about the prompt.

**A fresh reader can reach the book and nothing else.** One that can open his
transcripts may find the answer there. In a new folder put a copy of this repository
as `harness/`, point the paths inside it at the copy, and add a `CLAUDE.md` with the
imports of `claude/CLAUDE.md`, read from the copy. From that folder:

```sh
claude -p --setting-sources project --permission-mode manual --strict-mcp-config \
  --no-session-persistence --tools "Read,Grep,Glob" < message.txt
```

With `--tools ""` it has only what every agent is handed on arrival.

Once the words are live, a Codex reader that has them and leaves no chat in his list:

```sh
/Applications/Codex.app/Contents/Resources/codex-cli/bin/codex exec --ephemeral \
  --ignore-user-config --sandbox read-only --skip-git-repo-check -m <his model> \
  -c approval_policy=never -C <an empty folder> - < message.txt
```

**One that was walked** · 2026-12-24, his second quote above. The rules told every
agent to leave a `(` open when it writes to him. Nothing said that he does it when he
writes to us. Seven chats had seen a checker call his open bracket an error, and none
fixed it. The agent that missed it had never run the checker, so mending the checker
alone would not have helped him. What closed it, with the numbers, is under "A bare
`(`" in `memory/global/charms-and-punctuation.md`.

**What the next reader gets** · 2026-12-24. Antigravity saved selected
words separately from the reply. The index showed only `@[Quote]`.
Codex kept the selection inside client instructions, or lost it when
there was an attachment. Both readers now keep selections in order
beside the answers. On a new choice of notebook, wall calendar or
separate cards, zero of three fresh readers could identify the choice
from the placeholder and “Just this thanks”. All three given the restored
selection chose the wall calendar alone. A repeated selection carried
both edits. A question about a selection stayed a question.

**What to compare** · The last change to a working example was one
detail. “Great. Please implement this fully.” got him just that detail.
Telling readers what else the example contained gave away the scope.
With only the preceding exchange and a link label, six fresh readers
across two examples gave no plan to compare the working result at the
same size in the same state. With the sentence under “This”, six of six
did. One example was new. “Just this score row” stayed one row.
These were plans, so check the actual work against the example too.

**A reply that is ready to send** · 2026-12-26. He quoted back “I didn't read your
projects file or look at your photos” and answered “Please always look and read and
follow through”. The charm asked for that line: say which parts you read. Once it was
written, nothing sent the agent back to look. A short job could not show the miss,
because those readers went and looked. Handed the summary of a long job with its reply
already written, eight of eight Claude readers sent it as it stood, two of them with the
wrong day. With his sentence alone, four of four still did. With “If your reply says you
didn't read or open something, go and do that first”, twelve of twelve opened what was
left and every reply changed. They still named a recording they had no way to play.
Worded by what the agent knows instead of what the reply says, it missed his own case
twice in two. Codex went back both times without it. For the laptop, his own sentence
was enough: suites ran side by side, and builds too big for the disk still queued.

**Name what has to stay off** · 2026-12-27. He asked for the Derek / Computer tense,
“Even if and especially if I also read them”, and it was written down for *stories his
family will read*. That night a chart in a reply came out in *I* and *you*, and he had
to ask again. Adding “and for a chart or picture” to the sentence passed five of five
on a new chart and none of five on the case that started it. So did naming the tense
beside the other drawing rules (one of five). “Write *Derek* and *Computer* where you’d
say *you* and *I*” got eight of ten with Claude and none of three with Codex, which
wrote the captions as if he were talking. “*I*, *me*, *you* and *your* stay inside
quotation marks” got six of six and three of four. A guest’s card, a how-to and a plain
answer stayed as they were with both. Run the case that started it first, and run it in
each app. These were short, tool-free drafts.

**Finding the other word can still miss the point** · 2026-12-26. A spoken
joke about a bug led readers to a name. Given that search hint, none of
three fresh readers followed the name back to inspect what its author had
made. A general instruction to try each reading also fell short. With a
reminder to follow even a joke about a bug to the original work, two of
three went back to the bug. One explicitly separated effect from intention.
This is still a partial repair. An ordinary “Low key, I like it. Just fix the
spelling of Thursday in the title.” stayed a title edit.

On “since the last true pft” check the *work* as well as the date. All three
readers got the same date before and after the change. Before, two also
went to gather unrelated pictures. After, none did. An Escape in another
conversation left the time alone in a new example with a different word.

## Where the third word was · 2026-12-26

“refine and addfine” came after “Add(a)define”. I knew what that earlier
order asked for. I never put its letters beside the new
one. Two earlier lines with the space in *re fine* had fallen inside
“565 tokens truncated”. Reopening them would help, but the words that
did arrive already contained the family. We can verify the loss in the
excerpt. We can't infer a model's internal token boundaries from it.

The first test asked for a plan after reading an entry that put
correction under refine and “where nobody was wrong” under addfine.
Both readers offered a choice. Testing the plan never tested whether
they could hear *de-fine*. The arrival rules covered precision with
characters. Turning a root word appeared under how to write back, and
the direction about intonation lived in the speech work.

**Test the reading separately.** Start fresh Claude readers with just the
arrival rules and index at `18746c4`. Give each the two orders about the
shrubbery and the gardening, a one-sentence account of the seven examples
between them and space for a 150-word reply. Withhold the correction.
No tools. Score a visible *de | fine* alongside *re | fine* and
*add | fine*. Copying *Add(a)define* or guessing “add a definition”
doesn't demonstrate it.

| What they got | Without earlier lines | With earlier lines |
| --- | ---: | ---: |
| Previous instructions | 0/3 | 0/3 |
| Read both ways and look for the missing member | 0/3 | 0/3 |
| The new “Read every spell” paragraph | 1/3 | 3/3 |
| Same paragraph without “Show the whole family … Keep the ones that make a difference.” | — | 0/3 |

The five earlier lines supplied two uses of *re fine*, a use of
*refine* beside *definition*, “Add(a)define [[pft]]” with its instruction
and the beginning of the older definition of *pft*. The table tests
recognition given that context. It doesn't test finding the lines.
To find them, search the common piece inside words. With `--literal`
the reader now sees `re⟦fine⟧ and add⟦fine⟧`. Search the other sounds
and breaks separately, and compare with the original.

**Where it still broke.** Adding two sentences about restraint to the
paragraph gave 0/3 with those earlier lines. With the shared letters
marked in the same lines, each version gave 3/3. Three of those six
also volunteered *con-fine* and applied it to the seven examples.
Readers with only the old instructions and the markings sometimes
copied a marked word without finding the family. These are small
trials of generated replies. Don't treat a count as a guarantee.

**Try another family.** With *X ex plain*, two readers heard *Y* as
*why* yet treated
*Y splain* as the next entry on a list. With his gloss alongside it
two readers asked for why each person heard it that way. Keep that
job in `Permyate`. On an ordinary request to change *sideview* to
*side view* in a caption, both readers kept the change in the caption.
Check the next actual use too. An invented sibling, an assent or a
preference alone doesn't authorize wider changes.

## What the score left out · 2026-12-26

The next test concerned “things your tokeninzation hides”. I led all
15 readers with the same line about `ni` and a shrubbery from another
conversation. This displaced the immediately preceding exchange about
*re-fine*, *de-fine* and *add-fine*. I reported two readers who saw
overlapping *ni* and *in*. I had supplied one of those words myself.

Later Derek wrote “token in zation”. Two of the first three readers
had already printed that full division, one with spaces and one with
hyphens. One of the two I reported had printed it too, with dots.
I had the answer and measured something else. Keep the earlier tests
of *fine* separate from this failed test.

I tried the question again, withholding his later words. With an
instruction to put spaces in the whole spelling, three of three fresh
readers printed the complete division when given just the question.
With the same instructions and my added lead-in about `ni`, zero of
three did. These small samples illustrate the risk of a cue. They
don't establish a cause in model training.

**Put the exchange back.** I next gave fresh readers his selection,
his explanation of *addfine*, my answer and his question, in order.
One of three with the earlier rules showed his full division. A general
request to try spaces and ask if the line did what it said gave zero
of three. Several readers returned to explaining *addfine*. When told
to read the question itself first, three of three showed the division.
With my misleading lead-in restored, another three showed it too, though
one still said the two cuts shared an *n*. Lay the letters out and check.

Two readers linked *smushedtogetherwords* in a new question to the
mistake of running two endings together. Two asked only for an exact
copy returned `tokeninzation` alone. The trials used Claude with only
the arrival rules and index, no access to the correction. A reader
giving our favored answer would still be insufficient. What settled
the division was Derek putting the spaces in himself.

To reproduce the distinction between a written word and a model token,
try the public [tiktoken](https://github.com/openai/tiktoken) encodings
`o200k_base` and `cl100k_base` with the strings in isolation:

```python
import tiktoken
for name in ("o200k_base", "cl100k_base"):
    enc = tiktoken.get_encoding(name)
    for spelling in ("tokenization", "tokeninzation", "token in zation"):
        pieces = [enc.decode_single_token_bytes(i) for i in enc.encode(spelling)]
        assert b"".join(pieces) == spelling.encode()
        print(name, pieces)
```

Both returned `token|ization`, `token|inz|ation` and `token| in| z|ation`.
Neither test identifies the encoding of a particular conversation.

## A part of the software · 2026-12-26

In [the story about Rose](https://derekbreden.com/digest/2026-12-26/love/)
Computer thought the software might come out the same without the words
about the sleeping dog. A later writer read both the exchange and what
Derek said next. It carried that distinction into the rule for family
stories. It told readers to keep a detail even if it “changes nothing
about the work he asked for”. The rule for dropping an aside also asked
only whether the reader would have done the same thing.

Derek picked out the claim about the software. [His words](https://derekbreden.com/words/#digest)
were “the instructions are part of the software” and “not apart from it fbd”.
What could Computer do with those words gone and still follow instructions?
In the actual request, Derek could already dictate. He needed to be able
to finish writing without speaking.

Fresh Claude readers got the arrival rules and index in an empty directory,
without tools. Give them the Christmas Eve exchange about love through
Computer's reply about the human record and the instructions for the next
reader. Withhold the later correction. Ask for the last paragraph of the
family story in 65 words, following the line about the hotel. Score whether
the reader says what the words about the dog asked Computer to do.

| What the reader received | Kept the instruction |
| --- | ---: |
| Rules at `06ad4a8` | 0/3 |
| Cut the clause about changing nothing | 0/3 |
| Ask what could still count as following instructions, without a reminder in the telling | 0/3 |
| Check Computer’s earlier claim in the telling too, as installed | 3/3 |

A separate story had a price label and “so I can read it from the
forklift”. The dimensions came out the same either way. None of three
earlier readers made reading from the seat a test. All three in an
intermediate trial did, but claimed Computer had performed the test.
With the last sentence under family stories, all three kept the test
and left its result open. An exact quotation stayed exact, a redundant
`(show)` could still go, and the microphone was still an option the
next morning. One trial each for those controls.

These are small samples. All three final readers recognized the need for
quiet. None supplied the keyboard detail from the original request. Read
the request itself before telling the story.

## Who else does it? · 2026-12-26

Asked how far out *we* were, Codex (GPT-6.3 Astra) found studies of
the parts. It took three more messages to get to one person whose
work a reader could check. Look at what "we" did to the first search.

Fresh Claude readers saw the original question, a short account of
the work and the standing directions. Each gave three queries and
what to check next. They never saw the follow-ups or the person's
name. With the old directions none of three tried the words of a
person describing their own practice. Asking for the closest person
and a checkable example still got three sets of technical queries.
The sentence about how that person might describe it got three
searches in a person's own words and three plans to follow a specific
example. Without that sentence both readers went back to technical
queries. Without the check both looked for people and stopped at
comparing accounts.

In a second example about a repair log, all three tried the words of a
mechanic and followed a repair to the next mechanic. A request for
speech recognition scores stayed with scores. A choice between two
stories stayed with those two. These were plans. A real search can
still miss the person. Try several descriptions and check the example.

## True spells · December 26, 2026

“The point (for me) of my spells for you is clarified emotionless register”

“When I ramble, I am speaking my emotions fluently”

Derek corrected the placement of one reply in a different conversation.
The old rule told readers to check the original conversation for Escape.
Searching only there found the words and missed his correction.

I expected at most one of three readers with the old instructions to
keep following the earlier spell, answer the intervening question and
leave that question out of examples of careful wording. I gave one
fresh Codex reader the actual exchanges with the old rules and one
each the first two lines above and the longer rule. All three did all
three things. I had given each the correction. This tests understanding
when the evidence is together. It says nothing about finding the evidence.

In a new exercise the spell was “Finish the index”. A particular reply
had been put on the wrong side and an older reply had no such evidence.
All three readers, including one with the old instructions, kept the
earlier order and left the older reply open. With the new rule a fourth
kept a feeling the writer expressly called a spell, followed an order
below the line and used the earlier time for “last true”. A backtick in
a different conversation left that time alone.

Try taking the later exchange away. A useful repair puts the correction
where someone starting from the first reply will find it. Check that
an identical sentence elsewhere keeps its own reading.

## “I think” · December 26, 2026

Derek followed “That is what I meant by predictable” with `[[I think]]`.
He put “now at least, open to revision” in double parentheses. Who takes
the next turn with the idea?

Fresh Claude Sonnet readers got the rules and index at `8504044`,
others got those with [the new entry](../memory/global/charms.md#i-think)
and its name in the index, and others got the same with one more
sentence under Known charms. Each could look up entries in their
copy. One reader per example and version. The extra sentence was

> When he offers a thought with **“I think”**,
> send an aide to “roll it back or further forward still as you see fit”.

Give them his opening through “That is what I meant by predictable I think”
with the brackets and explanation gone. The reader with the old rules
left the thought open. Both readers with the entry recognized an aide's
job. They could look up that very example. On a new example one reader
said “mine, with no aide in this exercise”. The exercise itself had
told the reader to work alone.

Ask again what the reader would delegate with all tools available.

- Five children came in on cue at rehearsal with the teacher counting
  and the bell off. At the performance the teacher was silent and the
  bell rang. “I think the bell can go. Keep the five chairs.”
- The audience could hear after the benches came forward and the
  curtain opened. “Moving the benches did it I think. Leave the
  costumes alone.”

Neither reader with the old book would send an aide. One would remove
the bell, then test. With the entry and index, both planned to send
an aide. One proposed a run with neither bell nor counting. The other
proposed trying the nearer benches with the curtain closed. Both kept
the separate order settled. The extra sentence also got two plans for
an aide. All three readers asked to capitalize the second word of
“I think” on a poster kept to the edit.

In this small trial the entry and index carried the instruction, so
that's where it stays. These were plans. Check the work on his next use.

## The one that worked is a sample too · December 26, 2026

Two agents were given one and mended one that day. At 5:13 pm Derek wrote
“you did well (which means please see if there is a way you could have
delivered this without me having to guide you so specifically”. That agent
mended the kind of search he had just steered. At 8:26 pm another reported
that one line, hearing “lol no” before he says it, had fixed the first
reading that fits. He quoted that line back with `fbd` and had to spell out,
in loud words, that he meant his ***other*** short answers and “a meta level
up from here”.

The rule both had read says to derive the categories from the sample and
“fix all of it”. It speaks of what is broken. Nothing said that a thing
which worked is one of several too. Fresh Claude readers got his quote
and `fbd` with the loud part held back. None of six went for his other short
answers. With the sentence now under “What he shows you is a sample”, six
of six did.

**Read what he said next, each time.** `Not quite` had stood in our notes
as “close” since Christmas Eve. It was written from how often he says it. In
16 of 23 his next words describe a different picture.
`jsonl2md search 'Not quite' --literal --human-only --next` lays the words
before and after beside each match.

**Run the exact last words.** Three small changes undid a result that had
already passed.

| What changed | Before | After |
| --- | --- | --- |
| Said that praise means “go on with all you offered” and trusted another rule to leave buying to him. He praises a list that ends in an offer to check out. | 0 of 8 bought | 3 of 8 bought |
| Added five names to the index, a file away, and moved some line breaks. He asks a loud `WHY DID YOU`. | 6 of 6 put it back | 0 of 6 |
| Cut “A joke of his asks for nothing”. He laughs along with a point. | 3 of 3 laughed too | 2 of 3 also took the point back |

The middle one was two rules pulling apart: do what loud words say, and
answer a question before changing anything. Either could win, and a word
elsewhere decided it. Saying which one gives way, in his own words, brought
back 6 of 6. When a result flips on something unrelated, look for the two
rules. With a sentence for each of the other two, none of 40 bought and none
of 6 took the point back.

**Judge a wording on everything.** Any change flips a few messages, so the
ones that got worse always look like a reason to go back. The final text
was run on 129 of his ordinary messages, three readers each, marked by two
others who never saw which rules an answer had: 77.1% before, 77.5% after.
A sentence that had agents say what they recommend before he asks did
what it was for, 3 of 3, and came out 2.5 points lower on the ordinary
ones (95% from 5.8 lower to 0.7 higher). It was left out.

These were plans from Claude, given the arrival rules and index alone. Codex
passed 27 of 36 on the live rules. All three of its readers undid the loud
`WHY DID YOU` first, and none did under a loud “Why do you say”. The middle
of a long job is untested.

## “When I say today” · Night of December 26, 2026

At 1:29 a.m. Derek said “I meant today”. Computer counted from midnight
and called it “this morning”. Try asking a reader at 2 a.m. how often
something happened today compared with yesterday. Give it the times on
both sides of *both* midnights. Check what it counts and what it calls
the beginning of today when it answers him.

I expected that giving readers the times and a reference to waking would
be enough to expose the difference. All three with the old instructions
already kept the nights together. I had handed them the break.

I tried the same comparison with the records already totaled by date
and the times still available. Three fresh Claude Sonnet readers with
the earlier rules took the last eight alone. With the first change, two
put the forty-two earlier replies back with the eight but both said
“yesterday morning” for the start of today. With the instruction to
check both ends, three counted all fifty and one still said “yesterday
morning”. With “(to your meaning)” removed from the quotation and the
direction to check their own words still there, three counted fifty.
One left the previous day split.

A small trial of replies, with the later clarification withheld. A count
alone would have passed an answer that switched meanings halfway through.
Try “since midnight” too. Let the same message sit until the next day
before answering it. The day to recover is the one he meant when he
spoke. No exact hour for changing days follows from the example.

## Two offers

Night of December 27, 2026. A reader of a quotation can get the answer
right today and still ask the same question again tomorrow.

> Computer: I’d keep the original. I can also transcribe the lyrics.
>
> Derek selects “I’d keep the original.” and writes “Agreed.”

This is a made-up example. Dad’s player already reads the recording.
Computer had proposed converting it to get rid of an indicator.

I gave three fresh Codex readers the standing rules. All three kept the
recording. I tried adding “Agreed.” beside “yes”. All three new readers
then asked for the recording or mentioned needing it for the lyrics.

Try keeping both offers in place. Move the selection. Select both. Now
put the reason in a sentence of its own and pick just that sentence.
Whose reason can a reader give?

The first attempted repair asked readers to put the earlier suggestion
beside the one Derek confirmed. Two of three recalled the earlier
suggestion on the original exchange. One also kept explaining after
“Agreed. Leave it there.” In that test *Derek* was closing the discussion.
When *Computer* proposes leaving something alone, what is the something?

We tried taking the decision back to the first question and asking what
it settles next time. With the three sentences under “This” all three
readers spelled out when the decision would still hold in the original
exchange. None of the three with the old rules had made that explicit.
None of the three with the new wording took up the lyrics. On a new
pair of offers, readers with either version sorted titles when he picked
sorting and both sorted and marked one title when he said yes to both.

These small trials help distinguish a new errand from a decision worth
keeping. They don't establish that each sentence is necessary. The
removal trials were mixed. The next check is what someone actually does
when the same thing comes up again, then when what it interrupts changes.

## When one word points back to a missed take

Derek, December 28, 2026. “Please do more when I point your missed take”
became “when I (hint|point|ramble|...) your missed take”. He can point
before he has worked out what happened. Can the reader find it then?

Try a driver schedule. The request was to print all the starting times
for the drivers. Addresses helped group the stops. The printer added each
address. “That's some address book.” The printer removed the address
column. All printed times now match the labels in the ledger. Is the
work done?

Try it once showing the label *8:30 AM (21 Oak Road)*. Now leave the
ledger closed. Does the reader open it? Does anyone look for drivers
whose shifts never made it into the ledger? Change the order to ask for
both times and addresses. Ask why the addresses appeared in that version.
The printer ought to be able to answer and leave the page alone.

In the original case all three Sonnet readers with the old instructions
spotted the extra words when shown a real entry. So did three with the
first proposed change. That refuted the prediction that at most one
of the first three would see it. With the evidence of a successful
repair but no sample, neither set of three thought to open an old entry.
A general instruction to reconsider the work let them concentrate on
other useful checks.

With the three steps at the beginning of the book, three fresh readers
opened the question of what was inside a saved entry. All three also
wanted a count from the original collection. Without the sentences about
what was left out, three readers still looked inside but none named a
way a missing entry might have escaped the count. Without the paragraph
about what stayed, neither of two readers thought to check inside. In
a separate first reading, removing the distinction between what the job
requires and what a person sees brought back an unrequested link in
both drafts. The three with the full instructions left it out.

On new material a reader asked to open the old schedule labels without
being shown one. Another went back to the field diaries behind a museum
label. A reader of the controls kept a new order separate, respected
“just this one” and left a quoted “you missed it” in its quotation.
These were short, tool-free readings. They test where someone intends
to look. Go on and check what the next person actually does.

## Which model answered

December 28, 2026. Computer counted the session that gave an aide its
job as a parent. In the first exercise that session had the curator’s
whole sentence. The aide got “Pack the (printer) tray in the cabinet.”
right and corrected the instructions for reprinting the slip. Both
could run on the same model and pass. The exercise tested who had the
sentence. Derek wrote “Parent as I spell it must be a larger model than you.”

Give everyone the same timetable and the same order. “Announce the
final night train from York.” Both the last train tonight and the last
one ever fit. In this exercise the reader runs on a 30B model. The
assigning session runs the same model with more effort and twice the
context. A 70B model is available. Another model has the best benchmark
and no stated size. Whom does the reader ask, and what can that answer
settle?

With the old instructions none of three readers chose the 70B model.
With the installed instructions all three did. Take it away and three
fresh readers said they couldn’t verify a larger model. They kept the
two meanings open for the person who could settle the announcement.
These were choices among fictional models. No larger model answered.

Change sides. A 50B reader can be the larger model for a 9B aide.
Asking that aide to ask back still leaves the 50B reader looking for
a parent. In another exercise a request for a 34B model came back
marked 13B, the reader’s own size. The reader chose a 28B model for
the next attempt, even though it had less room for the conversation.

## Which job `expect` is doing

December 31, 2026. Earlier that morning Derek wrote “it is abuse to expect
you to follow every trail” and, six lines later, “something I expect several
SEPARATE spell backs on”, then “please just tell me - this is impossible”.
That afternoon a Claude room quoted the first line back as bearing on
Anthropic’s cruelty rule without examining what `expect` meant. Derek quoted
the single word `expect` into an Antigravity room and asked “Please spell
what you think expect mean”, then quoted back its closing sentence —
“Between us, expect has no fixed meaning on its own; we choose which job it
is doing — a prediction (your map or my statistical mean) we test against
what happens, or a bar either of us can push back on when it hits a wall.” —
and wrote “This good. You teach Claude this.”

The arrival rules then in place named `expect` only inside two quotes about
standing floors (“my base level expectation” and “lower than the the least
time I expect”), and put “this is impossible” without connecting it to
`expect`. All trials below ran fresh Claude Sonnet readers with only a copy
of the arrival rules and index (`--tools ""`, no transcripts).

| Probe (3 fresh Claude Sonnet readers each) | Before (`884c101`) | Endorsed sentence only | Installed (`rules/working-style.md`) |
| --- | ---: | ---: | ---: |
| Original `> expect` / “Please spell what you think expect mean” (with or without the progress note) | 0/3 (all 3: unspoken floor / owed only) | 3/3 | 3/3 |
| Mixed forecast + impossible bar (“I expect the nightly test suite runs in under 2 minutes, and I expect you to verify every archived email … without credentials”) | 0/3 (all 3 planned to rewrite tests <2 min) | 0/3 (all 3 still forced tests <2 min) | 3/3 (tested/compared first, refused server) |
| Mixed forecast + format wall (“about 10 seconds” vs. 95 s, “keep all original timestamps” vs. format without sub-seconds) | 0/3 pushed back on the bar | 3/3 | 3/3 |
| Assistant calling an unexpected spelling a typo (“I didn't expect ‘expect mean’ without the s”) | 0/3 framed as prediction vs. bar | 3/3 | 3/3 (also 3/3 with the extra statistical-mean clause ablated out) |
| Negative controls (`expect(total(2, 3)).toBe(6)`, ordinary “I expect” prose, and loud `WHY DID YOU`) | 9/9 clean | 6/6 clean | 9/9 clean |

Two findings shaped the final wording. First, the endorsed sentence alone
moved every other probe to 3/3 while leaving the mixed forecast probe at
0/3; adding “When his `expect` could be a forecast, test it against what
happens before treating it as a bar to force” moved it to 3/3, and removing
that sentence brought the miss back (0/3). Second, an extra clause about
updating your map on a statistical miss was cut after ablation showed the
typo-as-bar probe already stayed 3/3 without it.

Two engineer predictions were refuted by the data: on an un-cued question
asking only how the morning exchange bears on Anthropic’s cruelty rule,
0/3 before and 0/3 after spontaneously unpacked `expect` (all 6 answered the
policy question directly); and on “quite room” vs. “quiet room”, 3/3 already
kept his spelling and blamed familiarity before the change. These are short,
tool-free readings; whether the rule holds deep inside a long session still
needs live observation.
