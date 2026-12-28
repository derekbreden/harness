# Global Memory

Public, cross-project facts about how Derek communicates and builds, plus his Mac and tools.
Notes live in `~/Developer/harness/memory/global/`.

## How Derek communicates & steers

- [Parsing Derek's asides](compressed-speech-and-parentheticals.md) — an aside in single brackets or after a dash is an instruction for the words right before it, with its own extra work; one message parsed, twelve more with the job each gave and what came of it, how agents did on 81 real ones, and how quotes, `word.`, `Escape` and wide word corridors work together
- [Charm definitions](charms.md) — charm · sleep · photos · pft · pftpmn · Phh (Please help here, Please do here) · help (with someone’s work) · with attached · love · Oy vey · ... / … · framed on a wall · is an app · casting spells · warn · word. · rich · prower · pddb / please dig deeper and broader · psp (Please spell me) · spell · should · my self · Beautiful · deeply · fix → fbd / fdb (Fix broadly and deeply) · Humor · rssr · feelings · wow · wait · ni · Permyate · I think · lol no · lol · Hm · Umm · you did well · unroot (NOT uproot) · ugh — look these up even without brackets. Record what new ones do here
- [Parentheticals, charms & punctuation](charms-and-punctuation.md) — his own definitions of `((…))`, `[[…]]` and a bare `(` where careful spelling ends, how the marks attach to words and to one another, his short answers side by side, word splits and recurring frames
- [When Derek asks "Do you get me?" or "Do you understand …?"](do-you-get-me.md) — frame-alignment check, not rhetorical filler; when he answers it himself, start from his answer instead of checking it; slow down and play back the non-literal distinction or picture in your own words before running tools (neither skip straight to edits nor echo a glib "Yes")
- [How Derek reads AI replies](how-derek-reads-ai-replies.md) — a skim and close reading can be two passes over one page. Start with his documented stops, including delight. Check what he read, why he stopped and what he came back to. Give the source of a borrowed example or leave it out.
- [Open-ended asks](open-ended-asks.md) — answer the whole opening; his examples are samples of taste, not the job; options that differ in kind as pictures, name your frame, he picks; never pin down an aim he is still forming

## Worldview, product & craft

- [Base expectations](base-expectations.md) — work with platforms (drop "normal developer hangups"), straight flat transactions that value time and polish, frustrated-consumer builder, long-horizon technological optimism, and appreciative reductionism (*"not simplified enough!"*)
- [Software philosophy](software-philosophy.md) — start with a user's needs, grow via an ever more sophisticated art of compromise, draw deliberate lines around platform shape (leaving narrower/taller or broader/shallower needs to other shapes), and occasionally build a new tower on a broad base or a catwalk between two towers for an interesting user (*"It is all about user needs."*; drawn at [derekbreden.com/grail/#102](https://derekbreden.com/grail/#102))
- [Zero translation & medium translation](zero-translation-and-medium-translation.md) — never make a fluent user pause to translate between real-world intuition and the glass; translate physical activities faithfully without smuggling in software clichés (Pole A) or decorative skeuomorphic costumes (Pole B)
- [Productive token use](productive-token-use.md) — an unused weekly allowance is the waste; report heavy use as utilization and idle time, never as a risk; his time is the cost; judge "productive" by what he is really after

## This Mac & tools

- [Archived transcripts in iCloud](archived-transcripts-in-icloud.md) — search offloaded Claude, Codex, Antigravity, and OpenCode history locally via `transcript-index` (`jsonl2md search`) and local DBs (`conversations_fts`, `thread_history_1.sqlite`) without triggering iCloud downloads
- [Local web previews (`local-url`)](local-url.md) — always-on loopback LaunchAgent on `http://localhost:4777` (`/dev/`, `/brain/`, `/codex/`); run `local-url <path>` for local HTML/SVG views instead of `file://` so links open rendered in a browser (`--open` for Chrome)
- [Lockbox secret store](lockbox-secrets.md) — API keys live in the login keychain via `lockbox` (`lockbox list`); use `lockbox run -e <name> -- cmd`, never print a value, export one from `.zshrc`, or run `security dump-keychain -d`; give Derek `lockbox set <name>` for new keys

Mac, toolchain, media, print, and craft quirks live in [`memory/global/TOOLING.md`](TOOLING.md) — check it before debugging or using those tools.
