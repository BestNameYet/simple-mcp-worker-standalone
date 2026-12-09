import assert from "node:assert/strict";
import test from "node:test";
import worker, { MyMCP } from "./index.ts";
import type { VpcEnv } from "./vpc-client.ts";

function createTestEnv(vpcFetch?: (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>): Env & VpcEnv {
  return {
    VPC_TUNNEL_SERVICE: vpcFetch
      ? ({
          fetch: vpcFetch,
        } as unknown as Fetcher)
      : undefined,
  } as unknown as Env & VpcEnv;
}

test("router forwards non-auth /mcp and /sse requests to MyMCP transport handlers", async () => {
  const calls: Array<{ method: string; path: string }> = [];
  const originalServeSSE = MyMCP.serveSSE;
  const originalServe = MyMCP.serve;

  MyMCP.serveSSE = ((path: string) => ({
    async fetch(request: Request) {
      calls.push({ method: "serveSSE", path });
      return new Response(`sse:${path}:${request.method}`, { status: 200 });
    },
  })) as typeof MyMCP.serveSSE;

  MyMCP.serve = ((path: string) => ({
    async fetch(request: Request) {
      calls.push({ method: "serve", path });
      return new Response(`mcp:${path}:${request.method}`, { status: 200 });
    },
  })) as typeof MyMCP.serve;

  try {
    const env = createTestEnv();
    const ctx = {} as ExecutionContext;

    const mcpRes = await worker.fetch(
      new Request("https://example.com/mcp", {
        method: "POST",
        headers: { Authorization: "Bearer test-token" },
      }),
      env,
      ctx,
    );
    assert.equal(mcpRes.status, 200);
    assert.equal(await mcpRes.text(), "mcp:/mcp:POST");

    const sseRes = await worker.fetch(
      new Request("https://example.com/sse", {
        method: "GET",
        headers: { Authorization: "Bearer test-token" },
      }),
      env,
      ctx,
    );
    assert.equal(sseRes.status, 200);
    assert.equal(await sseRes.text(), "sse:/sse:GET");

    assert.deepEqual(calls, [
      { method: "serve", path: "/mcp" },
      { method: "serveSSE", path: "/sse" },
    ]);
  } finally {
    MyMCP.serveSSE = originalServeSSE;
    MyMCP.serve = originalServe;
  }
});

test("MyMCP registers runbash tool and forwards command via VPC_TUNNEL_SERVICE", async () => {
  const agent = new MyMCP({} as DurableObjectState, {} as Env);
  await agent.init();

  const registeredTools = (
    agent.server as unknown as {
      _registeredTools?: Record<
        string,
        {
          handler: (
            args: Record<string, unknown>,
            extra?: unknown,
          ) => Promise<{ content: Array<{ type: string; text: string }>; isError?: boolean }>;
        }
      >;
    }
  )._registeredTools;

  assert.ok(registeredTools);
  assert.ok(registeredTools.runbash);

  const missingBindingRes = await registeredTools.runbash.handler({ $: "pwd" });
  assert.equal(missingBindingRes.isError, true);
  assert.match(missingBindingRes.content[0].text, /VPC_TUNNEL_SERVICE binding is missing/);

  const capturedRequests: Array<{ url: string; init?: RequestInit }> = [];
  const env = createTestEnv(async (input, init) => {
    capturedRequests.push({ url: String(input), init });
    return new Response(
      JSON.stringify({
        jsonrpc: "2.0",
        id: 1,
        result: {
          content: [{ type: "text", text: "/mnt/c/Users/samue/Documents/GitHub/simple-mcp-worker-standalone" }],
          isError: false,
        },
      }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    );
  });

  const globalWithCloudflare = globalThis as unknown as { env?: Env & VpcEnv };
  const previousGlobalEnv = globalWithCloudflare.env;
  globalWithCloudflare.env = env;

  try {
    const res = await registeredTools.runbash.handler({ $: "cd /mnt/c/Users/samue/Documents/GitHub/simple-mcp-worker-standalone && pwd" });
    assert.equal(res.isError, false);
    assert.equal(
      res.content[0].text,
      "/mnt/c/Users/samue/Documents/GitHub/simple-mcp-worker-standalone",
    );
    assert.equal(capturedRequests.length, 1);
    assert.equal(capturedRequests[0].url, "http://vpc-tunnel.internal/mcp");
    const parsedBody = JSON.parse(String(capturedRequests[0].init?.body)) as {
      method?: string;
      params?: { name?: string; arguments?: { $?: string } };
    };
    assert.equal(parsedBody.method, "tools/call");
    assert.equal(parsedBody.params?.name, "runbash");
    assert.equal(
      parsedBody.params?.arguments?.$,
      "cd /mnt/c/Users/samue/Documents/GitHub/simple-mcp-worker-standalone && pwd",
    );
  } finally {
    if (previousGlobalEnv === undefined) {
      delete globalWithCloudflare.env;
    } else {
      globalWithCloudflare.env = previousGlobalEnv;
    }
  }
});
