# Execution Modes

- `submit_only`: Run through the queued <command> path (for example, restart_server, which must not run synchronously under child).
- `child`: Run synchronously via child <command> without durable job dispatch.

## Load Failures

Missing, unreadable, non-UTF-8, or invalid JSON files do not fail the request. _load_bulletins() in src/server.py returns [{"topic": "bulletin_load_error", "error": "..."}], including line and column numbers for JSON syntax errors.

## Schema

Top-level JSON array of entry objects:

- `topi``(1-3 words): Identifier.
- ` mode` (submit_only | child, optional).
- ` note` (string, optional): Short operational note.
- ` Helpers? no, helpers ` (array, optional): objects with `template` (<executable>).

## Validation

"``bash
python3 -m json.tool bulletin.json > /dev/null
```
