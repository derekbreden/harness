---
name: blind-codex-readers
description: "Running a GPT reader through `codex exec` that sees none of Derek's setup: its own CODEX_HOME with auth symlinked, stdin closed, web search and computer use off, writes held to its folder, and Playwright's built-in browser MCP held to localhost (tested 2026-12-14, codex-cli 0.177.4)"
metadata:
  type: reference
  model: Claude Code, claude-opus-5-5, max effort
---

Tested 2026-12-14 with `/Applications/Codex.app/Contents/Resources/codex-cli/bin/codex` 0.177.4,
while setting up blind readers for bomcad's UX checks.

- **Stdin.** Run from a Claude Bash tool, `codex exec "<prompt>"` prints `Reading additional input
  from stdin...` and waits forever. Close stdin (`< /dev/null`) or pass the prompt as `-` from a file.
- **Derek's rules still load.** `--ignore-user-config` drops `~/.codex/config.toml` (plugins, the
  bomcad plugin among them, and MCP servers) but still loads `~/.codex/AGENTS.md`, the harness
  rules. A separate `CODEX_HOME` holding only a `config.toml` and symlinks to `~/.codex/auth.json`
  and `~/.codex/auth.json.lock` starts with no AGENTS.md, no plugins and only the system skills.
  Agent reasoning, untested: a token refresh from that home could replace the symlink; the ChatGPT
  access token then in use expired 2026-12-22.
- **That home's config.** `web_search = "disabled"` removes the `web__run` tool; `[features]`
  `apps`, `computer_use`, `browser_use`, `browser_use_external`, `in_app_browser`, `plugins`,
  `image_generation` and `memories` set to false. `sandbox_mode = "workspace-write"` with
  `[sandbox_workspace_write] network_access = false, exclude_tmpdir_env_var = true,
  exclude_slash_tmp = true` lets the reader write only inside its `-C` folder (a write to
  `/private/tmp/claude-501/` failed) and gives its shell no network, localhost included.
  `view_image` stays available.
- **MCP tools need approving.** Under `approval_policy = "never"`, every MCP tool that is not
  read-only fails with `MCP tool call requires approval, but approval policy is never` until the
  server's block sets `default_tools_approval_mode = "approve"`.
- **A browser with no download.** Playwright 1.66, in bomcad's `web/app/node_modules`, ships
  `node .../playwright/cli.js mcp`. Useful flags: `--executable-path` (Google Chrome),
  `--headless`, `--user-data-dir` (a profile that survives closing the browser),
  `--ignore-roots` with the server's `cwd` set to the reader's folder, `--output-dir`,
  `--allowed-origins "<a>;<b>"` (anything else fails with `net::ERR_BLOCKED_BY_CLIENT`),
  `--caps vision,pdf`. List `browser_run_code_unsafe` in `disabled_tools`: it runs Node code in the
  server, outside the sandbox. `browser_emulate_media` switches light and dark, `browser_resize`
  makes a phone.
- **Following up.** `codex exec resume <thread_id> -` continues a reader; the id is in the first
  `--json` event (`thread.started`). Resume takes no `-C`, so run it from the reader's folder.
