import type { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { env } from "cloudflare:workers";
import { z } from "zod";
import { callBackendTool } from "../vpc-client";

export function registerRunbashTool(server: McpServer): void {
  server.tool(
    "runbash",
    {
      $: z
        .string()
        .refine((value) => value.trim().length > 0, "Command must not be empty or whitespace")
        .describe("Non-empty Bash command line to execute"),
    },
    async ({ $ }) => {
      const { text, isError, structuredContent } = await callBackendTool(env, "runbash", { $ });
      return {
        content: [
          {
            type: "text",
            text,
          },
        ],
        ...(structuredContent ? { structuredContent } : {}),
        isError,
      };
    }
  );
}
