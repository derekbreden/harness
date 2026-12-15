---
name: bars-for-agent-swarms
description: "What Derek's bars are for (so scope can keep growing, never to freeze it) and how he wants one written: one standard raised in a few specific ways, examples marked as illustration, kept in the repo with a check that cannot be gamed"
metadata:
  type: feedback
  model: Claude Code, claude-fable-5-2, max effort
---

Derek steers swarms of agents by raising a "bar" for one kind of quality (how a screen looks, how real a simulated customer is, how freshly the code is written). A critic swarm and a builder swarm then work against it.

Derek's words, 2026-12-13 and 2026-12-14, in bomcad:

- To an Antigravity session whose plan for the critics was a detailed list: "I expect our correction here to be instructing Personas to set a higher bar in several specific ways, but at a high level, and the expectation is that Personas and Case studies 3 put far more thinking and effort into this than you did just now. If you want to also include your specific suggestions that is great, but please don't make it seem like your low effort ideas are the task here."
- On what a fix must do: "We do need to fix the root cause and fix it in a way that stays fixed even as we change/expand/redo things".
- To a Claude Code session he had asked for its view of the code: "you putting something in the repo is the best way for you to participate with what you see".
- To that session after it advised adding no new areas until one real person got through one: "No - that is the opposite of what we'll be doing - we will be tackling JIRA as well - all of this is just trying to get our arms around the problem, and the polish and everything is trying to set our "bar" - so that we can continue to expand the scope here."

**Why (agent reasoning):** a list of findings becomes the whole task. The swarms close each listed item, grade themselves against the list and call the bar met.

**How to apply (agent reasoning):** a bar is there so the next area lands well, so do not advise freezing or narrowing scope when reviewing his work, and do not write a bar as a gate on new work. Say what the foundation needs for each new area to cost only itself, and tell sessions how a new area arrives. Write the bar as one sentence and a handful of specific ways it is raised. Mark examples and suggestions as illustration, not the task. Pair any count with a check a number cannot satisfy, such as a critic or reader given no context. Keep it in the repo, linked from the instructions every harness loads. `~/Developer/bomcad/bars/written-fresh/` (the inside) and `~/Developer/bomcad/bars/ux/` (everything a person meets, site to daily work) are written this way.
