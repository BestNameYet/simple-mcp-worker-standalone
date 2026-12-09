export interface VpcEnv {
  VPC_TUNNEL_SERVICE?: Fetcher;
}

export interface ToolCallOutput {
  text: string;
  isError: boolean;
}

const VPC_MCP_ENDPOINT = "http://vpc-tunnel.internal/mcp";

export async function callBackendTool(
  env: unknown,
  name: string,
  argumentsPayload: Record<string, unknown>
): Promise<ToolCallOutput> {
  const vpcService = (env as VpcEnv).VPC_TUNNEL_SERVICE;
  if (!vpcService) {
    return {
      text: "Backend error: VPC_TUNNEL_SERVICE binding is missing.",
      isError: true,
    };
  }

  const response = await vpcService.fetch(VPC_MCP_ENDPOINT, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      jsonrpc: "2.0",
      id: Date.now(),
      method: "tools/call",
      params: {
        name,
        arguments: argumentsPayload,
      },
    }),
  });

  if (!response.ok) {
    return {
      text: `Backend error: HTTP ${response.status} ${response.statusText}`,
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
      text: `RPC error: ${data.error.message || "Unknown error"}`,
      isError: true,
    };
  }

  const text = data.result?.content?.[0]?.text ?? JSON.stringify(data.result ?? {});
  return {
    text,
    isError: Boolean(data.result?.isError),
  };
}
