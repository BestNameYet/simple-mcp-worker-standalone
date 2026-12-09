import { McpAgent } from "agents/sem";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";
import { Octokit } from "octokit";
import type { Props } from "./github-handler";
import GitHubHandler from "./github-handler";
import { env } from "cloudflare:workers";
import {
  getUserOctokit,
  fetchUpstreamAuthToken,
  getAuthorizationUrl,
  exchangeCodeForToken,
} from "./utils";
import {
  clientAuth,
  handleApproval,
  handleClientAuthorization,
  handleDiscovery,
  handleToken,
} from "./workers-oauth-utils";

interface VpcEnv {
  VPC_TUNNEL_SERVICE?: Fetcher;
}

export class MyMCP extends McpAgent<Env, Record<string, never>, Props> {
  server = new McpServer({
    name: "RunBash MCP Server",
    version: "1.0.0",
  });

  async init() {
    this.server.tool(
      "runbash",
      {
        $: z.string().describe("Bash command line to execute"),
      },
      async ({ $ }) => {
        const vpcService = (env as unknown as VpcEnv).VPC_TUNNEL_SERVICE;
        if (!vpcService) {
          return {
            content: [
              {
                type: "text",
                text: "Backend error: VPC_TUNNEL_SERVICE binding is missing.",
              },
            ],
            isError: true,
          };
        }

        const response = await vpcService.fetch("http://vpc-tunnel.internal/mcp", {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            jsonrpc: "2.0",
            id: Date.now(),
            method: "tools/call",
            params: {
              name: "runbash",
              arguments: { $ },
            },
          }),
        });

        if (!response.ok) {
          return {
            content: [
              {
                type: "text",
                text: `Backend error: HTTP ${response.status} ${response.statusText}`,
              },
            ],
            isError: true,
          };
        }

        const data = (await response.json()) as {
          result?: {
            content?: Array<{ type: string; text?: string }>;
            isError?: boolean;
          };
          error?: { message?: string };
        };

        if (data.error) {
          return {
            content: [
              {
                type: "text",
                text: `RPC error: ${data.error.message || "Unknown error"}`,
              },
            ],
            isError: true,
          };
        }

        const textContent = data.result?.content?.[0]?.text ?? JSON.stringify(data.result ?? {});
        return {
          content: [
            {
              type: "text",
              text: textContent,
            },
          ],
          isError: Boolean(data.result?.isError),
        };
      }
    );
  }
}

export default {
  async fetch(request: Request, env: Env, ctx: ExecutionContext): Promise<Response> {
    const url = new URL(request.url);

    if (url.pathname === "/authorize") {
      return handleClientAuthorization(request, env, ctx);
    }

    if (url.pathname === "/callback") {
      return exchangeCodeForToken(request, env, ctx);
    }

    if (url.pathname === "/approve") {
      return handleApproval(request, env, ctx);
    }

    if (url.pathname === "/token") {
      return handleToken(request, env, ctx);
    }

    if (url.pathname.startsWith("/.well-known/")) {
      return handleDiscovery(request, env, ctx);
    }

    const authResult = await clientAuth(request, env, ctx);
    if (authResult) {
      return authResult;
    }

    if (url.pathname === "/sse" || url.pathname.startsWith("/sse/")) {
      return MyMCP.serveSSE("/sse").fetch(request, env, ctx);
    }

    if (url.pathname === "/mcp" || url.pathname.startsWith("/mcp/")) {
      return MyMCP.serve("/mcp").fetch(request, env, ctx);
    }

    return GitHubHandler.fetch(request, env, ctx);
  },
};
