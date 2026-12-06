---
name: render-deploy-status
description: "Render CLI, API key, deploy logs, env vars, and APNs keys on this Mac for homesodamachine (srv-d7oqj0og4nts7384fgog)"
metadata:
  node_type: memory
  type: reference
  model: Antigravity, Gemini 4 Neon, xhigh effort
  originSessionId: f2959116-8e91-41bf-b9fc-681c75790cf9
  modified: 2026-11-29T16:38:00Z
---

Render CLI v2.39.0 (`/opt/homebrew/bin/render`) and a workspace-wide Render API key (stored in [[lockbox-secrets]] as `render` -> `RENDER_API_KEY`) are installed on this Mac. Active workspace is `tea-d7oq8on7f7vs73b2kejg` ("My Workspace"); `homesodamachine` service ID is `srv-d7oqj0og4nts7384fgog`.

```sh
# Render CLI (deploys, logs, services, postgres/psql, restart, ssh)
lockbox run -e render -- render deploys list srv-d7oqj0og4nts7384fgog --output json
lockbox run -e render -- render logs -r srv-d7oqj0og4nts7384fgog --limit 40 --output text

# Render REST API (individual env var upsert without touching other vars)
# PUT https://api.render.com/v1/services/srv-d7oqj0og4nts7384fgog/env-vars/<KEY>
# lockbox run -e render -- sh -c 'printf "header = \"Authorization: Bearer %s\"\n" "$RENDER_API_KEY" | curl --config - -X PUT ...'
```

Backup copies of the two Topic-Specific (`com.derekbreden.SodaMachine`) APNs `.p8` keys live at `~/.config/homesodamachine/apns/` (`chmod 600`): `AuthKey_9652U7WN73_sandbox.p8` (Sandbox) and `AuthKey_B649T3UY6F_prod.p8` (Production).

GitHub's deployments API also tracks Render deploy states:

```sh
gh api 'repos/derekbreden/homesodamachine/deployments?per_page=8' --jq '.[] | "\(.id) \(.sha[0:9]) \(.created_at)"'
gh api repos/derekbreden/homesodamachine/deployments/<id>/statuses --jq '.[0] | {state, log_url}'
```

Only pushes touching `render.yaml`'s `buildFilter` paths deploy at all.

The service runs on `render.yaml`'s `starter` plan (512 MB RAM). Whole-file reads of large published assets at startup OOM the container (`fetch-cad-artifacts.mjs` and `web/lib/push.js` stream hashes); `HEAD https://objects.homesodamachine.com/s-<sha256>.gz` gives an object's compressed size (`curl`; Python's default user agent gets 403). Related: [[publish-lock-can-be-held]].
