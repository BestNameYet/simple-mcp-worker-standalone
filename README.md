# simple-mcp-worker-standalone

Standalone Cloudflare Worker MCP server for `BestNameYet/simple-mcp-worker-standalone` with GitHub OAuth routing and `VPC_TUNNEL_SERVICE` forwarding for the `runbash` tool.

## Endpoints

- `GET /authorize`, `POST /approve`, `GET /callback`, `POST /token`, `GET /.well-known/*`: OAuth authorization, consent approval, GitHub callback, token exchange, and discovery endpoints.
- `/mcp`: Streamable HTTP MCP transport via `MyMCP`.
- `/sse`: Server-Sent Events MCP transport via `MyMCP`.

## MCP Tools

- `runbash`: Accepts `{ $: string }` and forwards the Bash command to `http://vpc-tunnel.internal/mcp` via `VPC_TUNNEL_SERVICE`.

## Local Development & Typecheck

```bash
cd /mnt/c/Users/samue/Documents/GitHub/simple-mcp-worker-standalone && npm install && npm run typecheck && npm test
```
