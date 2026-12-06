# simple-mcp-worker-standalone

Standalone Cloudflare Worker Model Context Protocol (MCP) server exposing a Bash execution tool (`RunThisBashCommandLineNext`) over a private Cloudflare Workers VPC Service binding.

## Setup

1. Install dependencies:
   ```bash
   npm install
   ```
2. Verify TypeScript types:
   ```bash
   npm run typecheck
   ```
3. Run locally with Wrangler:
   ```bash
   npm run dev
   ```
4. Deploy to Cloudflare Workers:
   ```bash
   npm run deploy
   ```

## Bindings & Routes

Configured in `wrangler.toml` and `src/index.ts`:

- **Durable Object (`MCP_OBJECT`)**: Bound to `MyMCP` with SQLite migration tag `v1` (`new_sqlite_classes = ["MyMCP"]`).
- **Service Binding (`VPC_TUNNEL_SERVICE`)**: Points to `service = "vpc-tunnel-service"` in `wrangler.toml`. `MyMCP` posts execution requests to `http://vpc-tunnel.internal/actions/execute` with a 15-second `AbortController` timeout. If `VPC_TUNNEL_SERVICE` is not configured, the tool returns a JSON payload stating the binding is missing along with the prepared payload.
- **Environment Variable (`MCP_RESOURCE`)**: Defaults to `"/mcp"` in `wrangler.toml`.
- **HTTP & OAuth Endpoints**: Wrapped via `OAuthProvider` with `apiRoute: "/mcp"`, `apiHandler: MyMCP.mount("/mcp")`, OAuth routes (`/authorize`, `/token`, `/register`), and a `defaultHandler` returning `{"ok": true, "tool": "RunThisBashCommandLineNext"}` on `GET /health` (`404` otherwise).

## Bash Tool Contract (`RunThisBashCommandLineNext`)

- **Tool name**: `RunThisBashCommandLineNext`
- **Description**: *"Execute a bash command line on the bridged backend via the VPC tunnel."*
- **Input parameters**:
  - `commandline` (`string`, required, minimum length `1`): The Bash command string to execute.
  - `cwd` (`string`, optional): Working directory path forwarded to the backend when provided.
- **Forwarded backend payload**:
  ```json
  {
    "action_id": "run_command",
    "params": {
      "command": "<commandline>",
      "cwd": "<optional cwd>"
    }
  }
  ```
- **Response & timeout expectations**:
  - Forwards the backend response body as text content from `http://vpc-tunnel.internal/actions/execute`.
  - Aborts after `15000` ms (`15` seconds) and returns a structured JSON error object containing `ok: false`, `error`, and `target`.
  - When adopting a strict single-key `{"$": "<command>"}` expectation contract (analogous to `@github-issues-bash-commando`), callers and handlers should pass only the `$` command string without extra keys or unverified output inference on failure.
