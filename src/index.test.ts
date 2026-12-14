import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { registerHooks } from "node:module";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { callBackendTool, type VpcEnv } from "./vpc-client.ts";

registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier.startsWith("cloudflare:")) {
      return { shortCircuit: true, url: specifier };
    }

    if (
      (specifier.startsWith("./") || specifier.startsWith("../")) &&
      context.parentURL?.startsWith("file:") &&
      !/\.(ts|mts|cts|js|mjs|cjs|json)$/i.test(specifier)
    ) {
      const candidateTs = new URL(`${specifier}.ts`, context.parentURL);
      if (existsSync(fileURLToPath(candidateTs.href))) {
        return nextResolve(`${specifier}.ts`, context);
      }
      const candidateIndexTs = new URL(`${specifier}/index.ts`, context.parentURL);
      if (existsSync(fileURLToPath(candidateIndexTs.href))) {
        return nextResolve(`${specifier}/index.ts`, context);
      }
    }

    return nextResolve(specifier, context);
  },
  load(url, context, nextLoad) {
    if (url === "cloudflare:workers") {
      return {
        shortCircuit: true,
        format: "module",
        source: `
          export class DurableObject {
            constructor(ctx, env) {
              this.ctx = ctx;
              this.env = env;
            }
          }
          export class WorkerEntrypoint {
            constructor(ctx, env) {
              this.ctx = ctx;
              this.env = env;
            }
          }
          export const env = new Proxy(
            {},
            {
              get(_target, prop) {
                const globalEnv = globalThis.env;
                return globalEnv ? globalEnv[prop] : undefined;
              },
            },
          );
        `,
      };
    }

    if (url === "cloudflare:email") {
      return {
        shortCircuit: true,
        format: "module",
        source: `export class EmailMessage {}`,
      };
    }

    if (url.startsWith("cloudflare:")) {
      return {
        shortCircuit: true,
        format: "module",
        source: ``,
      };
    }

    return nextLoad(url, context);
  },
});

const { default: worker, MyMCP } = await import("./index.ts");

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
  const mockState = {
    storage: {
      sql: {
        exec: () => [],
      },
    },
  } as unknown as DurableObjectState;
  const agent = new MyMCP(mockState, {} as Env);
  await agent.init();

  const registeredTools = (
    agent.server as unknown as {
      _registeredTools?: Record<
        string,
        {
          callback: (
            args: Record<string, unknown>,
            extra?: unknown,
          ) => Promise<{ content: Array<{ type: string; text: string }>; isError?: boolean }>;
        }
      >;
    }
  )._registeredTools;

  assert.ok(registeredTools);
  assert.ok(registeredTools.runbash);

  const missingBindingRes = await registeredTools.runbash.callback({ $: "pwd" });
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
    const res = await registeredTools.runbash.callback({ $: "cd /mnt/c/Users/samue/Documents/GitHub/simple-mcp-worker-standalone && pwd" });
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

test("router handles discovery, health, and OAuth validation routes", async () => {
  const env = createTestEnv();
  const ctx = {} as ExecutionContext;

  const discoveryRes = await worker.fetch(
    new Request("https://example.com/.well-known/oauth-authorization-server"),
    env,
    ctx,
  );
  assert.equal(discoveryRes.status, 200);
  const discoveryJson = (await discoveryRes.json()) as Record<string, unknown>;
  assert.equal(discoveryJson.authorization_endpoint, "https://example.com/authorize");
  assert.equal(discoveryJson.token_endpoint, "https://example.com/token");

  const healthRes = await worker.fetch(new Request("https://example.com/health"), env, ctx);
  assert.equal(healthRes.status, 200);
  const healthJson = (await healthRes.json()) as Record<string, unknown>;
  assert.equal(healthJson.status, "ok");

  const authorizeRes = await worker.fetch(
    new Request("https://example.com/authorize?response_type=code"),
    env,
    ctx,
  );
  assert.equal(authorizeRes.status, 400);

  const unauthMcpRes = await worker.fetch(
    new Request("https://example.com/mcp", { method: "POST" }),
    env,
    ctx,
  );
  assert.equal(unauthMcpRes.status, 401);
});

test("child backend client handles ping and response events delivered in one SSE chunk", async () => {
  const envelope = {
    jsonrpc: "2.0",
    id: 123,
    result: {
      content: [{ type: "text", text: "child completed" }],
      structuredContent: { ok: true, status: "succeeded", exitCode: 0 },
      isError: false,
    },
  };
  const sse = "event: ping\ndata: {}\n\nevent: response\ndata: " + JSON.stringify(envelope) + "\n\n";
  const output = await callBackendTool(
    createTestEnv(async () => new Response(sse, {
      status: 200,
      headers: { "Content-Type": "text/event-stream" },
    })),
    "runbash",
    { $: "child printf done" },
  );
  assert.equal(output.isError, false);
  assert.equal(output.text, "child completed");
  assert.deepEqual(output.structuredContent, { ok: true, status: "succeeded", exitCode: 0 });
});

test("child backend client handles CRLF split across SSE chunks", async () => {
  const envelope = {
    jsonrpc: "2.0",
    id: 124,
    result: { content: [{ type: "text", text: "split response" }], isError: false },
  };
  const chunks = [
    "event: ping\r",
    "\ndata: {}\r\n\r\nevent: response\r\ndata: " + JSON.stringify(envelope) + "\r\n\r\n",
  ];
  const output = await callBackendTool(
    createTestEnv(async () => new Response(new ReadableStream({
      start(controller) {
        for (const chunk of chunks) controller.enqueue(new TextEncoder().encode(chunk));
        controller.close();
      },
    }), { status: 200, headers: { "Content-Type": "text/event-stream" } })),
    "runbash",
    { $: "child true" },
  );
  assert.equal(output.text, "split response");
  assert.equal(output.isError, false);
});
test("callBackendTool normalizes transport error, HTTP error, and invalid SSE response", async () => {
  const transportFail = await callBackendTool(
    createTestEnv(async () => {
      throw new Error("socket closed");
    }),
    "runbash",
    { $: "printf test" },
  );
  assert.equal(transportFail.isError, true);
  assert.equal((transportFail.structuredContent?.error as { code?: string })?.code, "backend_transport_error");

  const httpFail = await callBackendTool(
    createTestEnv(async () => new Response("upstream down", { status: 502, statusText: "Bad Gateway" })),
    "runbash",
    { $: "printf test" },
  );
  assert.equal(httpFail.isError, true);
  assert.equal((httpFail.structuredContent?.error as { code?: string })?.code, "backend_http_error");

  const missingResponseEvent = await callBackendTool(
    createTestEnv(
      async () =>
        new Response("event: ping\ndata: {}\n\n", {
          status: 200,
          headers: { "Content-Type": "text/event-stream" },
        }),
    ),
    "runbash",
    { $: "child printf test" },
  );
  assert.equal(missingResponseEvent.isError, true);
  assert.equal((missingResponseEvent.structuredContent?.error as { code?: string })?.code, "backend_response_error");
});
