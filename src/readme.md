# `src/` Architecture and Separation of Concerns

This directory contains the source modules for the standalone Cloudflare Worker MCP host and the local FastAPI command-execution backend. Each module owns a distinct boundary so transport, authentication, protocol translation, and shell execution remain decoupled.

---

## Separation of Concerns Overview

* **Edge Ingress, Auth & MCP Surface (`index.ts`, `github-handler.ts`, `workers-oauth-utils.ts`, `utils.ts`):** Runs inside Cloudflare Workers. Handles incoming HTTP requests, OAuth flows, client token/session gating, MCP transport routing (`/mcp` and `/sse`), and proxying `runbash` tool calls over the private VPC binding (`VPC_TUNNEL_SERVICE`).
* **Local Subprocess Execution (`server.py`):** Runs on the local machine behind the VPC tunnel. Exposes `/mcp` and `/health` via FastAPI, parses JSON-RPC 2.0 requests, and executes bash commands on the host.
* **Test Harness (`index.test.ts`):** Verifies Worker behavior and regression cases independently of live cloud or local shell state.

---

## Module Reference

### `index.ts` — Worker Entrypoint, Router & `runbash` Proxy
* **Purpose:** Primary Cloudflare Worker entry point and `MyMCP` agent definition.
* **Function:**
  * Dispatches OAuth endpoints (`/authorize`, `/callback`, `/approve`, `/token`, `/.well-known/*`) and enforces `clientAuth` before MCP routes.
  * Exposes `MyMCP` over `/sse` and `/mcp` with a single `runbash` tool (`{ $: z.string() }`).
  * Forwards `runbash` calls as JSON-RPC 2.0 `tools/call` requests to `http://vpc-tunnel.internal/mcp` via `VPC_TUNNEL_SERVICE.fetch`, unwrapping `result` or error states.
  * Delegates unmatched routes to `GitHubHandler`.

### `github-handler.ts` — GitHub Upstream OAuth & Approval Flow
* **Purpose:** Manages upstream GitHub OAuth authorization, callback handling, and user approval/session state.
* **Function:**
  * Builds GitHub authorization URLs, handles OAuth callbacks, exchanges authorization codes for access tokens, and attaches authenticated GitHub identity/props for downstream MCP sessions.
  * Separates provider-specific GitHub OAuth details from core MCP routing and tool forwarding.

### `workers-oauth-utils.ts` — OAuth Protocol, Discovery & Client Auth Helpers
* **Purpose:** Implements reusable OAuth 2.1 / authorization-server and resource-server utilities for Workers.
* **Function:**
  * Provides discovery metadata (`/.well-known/*`), client authorization, approval, token issuance/exchange, and incoming `clientAuth` verification backed by `OAUTH_KV`.
  * Keeps cryptographic/OAuth protocol mechanics isolated from `index.ts` routing and `github-handler.ts` GitHub specifics.

### `utils.ts` — GitHub API & Token Exchange Utilities
* **Purpose:** Provides low-level GitHub client construction and token/URL helpers.
* **Function:**
  * Instantiates `Octokit` clients for authenticated users and wraps upstream token/authorization URL helpers used by the auth flow.
  * Avoids mixing raw API client setup into route handlers or tool execution logic.

### `server.py` — Local FastAPI JSON-RPC & Bash Execution Backend
* **Purpose:** Local host HTTP server that executes shell commands requested over the VPC tunnel.
* **Function:**
  * Serves `GET /health` and `POST /mcp` (handling `initialize`, `notifications/initialized`, `ping`, `tools/list`, and `tools/call`).
  * Validates tool arguments (`{"$": "<string>"}`) in `_execute_runbash` and runs commands via `_run_bash_command` (`subprocess.run` offloaded with `asyncio.to_thread`), returning structured status (`ok`, `exitCode`, `stdout`, `stderr`) and timeout/error handling.

### `index.test.ts` — Worker Test Suite
* **Purpose:** Automated test module for Worker logic and endpoints.
* **Function:**
  * Houses unit/integration test cases for the Worker; should be kept aligned with `MyMCP`, `runbash` (`VPC_TUNNEL_SERVICE.fetch`), and OAuth/auth route behavior.

---

## Boundary Rules

1. **No direct shell execution in Workers:** `index.ts` only formats and forwards `tools/call` payloads; OS/bash execution stays strictly in `server.py`.
2. **No backend URL or public tunnel assumptions in `index.ts`:** Backend calls go through `VPC_TUNNEL_SERVICE.fetch("http://vpc-tunnel.internal/mcp", ...)`.
3. **Auth before MCP traffic:** Protected MCP endpoints (`/mcp`, `/sse`) remain behind `clientAuth` and OAuth/KV helpers rather than embedding auth logic inside `runbash`.
