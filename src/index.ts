import { McpAgent } from "agents/mcp";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import type { Props } from "./github-handler";
import { handleWorkerRequest } from "./router";
import { registerRunbashTool } from "./tools/runbash";

export class MyMCP extends McpAgent<Env, Record<string, never>, Props> {
  server = new McpServer({
    name: "RunBash MCP Server",
    version: "1.0.0",
  });

  async init() {
    registerRunbashTool(this.server);
  }
}

export default {
  async fetch(request: Request, env: Env, ctx: ExecutionContext): Promise<Response> {
    return handleWorkerRequest(request, env, ctx, MyMCP);
  },
};
