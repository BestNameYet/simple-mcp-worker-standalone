import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { McpAgent } from "agents/mcp";
import { z } from "zod";
import OAuthProvider from "@cloudflare/workers-oauth-provider";

const DEFAULT_MCP_RESOURCE = "/mcp";

export interface Env {
  MCP_OBJECT: DurableObjectNamespace<MyMCP>;
  VPC_TUNNEL_SERVICE?: Fetcher;
  MCP_RESOURCE?: string;
}

export class MyMCP extends McpAgent<Env> {
  server = new McpServer({
    name: "RunThisBashCommandLineNext MCP Server",
    version: "1.0.0",
  });

  async init() {
    this.server.tool(
      "RunThisBashCommandLineNext",
      "Execute a bash command line on the bridged backend via the VPC tunnel.",
      {
        commandline: z.string().min(1),
        cwd: z.string().optional(),
      },
      async ({ commandline, cwd }) => {
        const target = "http://vpc-tunnel.internal/actions/execute";
        const payload = {
          action_id: "run_command",
          params: {
            command: commandline,
            ...(cwd ? { cwd } : {}),
          },
        };

        if (!this.env?.VPC_TUNNEL_SERVICE) {
          return {
            content: [
              {
                type: "text",
                text: JSON.stringify(
                  {
                    ok: false,
                    error: "VPC_TUNNEL_SERVICE binding is not configured",
                    payload,
                  },
                  null,
                  2
                ),
              },
            ],
          };
        }

        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), 15000);
        try {
          const response = await this.env.VPC_TUNNEL_SERVICE.fetch(target, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
            signal: controller.signal,
          });
          const text = await response.text();
          return {
            content: [{ type: "text", text }],
          };
        } catch (err) {
          return {
            content: [
              {
                type: "text",
                text: JSON.stringify(
                  {
                    ok: false,
                    error: err instanceof Error ? err.message : String(err),
                    target,
                  },
                  null,
                  2
                ),
              },
            ],
          };
        } finally {
          clearTimeout(timer);
        }
      }
    );
  }
}

export default new OAuthProvider({
  apiRoute: "/mcp",
  apiHandler: MyMCP.mount("/mcp"),
  defaultHandler: {
    async fetch(request: Request) {
      const url = new URL(request.url);
      if (url.pathname === "/health") {
        return new Response(JSON.stringify({ ok: true, tool: "RunThisBashCommandLineNext" }), {
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response("Not Found", { status: 404 });
    },
  },
  authorizeEndpoint: "/authorize",
  tokenEndpoint: "/token",
  clientRegistrationEndpoint: "/register",
});
