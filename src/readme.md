# `src/` Architecture and Separation of Concerns

This directory contains the source modules for the standalone Cloudflare Worker MCP host and the FastAPI command-execution backend. Every public runbash operation reaches the backend through the Worker VPC_TUNNEL_SERVICE binding. The backend owns all process creation and execution; no Worker-side or direct local command path is part of the public tool contract.

---

## Separation of Concerns Overview

* **Edge Entrypoint & MCP Agent (`index.ts`):** Thin Worker and Durable Object entry point that instantiates `MyMCP`, registers tools, and delegates HTTP requests to `router.ts`.
* **Edge Routing, Auth & OAuth (`router.ts`, `github-handler.ts`, `workers-oauth-utils.ts`, `utils.ts`):** Handles incoming HTTP route matching, OAuth flows, client token/session gating (`clientAuth`), and MCP transport mounting (`/mcp` and `/sse`).
* **Tool Schemas & VPC Transport (`tools/runbash.ts`, `vpc-client.ts`):** Defines MCP tool schemas/handlers (`tools/runbash.ts`) and isolates JSON-RPC 2.0 `tools/call` forwarding and response unwrapping over `VPC_TUNNEL_SERVICE` (`vpc-client.ts`).
* Backend Process Execution: the Python FastAPI server and SQLite job manager run on the backend host behind the VPC tunnel. They receive public requests and create all Bash and supervisor processes on that host.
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

### Backend API and Process Execution
* **Purpose:** Backend HTTP server that executes shell commands received through the VPC tunnel.
* **Function:**
  * Serves `GET /health` and `POST /mcp` (handling `initialize`, `notifications/initialized`, `ping`, `tools/list`, and `tools/call`).
  * Validates and routes requests. Child commands use the asynchronous contained subprocess supervisor; ordinary commands use the SQLite-backed detached job manager. Both execute on the backend host after the request arrives through the VPC tunnel.

### `index.test.ts` — Worker Test Suite
* **Purpose:** Automated test module for Worker logic and endpoints.
* **Function:**
  * Houses unit/integration test cases for the Worker; should be kept aligned with `MyMCP`, `runbash` (`VPC_TUNNEL_SERVICE.fetch`), `router.ts`, and `vpc-client.ts`.

---

## Boundary Rules

1. One ingress path: child execution, durable submission, and job lookup all travel through the VPC tunnel to the backend MCP endpoint.
2. Worker-side code only forwards tool calls. It does not execute Bash or create OS processes.
3. Detached supervisors and Bash processes are internal backend processes. detached.py is not a public command execution route.
4. Auth remains enforced by the Worker before MCP requests are accepted.
