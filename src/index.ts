import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { McpAgent } from "agents/mcp";
import { z } from "zod";

export interface Env {
  VPC_TUNNEL_SERVICE?: Fetcher;
  MCP_SERVER_NAME?: string;
  MCP_SERVER_VERSION?: string;
}

const DEFAULT_TUNNEL_URL = "http://vpc-tunnel.internal";

export class StandaloneMcpAgent extends McpAgent<Env> {
  server = new McpServer({
    name: "simple-mcp-worker-standalone",
    version: "0.1.0",
  });

  async init() {
    this.server.tool(
      "ping",
      "Check worker health, environment bindings, and tunnel reachability.",
      {
        target_path: z
          .string()
          .optional()
          .describe("Optional path appended to the private tunnel URL for health probing."),
      },
      async ({ target_path }) => {
        const hasVpcBinding = Boolean(this.env?.VPC_TUNNEL_SERVICE);
        const normalizedPath = target_path
          ? target_path.startsWith("/")
            ? target_path
            : `/${target_path}`
          : "/health";

        let probeSummary = "skipped (no VPC_TUNNEL_SERVICE binding)";
        if (this.env?.VPC_TUNNEL_SERVICE) {
          try {
            const probeUrl = `${DEFAULT_TUNNEL_URL}${normalizedPath}`;
            const res = await this.env.VPC_TUNNEL_SERVICE.fetch(probeUrl, {
              method: "GET",
            });
            probeSummary = `status=${res.status} ok=${res.ok} url=${probeUrl}`;
          } catch (err) {
            const msg = err instanceof Error ? err.message : String(err);
            probeSummary = `error=${msg}`;
          }
        }

        return {
          content: [
            {
              type: "text",
              text: JSON.stringify(
                {
                  service: "simple-mcp-worker-standalone",
                  has_vpc_tunnel_service: hasVpcBinding,
                  tunnel_base_url: DEFAULT_TUNNEL_URL,
                  probe: probeSummary,
                },
                null,
                2
              ),
            },
          ],
        };
      }
    );

    this.server.tool(
      "forward_vpc_request",
      "Forward an HTTP request over the private VPC_TUNNEL_SERVICE binding to vpc-tunnel.internal.",
      {
        path: z.string().default("/").describe("Request path on vpc-tunnel.internal"),
        method: z
          .enum(["GET", "POST", "PUT", "PATCH", "DELETE"])
          .default("GET")
          .describe("HTTP method"),
        body: z
          .string()
          .optional()
          .describe("Optional JSON or text request body for non-GET requests"),
        content_type: z
          .string()
          .optional()
          .describe("Optional Content-Type header, defaults to application/json when body is set"),
      },
      async ({ path, method, body, content_type }) => {
        if (!this.env?.VPC_TUNNEL_SERVICE) {
          return {
            content: [
              {
                type: "text",
                text: JSON.stringify(
                  {
                    ok: false,
                    error: "VPC_TUNNEL_SERVICE binding is not configured.",
                  },
                  null,
                  2
                ),
              },
            ],
            isError: true,
          };
        }

        const normalizedPath = path.startsWith("/") ? path : `/${path}`;
        const url = `${DEFAULT_TUNNEL_URL}${normalizedPath}`;
        const headers = new Headers();

        if (body !== undefined && method !== "GET") {
          headers.set("Content-Type", content_type || "application/json");
        } else if (content_type) {
          headers.set("Content-Type", content_type);
        }

        const response = await this.env.VPC_TUNNEL_SERVICE.fetch(url, {
          method,
          headers,
          body: method === "GET" ? undefined : body,
        });

        const responseText = await response.text();
        return {
          content: [
            {
              type: "text",
              text: JSON.stringify(
                {
                  ok: response.ok,
                  status: response.status,
                  url,
                  body: responseText,
                },
                null,
                2
              ),
            },
          ],
          isError: !response.ok,
        };
      }
    );
  }
}

export default {
  async fetch(request: Request, env: Env, ctx: ExecutionContext): Promise<Response> {
    const url = new URL(request.url);

    if (url.pathname === "/" || url.pathname === "/health") {
      return new Response(
        JSON.stringify({
          name: "simple-mcp-worker-standalone",
          status: "ok",
          mcp_endpoint: "/mcp",
          sse_endpoint: "/sse",
        }),
        {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }
      );
    }

    if (url.pathname.startsWith("/sse")) {
      return StandaloneMcpAgent.serveSSE("/sse").fetch(request, env, ctx);
    }

    if (url.pathname.startsWith("/mcp")) {
      return StandaloneMcpAgent.serve("/mcp").fetch(request, env, ctx);
    }

    return new Response("Not Found", { status: 404 });
  },
};
