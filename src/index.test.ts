import assert from "node:assert/strict";
import test from "node:test";
import worker, { StandaloneMcpAgent, type Env } from "./index.ts";

test("health and root endpoints return ok JSON", async () => {
  const env: Env = {
    MCP_SERVER_NAME: "simple-mcp-worker-standalone",
    MCP_SERVER_VERSION: "0.1.0",
  };
  const ctx = {} as ExecutionContext;

  const healthRes = await worker.fetch(
    new Request("https://example.com/health", { method: "GET" }),
    env,
    ctx
  );
  assert.equal(healthRes.status, 200);
  const body = (await healthRes.json()) as Record<string, unknown>;
  assert.equal(body.status, "ok");
  assert.equal(body.mcp_endpoint, "/mcp");
  assert.equal(body.sse_endpoint, "/sse");

  const notFoundRes = await worker.fetch(
    new Request("https://example.com/unknown", { method: "GET" }),
    env,
    ctx
  );
  assert.equal(notFoundRes.status, 404);
});

test("StandaloneMcpAgent exposes ping, forward_vpc_request, and inspect_json_payload tools", async () => {
  const agent = new StandaloneMcpAgent({} as DurableObjectState, {
    MCP_SERVER_NAME: "simple-mcp-worker-standalone",
    MCP_SERVER_VERSION: "0.1.0",
  });
  await agent.init();

  const registeredTools = (agent.server as unknown as {
    _registeredTools?: Record<string, { handler: (args: Record<string, unknown>) => Promise<{ content: Array<{ type: string; text: string }>; isError?: boolean }> }>;
  })._registeredTools;

  assert.ok(registeredTools);
  assert.ok(registeredTools.ping);
  assert.ok(registeredTools.forward_vpc_request);
  assert.ok(registeredTools.inspect_json_payload);

  const pingRes = await registeredTools.ping.handler({});
  const pingPayload = JSON.parse(pingRes.content[0].text) as Record<string, unknown>;
  assert.equal(pingPayload.service, "simple-mcp-worker-standalone");
  assert.equal(pingPayload.has_vpc_tunnel_service, false);

  const inspectValid = await registeredTools.inspect_json_payload.handler({
    payload: '{"$":"pwd"}',
  });
  assert.equal(inspectValid.isError, undefined);
  const validInfo = JSON.parse(inspectValid.content[0].text) as Record<string, unknown>;
  assert.equal(validInfo.valid_json, true);
  assert.deepEqual(validInfo.keys, ["$"]);

  const inspectInvalid = await registeredTools.inspect_json_payload.handler({
    payload: "{not-json",
  });
  assert.equal(inspectInvalid.isError, true);
});
