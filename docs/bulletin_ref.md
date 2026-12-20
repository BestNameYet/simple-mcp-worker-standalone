# Dynamic Bulletins (`bulletin.json`)

## Purpose & Code

`bulletin.json` provides dynamic reference entries (helper commands, operational notes, and doc pointers) attached under `"bulletins"` on every queued `<command>` response. `_load_bulletins()` in `src/server.py` reads and JSON-validates `bulletin.json` fresh from disk per request with no caching, so valid edits take effect on the next `<command>` call without restarting the server.

## Modes & Error Handling

- **Execution modes:** Entries may include an optional `mode` field indicating how to run their helper template:
  - `submit_only`: Run via default `<command>` queue (e.g., `restart_server`, which must not run synchronously under `child`).
  - `child`: Run synchronously via `child <command>` without durable job dispatch.
- **Load errors:** Missing, unreadable, invalid UTF-8, or invalid JSON errors never crash the response. `_load_bulletins()` returns:
  `[{"topic": "bulletin_load_error", "error": "..."}]` (JSON syntax errors include line and column).

## Entry Schema

`bulletin.json` is a JSON array of objects, commonly using:

- `topic`: Short identifier string.
- `mode` *(optional)*: `submit_only` or `child`.
- `note` *(optional)*: Brief operational guidance.
- `helpers`: Array of `{ "template": "<command>" }` objects.

## Quick Validation

```bash
python3 -m json.tool bulletin.json > /dev/null
```
