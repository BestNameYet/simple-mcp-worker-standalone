# simple-mcp-worker-standalone

Standalone Cloudflare Worker MCP server for `BestNameYet/simple-mcp-worker-standalone` configured via `wrangler.jsonc`.

## Endpoints

- `GET /` and `GET /health`: JSON health and endpoint status.
- `/mcp`: Streamable HTTP MCP transport via `StandaloneMcpAgent`.
- `/sse`: Server-Sent Events MCP transport via `StandaloneMcpAgent`.

## MCP Tools

- `ping`: Reports worker metadata, `VPC_TUNNEL_SERVICE` binding status, and optionally probes `http://vpc-tunnel.internal`.
- `forward_vpc_request`: Forwards HTTP requests (`GET`, `POST`, `PUT`, `PATCH`, `DELETE`) to `http://vpc-tunnel.internal` through `VPC_TUNNEL_SERVICE`.

## Local Development & Typecheck

```bash
npm install
npm run typecheck
npm run dev
```
