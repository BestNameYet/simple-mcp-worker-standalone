import type { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { env } from "cloudflare:workers";
import { z } from "zod";
import { callBackendTool } from "../vpc-client";

export function registerRunbashTool(server: McpServer): void {
  server.tool(
    "runbash",
    {
      $: z.string().describe("Bash command line to execute"),
    },
    async ({ $ }) => {
      const { text, isError } = await callBackendTool(env, "runbash", { $ });
      return {
        content: [
          {
            type: "text",
            text,
          },
        ],
        isError,
      };
    }
  );
}
