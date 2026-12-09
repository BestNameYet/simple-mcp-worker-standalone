import GitHubHandler from "./github-handler";
import { exchangeCodeForToken } from "./utils";
import {
  clientAuth,
  handleApproval,
  handleClientAuthorization,
  handleDiscovery,
  handleToken,
} from "./workers-oauth-utils";

export interface McpRouteHandler {
  fetch(request: Request, env: Env, ctx: ExecutionContext): Promise<Response>;
}

export interface McpTransport {
  serveSSE(path: string): McpRouteHandler;
  serve(path: string): McpRouteHandler;
}

export async function handleWorkerRequest(
  request: Request,
  env: Env,
  ctx: ExecutionContext,
  mcp: McpTransport
): Promise<Response> {
  const url = new URL(request.url);

  if (url.pathname === "/authorize") {
    return handleClientAuthorization(request, env, ctx);
  }

  if (url.pathname === "/callback") {
    return exchangeCodeForToken(request, env, ctx);
  }

  if (url.pathname === "/approve") {
    return handleApproval(request, env, ctx);
  }

  if (url.pathname === "/token") {
    return handleToken(request, env, ctx);
  }

  if (url.pathname.startsWith("/.well-known/")) {
    return handleDiscovery(request, env, ctx);
  }

  const authResult = await clientAuth(request, env, ctx);
  if (authResult) {
    return authResult;
  }

  if (url.pathname === "/sse" || url.pathname.startsWith("/sse/")) {
    return mcp.serveSSE("/sse").fetch(request, env, ctx);
  }

  if (url.pathname === "/mcp" || url.pathname.startsWith("/mcp/")) {
    return mcp.serve("/mcp").fetch(request, env, ctx);
  }

  return GitHubHandler.fetch(request, env, ctx);
}
