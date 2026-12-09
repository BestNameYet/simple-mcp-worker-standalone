import { Hono } from "hono";
import { Octokit } from "octokit";
import {
  fetchUpstreamAuthToken,
  getUpstreamAuthorizeUrl,
  OAuthError,
  type AuthRequest,
} from "./utils";
import {
  addApprovedClient,
  createOAuthState,
  createSignedApprovalCookie,
  getOAuthState,
  getUserOAuthToken,
  isClientApproved,
  renderApprovalDialog,
  saveUserOAuthToken,
  validateOAuthClient,
} from "./workers-oauth-utils";

export interface Props {
  login: string;
  name: string;
  email: string;
  accessToken: string;
}

const app = new Hono<{ Bindings: Env }>();

function getGitHubAuthorizeUrl(env: Env, req: Request, state: string): string {
  const redirectUri = new URL("/callback", req.url).toString();
  return getUpstreamAuthorizeUrl({
    upstream_url: "https://github.com/login/oauth/authorize",
    client_id: env.GITHUB_CLIENT_ID,
    scope: "read:user user:email",
    redirect_uri: redirectUri,
    state,
  });
}

app.get("/authorize", async (c) => {
  const url = new URL(c.req.url);
  const authRequest: AuthRequest = {
    response_type: url.searchParams.get("response_type") ?? "",
    client_id: url.searchParams.get("client_id") ?? "",
    redirect_uri: url.searchParams.get("redirect_uri") ?? "",
    scope: url.searchParams.get("scope") ?? "read:user",
    state: url.searchParams.get("state") ?? "",
  };

  if (authRequest.response_type !== "code") {
    return new OAuthError(
      400,
      "unsupported_response_type",
      "Only response_type=code is supported.",
    ).toResponse();
  }

  const client = await validateOAuthClient(c.env, authRequest.client_id, authRequest.redirect_uri);
  if (!client) {
    return new OAuthError(
      400,
      "invalid_client",
      "Invalid client_id or redirect_uri.",
    ).toResponse();
  }

  const alreadyApproved = await isClientApproved(c.env, c.req.raw, authRequest.client_id);
  const state = await createOAuthState(c.env, {
    authRequest,
    clientName: client.name,
  });

  if (alreadyApproved) {
    return Response.redirect(getGitHubAuthorizeUrl(c.env, c.req.raw, state), 302);
  }

  return renderApprovalDialog(c.req.raw, {
    clientId: authRequest.client_id,
    clientName: client.name,
    redirectUri: authRequest.redirect_uri,
    scope: authRequest.scope,
    state,
  });
});

app.post("/approve", async (c) => {
  const formData = await c.req.parseBody();
  const state = typeof formData.state === "string" ? formData.state : "";
  const decision = typeof formData.decision === "string" ? formData.decision : "deny";

  const stored = await getOAuthState(c.env, state);
  if (!stored) {
    return new OAuthError(400, "invalid_grant", "Invalid or expired OAuth state.").toResponse();
  }

  const authRequest = stored.authRequest;
  if (decision !== "approve") {
    const redirectUrl = new URL(authRequest.redirect_uri);
    redirectUrl.searchParams.set("error", "access_denied");
    if (authRequest.state) {
      redirectUrl.searchParams.set("state", authRequest.state);
    }
    return Response.redirect(redirectUrl.toString(), 302);
  }

  await addApprovedClient(c.env, c.req.raw, authRequest.client_id);
  const cookieHeader = await createSignedApprovalCookie(c.env, authRequest.client_id);
  const authorizeUrl = getGitHubAuthorizeUrl(c.env, c.req.raw, state);

  const headers = new Headers({
    Location: authorizeUrl,
  });
  if (cookieHeader) {
    headers.set("Set-Cookie", cookieHeader);
  }

  return new Response(null, { status: 302, headers });
});

app.get("/callback", async (c) => {
  const url = new URL(c.req.url);
  const code = url.searchParams.get("code") ?? "";
  const state = url.searchParams.get("state") ?? "";
  const oauthError = url.searchParams.get("error");

  if (oauthError) {
    return new OAuthError(400, oauthError, "GitHub OAuth authorization failed.").toResponse();
  }

  if (!code || !state) {
    return new OAuthError(
      400,
      "invalid_request",
      "Missing code or state parameter.",
    ).toResponse();
  }

  const stored = await getOAuthState(c.env, state);
  if (!stored) {
    return new OAuthError(400, "invalid_grant", "Invalid or expired OAuth state.").toResponse();
  }

  const redirectUri = new URL("/callback", c.req.url).toString();
  const [accessToken, errResponse] = await fetchUpstreamAuthToken({
    upstream_url: "https://github.com/login/oauth/access_token",
    client_id: c.env.GITHUB_CLIENT_ID,
    client_secret: c.env.GITHUB_CLIENT_SECRET,
    code,
    redirect_uri: redirectUri,
  });

  if (errResponse || !accessToken) {
    return new OAuthError(
      502,
      "bad_gateway",
      "Failed to exchange GitHub authorization code for access token.",
    ).toResponse();
  }

  const octokit = new Octokit({ auth: accessToken });
  const { data: user } = await octokit.rest.users.getAuthenticated();

  const props: Props = {
    login: user.login,
    name: user.name ?? user.login,
    email: user.email ?? "",
    accessToken,
  };

  await saveUserOAuthToken(c.env, user.login, props);

  const callbackUrl = new URL(stored.authRequest.redirect_uri);
  callbackUrl.searchParams.set("code", code);
  if (stored.authRequest.state) {
    callbackUrl.searchParams.set("state", stored.authRequest.state);
  }
  callbackUrl.searchParams.set("user", user.login);

  return Response.redirect(callbackUrl.toString(), 302);
});

app.get("/health", async (c) => {
  const login = new URL(c.req.url).searchParams.get("user");
  const tokenData = login ? await getUserOAuthToken(c.env, login) : null;
  return c.json({
    status: "ok",
    authenticated_user: tokenData?.login ?? null,
  });
});

app.all("*", async (c) => {
  const pathname = new URL(c.req.url).pathname;
  return c.json(
    {
      error: "not_found",
      message: `No route matched for ${pathname}`,
      endpoints: {
        authorize: "/authorize",
        approve: "/approve",
        callback: "/callback",
        mcp: "/mcp",
        sse: "/sse",
      },
    },
    404,
  );
});

export default app;
