# `src/` Architecture and Separation of Concerns

This directory contains the source modules for the standalone Cloudflare Worker MCP host and the local FastAPI command-execution backend. Each module owns a distinct boundary so transport, authentication, protocol translation, and shell execution remain decoupled.

---

## Separation of Concerns Overview

* **Edge Entrypoint & MCP Agent (`index.ts`):** Thin Worker and Durable Object entry point that instantiates `MyMCP`, registers tools, and delegates HTTP requests to `router.ts`.
* **Edge Routing, Auth & OAuth (`router.ts`, `github-handler.ts`, `workers-oauth-utils.ts`, `utils.ts`):** Handles incoming HTTP route matching, OAuth flows, client token/session gating (`clientAuth`), and MCP transport mounting (`/mcp` and `/sse`).
* **Tool Schemas & VPC Transport (`tools/runbash.ts`, `vpc-client.ts`):** Defines MCP tool schemas/handlers (`tools/runbash.ts`) and isolates JSON-RPC 2.0 `tools/call` forwarding and response unwrapping over `VPC_TUNNEL_SERVICE` (`vpc-client.ts`).
* **Local Subprocess Execution (`server.py`):** Runs on the local machine behind the VPC tunnel. Exposes `/mcp` and `/health` via FastAPI, parses JSON-RPC 2.0 requests, and executes bash commands on the host.
* **Test Harness (`index.test.ts`):** Verifies Worker behavior and regression cases independently of live cloud or local shell state.

---

## Module Reference

### `index.ts` — Worker & `MyMCP` Entrypoint
* **Purpose:** Thin Cloudflare Worker fetch entrypoint and `MyMCP` agent class.
* **Function:**
  * Creates the `McpServer` instance (`RunBash MCP Server`) and calls `registerRunbashTool` in `init()`.
  * Delegates `fetch(request, env, ctx)` to `handleWorkerRequest` in `router.ts`.

### `router.ts` — HTTP Request Dispatch & Client Auth Gate
* **Purpose:** Routes incoming Worker HTTP requests across OAuth, discovery, authenticated MCP transports, and fallback handlers.
* **Function:**
  * Handles `/authorize`, `/callback`, `/approve`, `/token`, and `/.well-known/*`.
  * Enforces `clientAuth` before serving `/sse` or `/mcp` transports via `MyMCP`.
  * Falls back to `GitHubHandler.fetch` for remaining paths.

### `tools/runbash.ts` — `runbash` Tool Definition
* **Purpose:** Registers the `runbash` MCP tool and its input schema.
* **Function:**
  * Declares the Zod input schema (`{ $: z.string() }`) and delegates execution to `callBackendTool` in `vpc-client.ts`.
  * Formats the returned `{ text, isError }` pair into an MCP tool response.

### `vpc-client.ts` — VPC Tunnel JSON-RPC Client
* **Purpose:** Handles private VPC transport and JSON-RPC 2.0 `tools/call` response normalization.
* **Function:**
  * Resolves `VPC_TUNNEL_SERVICE` from `env` and posts `tools/call` payloads to `http://vpc-tunnel.internal/mcp`.
  * Normalizes HTTP errors, JSON-RPC `error` envelopes, and tool `isError` flags into a uniform `ToolCallOutput`.

### `github-handler.ts` — GitHub Upstream OAuth & Approval Flow
* **Purpose:** Manages upstream GitHub OAuth authorization, callback handling, and user approval/session state.
* **Function:**
  * Builds GitHub authorization URLs, handles OAuth callbacks, exchanges authorization codes for access tokens, and attaches authenticated GitHub identity/props for downstream MCP sessions.

### `workers-oauth-utils.ts` — OAuth Protocol, Discovery & Client Auth Helpers
* **Purpose:** Implements reusable OAuth 2.1 / authorization-server and resource-server utilities for Workers.
* **Function:**
  * Provides discovery metadata (`/.well-known/*`), client authorization, approval, token issuance/exchange, and incoming `clientAuth` verification backed by `OAUTH_KV`.

### `utils.ts` — GitHub API & Token Exchange Utilities
* **Purpose:** Provides low-level GitHub client construction and token/URL helpers.
* **Function:**
  * Instantiates `Octokit` clients for authenticated users and wraps upstream token/authorization URL helpers used by the auth flow.

### `server.py` — Local FastAPI JSON-RPC & Bash Execution Backend
* **Purpose:** Local host HTTP server that executes shell commands requested over the VPC tunnel.
* **Function:**
  * Serves `GET /health` and `POST /mcp` (handling `initialize`, `notifications/initialized`, `ping`, `tools/list`, and `tools/call`).
  * Validates tool arguments (`{"$": "<string>"}`) in `_execute_runbash` and runs commands via `_run_bash_command` (`subprocess.run` offloaded with `asyncio.to_thread`), returning structured status (`ok`, `exitCode`, `stdout`, `stderr`) and timeout/error handling.

### `index.test.ts` — Worker Test Suite
* **Purpose:** Automated test module for Worker logic and endpoints.
* **Function:**
  * Houses unit/integration test cases for the Worker; should be kept aligned with `MyMCP`, `runbash` (`VPC_TUNNEL_SERVICE.fetch`), `router.ts`, and `vpc-client.ts`.

---

## Boundary Rules

1. **No direct shell execution in Workers:** `vpc-client.ts` and `tools/runbash.ts` only format and forward `tools/call` payloads; OS/bash execution stays strictly in `server.py`.
2. **No backend URL or public tunnel assumptions in `vpc-client.ts`:** Backend calls go through `VPC_TUNNEL_SERVICE.fetch("http://vpc-tunnel.internal/mcp", ...)`.
3. **Auth before MCP traffic:** Protected MCP endpoints (`/mcp`, `/sse`) remain behind `clientAuth` in `router.ts` rather than embedding auth logic inside tools or `vpc-client.ts`.
