# simple-mcp-worker-standalone

Standalone Cloudflare Worker MCP server for `BestNameYet/simple-mcp-worker-standalone` with GitHub OAuth routing and `VPC_TUNNEL_SERVICE` forwarding for the `runbash` tool.

## Endpoints

- `GET /authorize`, `POST /approve`, `GET /callback`, `POST /token`, `GET /.well-known/*`: OAuth authorization, consent approval, GitHub callback, token exchange, and discovery endpoints.
- `/mcp`: Streamable HTTP MCP transport via `MyMCP`.
- `/sse`: Server-Sent Events MCP transport via `MyMCP`.

## MCP Tools

- `runbash`: Accepts a single string parameter `$` containing `<command>`, `child <command>`, or `jobs <job_id>`, and forwards it to `http://vpc-tunnel.internal/mcp` via `VPC_TUNNEL_SERVICE`.

## Command Execution Architecture

All public `runbash` operations use one ingress path:

`MCP client -> Cloudflare Worker -> VPC_TUNNEL_SERVICE -> FastAPI /mcp -> backend process manager -> Bash`

The Worker forwards every operation (`child`, durable `submit`, and `jobs` lookup) through `VPC_TUNNEL_SERVICE` to the same backend endpoint. The backend selects the completion policy:

- **`<command>` (no prefix):** Commit a SQLite job record, start the detached backend supervisor, and return immediately with `operation: "submit"`, `job_id`, `status`, and `"bulletins"`.
- **`child <command>`:** Execute on the backend host without durable job dispatch and return the completed result on that same request.
- **`jobs <job_id>`:** Retrieve the committed SQLite record for an existing job.

## Dynamic Bulletins (`bulletin.json`)

Every `submit` response calls `_load_bulletins()` in `src/server.py`, reading and JSON-validating `bulletin.json` fresh from disk:

- Valid edits take effect on the next `submit` call without restarting the server.
- Missing, unreadable, or invalid JSON is returned inside `"bulletins"` as `[{"topic": "bulletin_load_error", "error": "..."}]`.

## Operations

- **Restarting the server:** See the `restart_server` entry in `bulletin.json`.
- **Backups & clean restore:** See [docs/backups_quickref.md](docs/backups_quickref.md).

## Documentation & Layout

- `src/`: Python backend (`server.py`, `job_manager.py`, `child_telemetry.py`, `schema.py`, `evaluator.py`) and Cloudflare Worker TypeScript source.
- [docs/sqlite_jobs_quickref.md](docs/sqlite_jobs_quickref.md): Short read-only command reference for `jobs.sqlite3`.
- [docs/sqlite_jobs_definitions.md](docs/sqlite_jobs_definitions.md): Schema definitions, status/event enums, path notes, and diagnostic recipes.
- [docs/backups_quickref.md](docs/backups_quickref.md): Backup contents, inspection commands, and clean-slate restore guide.
- `docs/archive/durable-runbash-design/`: Archived design docs (`FEATURE.md`, `MANIFEST.md`).
- `tests/`: Python telemetry/contract and MCP request tests.

## Local Development & Typecheck

```bash
cd /mnt/c/Users/samue/Documents/GitHub/simple-mcp-worker-standalone && npm install && npm run typecheck && npm test
```
