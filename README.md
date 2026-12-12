# simple-mcp-worker-standalone

Standalone Cloudflare Worker MCP server for `BestNameYet/simple-mcp-worker-standalone` with GitHub OAuth routing and `VPC_TUNNEL_SERVICE` forwarding for the `runbash` tool.

## Endpoints

- `GET /authorize`, `POST /approve`, `GET /callback`, `POST /token`, `GET /.well-known/*`: OAuth authorization, consent approval, GitHub callback, token exchange, and discovery endpoints.
- `/mcp`: Streamable HTTP MCP transport via `MyMCP`.
- `/sse`: Server-Sent Events MCP transport via `MyMCP`.

## MCP Tools

- `runbash`: Accepts `{ $: string }` and forwards the Bash command to `http://vpc-tunnel.internal/mcp` via `VPC_TUNNEL_SERVICE`.

## Command execution architecture

All public runbash operations use one ingress path:

MCP client -> Cloudflare Worker -> VPC_TUNNEL_SERVICE -> FastAPI /mcp -> backend process manager -> Bash

The Worker does not execute commands and does not start local subprocesses. It forwards every operation (child, ordinary durable submission, and job lookup) through VPC_TUNNEL_SERVICE to the same backend endpoint. The backend then selects the operation's completion policy:

- child command: execute on the backend host and return the completed result through the internal SSE response on that same tunneled request.
- An ordinary command: create and commit its SQLite job record, then start the detached backend supervisor. The initial acknowledgement returns through the same tunneled request; later jobs lookups also use the tunnel.
- jobs lookup: retrieve the committed SQLite record through the same backend endpoint.

The detached supervisor and Bash process are backend-internal processes. They are not independently exposed to the Worker and do not create an alternate client-to-server execution route. detached.py is not part of the public runbash execution path.

## Retrieving Jobs and Running `child` Commands

Pass command strings in the `runbash` `{ "$": "<command>" }` payload through the same `VPC_TUNNEL_SERVICE` -> FastAPI `/mcp` ingress path:

- **Retrieve a job (`jobs <job_id>`):** Call `runbash` with `{ "$": "jobs <job_id>" }` to retrieve the committed SQLite job record through the backend `/mcp` endpoint. Standalone `jobs` returns unretrieved jobs; other retrieval syntax fails.
- **Run a no-dispatch command (`child <command>`):** Call `runbash` with `{ "$": "child <command>" }` to execute the command on the backend host without durable job dispatch and return the completed result through the internal SSE response on that same tunneled request.
- **Durable job submission (any other command):** Any other `{ "$": "<command>" }` input creates a SQLite job record and starts the detached backend supervisor, returning an initial acknowledgement over the tunnel.

## Local Development & Typecheck

```bash
cd /mnt/c/Users/samue/Documents/GitHub/simple-mcp-worker-standalone && npm install && npm run typecheck && npm test
```
