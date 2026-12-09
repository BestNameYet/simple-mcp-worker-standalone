import GitHubHandler from "./github-handler";
import {
  clientAuth,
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

  if (
    url.pathname === "/authorize" ||
    url.pathname === "/callback" ||
    url.pathname === "/approve"
  ) {
    return GitHubHandler.fetch(request, env, ctx);
  }

  if (url.pathname === "/token") {
    return handleToken(request, env, ctx);
  }

  if (url.pathname.startsWith("/.well-known/")) {
    return handleDiscovery(request, env, ctx);
  }

  const isSseRoute = url.pathname === "/sse" || url.pathname.startsWith("/sse/");
  const isMcpRoute = url.pathname === "/mcp" || url.pathname.startsWith("/mcp/");

  if (isSseRoute || isMcpRoute) {
    const authResult = await clientAuth(request, env, ctx);
    if (authResult) {
      return authResult;
    }

    return isSseRoute
      ? mcp.serveSSE("/sse").fetch(request, env, ctx)
      : mcp.serve("/mcp").fetch(request, env, ctx);
  }

  return GitHubHandler.fetch(request, env, ctx);
}
