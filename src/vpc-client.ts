export interface VpcEnv {
  VPC_TUNNEL_SERVICE?: Fetcher;
}

export interface ToolCallOutput {
  text: string;
  isError: boolean;
  structuredContent?: Record<string, unknown>;
}

const VPC_MCP_ENDPOINT = "http://vpc-tunnel.internal/mcp";

type RpcResult = {
  content?: Array<{ type: string; text?: string }>;
  structuredContent?: Record<string, unknown>;
  isError?: boolean;
};
type RpcEnvelope = {
  result?: RpcResult;
  error?: { message?: string };
};


function backendFailure(code: string, message: string): ToolCallOutput {
  return {
    text: message,
    isError: true,
    structuredContent: { ok: false, status: "failed", error: { code, message } },
  };
}

function toToolOutput(data: RpcEnvelope): ToolCallOutput {
  if (data.error) {
    const message = data.error.message || "Unknown error";
    return {
      text: "RPC error: " + message,
      isError: true,
      structuredContent: {
        ok: false,
        status: "failed",
        error: { code: "backend_rpc_error", message },
      },
    };
  }
  if (!data.result) {
    return backendFailure("invalid_backend_response", "Backend response did not contain a JSON-RPC result.");
  }
  const text = data.result.content?.[0]?.text ?? JSON.stringify(data.result);
  return {
    text,
    isError: Boolean(data.result?.isError),
    ...(data.result?.structuredContent ? { structuredContent: data.result.structuredContent } : {}),
  };
}

async function readSseResponse(response: Response): Promise<RpcEnvelope> {
  if (!response.body) throw new Error("Backend SSE response has no body.");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    while (true) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value, { stream: !done });
      // Normalize CRLF and bare CR. Retain a trailing CR until the next chunk.
      if (!done && buffer.endsWith("\r")) {
        buffer = buffer.slice(0, -1).replace(/\r\n/g, "\n").replace(/\r/g, "\n") + "\r";
      } else {
        buffer = buffer.replace(/\r\n/g, "\n").replace(/\r/g, "\n");
      }
      let boundary = buffer.indexOf("\n\n");
      while (boundary >= 0) {
        const rawEvent = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        let eventName = "message";
        const dataLines: string[] = [];
        for (const line of rawEvent.split("\n")) {
          if (line.startsWith(":")) continue;
          if (line.startsWith("event:")) eventName = line.slice(6).trim();
          else if (line.startsWith("data:")) dataLines.push(line.slice(5).trimStart());
        }
        if (eventName === "response" && dataLines.length > 0) {
          return JSON.parse(dataLines.join("\n")) as RpcEnvelope;
        }
        // A network chunk can contain several SSE events.
        boundary = buffer.indexOf("\n\n");
      }
      if (done) break;
    }
  } finally {
    await reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
  throw new Error("Backend SSE stream ended before a response event arrived.");
}

export async function callBackendTool(
  env: unknown,
  name: string,
  argumentsPayload: Record<string, unknown>
): Promise<ToolCallOutput> {
  const vpcService = (env as VpcEnv).VPC_TUNNEL_SERVICE;
  if (!vpcService) {
    return backendFailure("missing_vpc_binding", "Backend error: VPC_TUNNEL_SERVICE binding is missing.");
  }

  const command = argumentsPayload.$;
  const expectsSse = typeof command === "string" && command.startsWith("child ");
  let response: Response;
  try {
    response = await vpcService.fetch(VPC_MCP_ENDPOINT, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: expectsSse ? "text/event-stream" : "application/json",
      },
      body: JSON.stringify({
        jsonrpc: "2.0",
        id: Date.now(),
        method: "tools/call",
        params: { name, arguments: argumentsPayload },
      }),
    });
  } catch (error) {
    return backendFailure(
      "backend_transport_error",
      "Backend transport error: " + (error instanceof Error ? error.message : String(error))
    );
  }

  if (!response.ok) {
    return backendFailure("backend_http_error", "Backend error: HTTP " + response.status + " " + response.statusText);
  }

  try {
    const data = expectsSse
      ? await readSseResponse(response)
      : (await response.json()) as RpcEnvelope;
    return toToolOutput(data);
  } catch (error) {
    return backendFailure(
      "backend_response_error",
      "Backend response error: " + (error instanceof Error ? error.message : String(error))
    );
  }
}
