# `blind-run`

Isolated cold-agent runner (`codex`, `claude`, or `agy`) installed onto `~/.local/bin/blind-run` by `~/Developer/harness/install.sh`.

Runs the requested agent inside a clean `--sandbox` directory with global harness rules, repo `AGENTS.md`, web search, browser/MCP plugins, and conversation memory stripped out — so the agent sees only the neutral files staged in `--sandbox`, any attached `--image` paths, and the prompt from `--prompt-file` (or stdin).

```sh
blind-run --runner codex \
  --sandbox /tmp/cold-walk \
  --prompt-file /tmp/cold-walk/prompt.txt \
  --image /tmp/cold-walk/screen.png \
  --image /tmp/cold-walk/grid.png \
  --out /tmp/cold-walk/reply.txt
```
