import type { Props } from "./github-handler";
import {
  OAuthError,
  parseRedirectCFResponse,
  sanitizeText,
  type AuthRequest,
} from "./utils";

export interface ClientInfo {
  clientId: string;
  name: string;
  redirectUris: string[];
}

export interface StoredOAuthState {
  authRequest: AuthRequest;
  clientName: string;
  createdAt: number;
}

interface EnvWithOAuth {
  OAUTH_KV?: KVNamespace;
  COOKIE_ENCRYPTION_KEY?: string;
  GITHUB_CLIENT_ID?: string;
  MCP_RESOURCE?: string;
}

const APPROVAL_COOKIE_NAME = "mcp_approved_clients";

function parseCookies(cookieHeader: string | null): Record<string, string> {
  if (!cookieHeader) {
    return {};
  }
  const cookies: Record<string, string> = {};
  for (const part of cookieHeader.split(";")) {
    const idx = part.indexOf("=");
    if (idx <= 0) {
      continue;
    }
    const key = part.slice(0, idx).trim();
    const val = part.slice(idx + 1).trim();
    if (key) {
      cookies[key] = decodeURIComponent(val);
    }
  }
  return cookies;
}

async function signValue(secret: string, value: string): Promise<string> {
  const encoder = new TextEncoder();
  const key = await crypto.subtle.importKey(
    "raw",
    encoder.encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  const signature = await crypto.subtle.sign("HMAC", key, encoder.encode(value));
  const hex = Array.from(new Uint8Array(signature))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
  return `${value}.${hex}`;
}

async function verifySignedValue(secret: string, signed: string): Promise<string | null> {
  const dotIdx = signed.lastIndexOf(".");
  if (dotIdx <= 0) {
    return null;
  }
  const value = signed.slice(0, dotIdx);
  const expected = await signValue(secret, value);
  if (expected.length !== signed.length) {
    return null;
  }
  let diff = 0;
  for (let i = 0; i < expected.length; i++) {
    diff |= expected.charCodeAt(i) ^ signed.charCodeAt(i);
  }
  return diff === 0 ? value : null;
}

export async function validateOAuthClient(
  env: unknown,
  clientId: string,
  redirectUri: string,
): Promise<ClientInfo | null> {
  const cleanClientId = sanitizeText(clientId, 128);
  const cleanRedirectUri = sanitizeText(redirectUri, 512);
  if (!cleanClientId || !cleanRedirectUri) {
    return null;
  }

  let parsedUrl: URL;
  try {
    parsedUrl = new URL(cleanRedirectUri);
  } catch {
    return null;
  }

  const kv = (env as EnvWithOAuth)?.OAUTH_KV;
  if (kv) {
    const raw = await kv.get(`oauth_client:${cleanClientId}`);
    if (raw) {
      try {
        const stored = JSON.parse(raw) as ClientInfo;
        if (
          Array.isArray(stored.redirectUris) &&
          stored.redirectUris.includes(cleanRedirectUri)
        ) {
          return stored;
        }
        return null;
      } catch {
        return null;
      }
    }
  }

  const isLocalhost =
    parsedUrl.hostname === "localhost" || parsedUrl.hostname === "127.0.0.1";
  const isHttps = parsedUrl.protocol === "https:";
  if (!isHttps && !isLocalhost) {
    return null;
  }

  return {
    clientId: cleanClientId,
    name: cleanClientId,
    redirectUris: [cleanRedirectUri],
  };
}

export async function createOAuthState(
  env: unknown,
  payload: Omit<StoredOAuthState, "createdAt">,
): Promise<string> {
  const stateId = crypto.randomUUID();
  const record: StoredOAuthState = {
    ...payload,
    createdAt: Date.now(),
  };
  const kv = (env as EnvWithOAuth)?.OAUTH_KV;
  if (kv) {
    await kv.put(`oauth_state:${stateId}`, JSON.stringify(record), {
      expirationTtl: 600,
    });
  }
  return stateId;
}

export async function getOAuthState(
  env: unknown,
  stateId: string,
): Promise<StoredOAuthState | null> {
  const cleanState = sanitizeText(stateId, 128);
  if (!cleanState) {
    return null;
  }
  const kv = (env as EnvWithOAuth)?.OAUTH_KV;
  if (!kv) {
    return null;
  }
  const raw = await kv.get(`oauth_state:${cleanState}`);
  if (!raw) {
    return null;
  }
  try {
    return JSON.parse(raw) as StoredOAuthState;
  } catch {
    return null;
  }
}

export async function createSignedApprovalCookie(
  env: unknown,
  clientId: string,
): Promise<string | null> {
  const secret = (env as EnvWithOAuth)?.COOKIE_ENCRYPTION_KEY;
  if (!secret || !clientId) {
    return null;
  }
  const encodedPayload = btoa(JSON.stringify([sanitizeText(clientId, 128)]));
  const signed = await signValue(secret, encodedPayload);
  return `${APPROVAL_COOKIE_NAME}=${encodeURIComponent(signed)}; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=2592000`;
}

export async function isClientApproved(
  env: unknown,
  request: Request,
  clientId: string,
): Promise<boolean> {
  const secret = (env as EnvWithOAuth)?.COOKIE_ENCRYPTION_KEY;
  if (!secret || !clientId) {
    return false;
  }
  const cookies = parseCookies(request.headers.get("cookie"));
  const rawCookie = cookies[APPROVAL_COOKIE_NAME];
  if (!rawCookie) {
    return false;
  }
  const verifiedPayload = await verifySignedValue(secret, rawCookie);
  if (!verifiedPayload) {
    return false;
  }
  try {
    const approvedList = JSON.parse(atob(verifiedPayload)) as unknown;
    return Array.isArray(approvedList) && approvedList.includes(clientId);
  } catch {
    return false;
  }
}

export async function addApprovedClient(
  env: unknown,
  request: Request,
  clientId: string,
): Promise<string[]> {
  const cleanClientId = sanitizeText(clientId, 128);
  const list = new Set<string>();
  const secret = (env as EnvWithOAuth)?.COOKIE_ENCRYPTION_KEY;
  if (secret) {
    const cookies = parseCookies(request.headers.get("cookie"));
    const rawCookie = cookies[APPROVAL_COOKIE_NAME];
    if (rawCookie) {
      const verified = await verifySignedValue(secret, rawCookie);
      if (verified) {
        try {
          const prev = JSON.parse(atob(verified)) as unknown;
          if (Array.isArray(prev)) {
            for (const item of prev) {
              if (typeof item === "string" && item) {
                list.add(item);
              }
            }
          }
        } catch {
          // Ignore malformed prior cookie payload
        }
      }
    }
  }
  if (cleanClientId) {
    list.add(cleanClientId);
  }
  return Array.from(list);
}

export function renderApprovalDialog(
  _request: Request,
  params: {
    clientId: string;
    clientName: string;
    redirectUri: string;
    scope: string;
    state: string;
  },
): Response {
  const escapeHtml = (s: string) =>
    s
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");

  const html = `<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>Authorize MCP Client</title>
</head>
<body>
  <h1>Authorize ${escapeHtml(params.clientName)}</h1>
  <p>Client ID: <code>${escapeHtml(params.clientId)}</code></p>
  <p>Requested Scope: <code>${escapeHtml(params.scope || "read:user")}</code></p>
  <p>Redirect URI: <code>${escapeHtml(params.redirectUri)}</code></p>
  <form method="POST" action="/approve">
    <input type="hidden" name="state" value="${escapeHtml(params.state)}" />
    <button type="submit" name="decision" value="approve">Approve</button>
    <button type="submit" name="decision" value="deny">Deny</button>
  </form>
</body>
</html>`;

  return new Response(html, {
    status: 200,
    headers: {
      "Content-Type": "text/html;charset=UTF-8",
      "Cache-Control": "no-store",
    },
  });
}

export async function saveUserOAuthToken(
  env: unknown,
  userId: string,
  props: Props,
): Promise<void> {
  const cleanUserId = sanitizeText(userId, 128);
  const kv = (env as EnvWithOAuth)?.OAUTH_KV;
  if (!kv || !cleanUserId) {
    return;
  }
  await kv.put(`oauth_user:${cleanUserId}`, JSON.stringify(props), {
    expirationTtl: 86400 * 7,
  });
}

export async function getUserOAuthToken(
  env: unknown,
  userId: string,
): Promise<Props | null> {
  const cleanUserId = sanitizeText(userId, 128);
  const kv = (env as EnvWithOAuth)?.OAUTH_KV;
  if (!kv || !cleanUserId) {
    return null;
  }
  const raw = await kv.get(`oauth_user:${cleanUserId}`);
  if (!raw) {
    return null;
  }
  try {
    return JSON.parse(raw) as Props;
  } catch {
    return null;
  }
}

export async function handleDiscovery(request: Request, env: Env, _ctx: ExecutionContext): Promise<Response> {
  const url = new URL(request.url);
  const origin = url.origin;
  const resource = (env as EnvWithOAuth)?.MCP_RESOURCE || `${origin}/mcp`;

  if (url.pathname === "/.well-known/oauth-authorization-server") {
    return new Response(
      JSON.stringify({
        issuer: origin,
        authorization_endpoint: `${origin}/authorize`,
        token_endpoint: `${origin}/token`,
        response_types_supported: ["code"],
        grant_types_supported: ["authorization_code"],
        code_challenge_methods_supported: ["S256"],
      }),
      {
        status: 200,
        headers: {
          "Content-Type": "application/json;charset=UTF-8",
        },
      },
    );
  }

  return new Response(
    JSON.stringify({
      resource,
      authorization_servers: [origin],
      scopes_supported: ["read:user", "user:email"],
    }),
    {
      status: 200,
      headers: {
        "Content-Type": "application/json;charset=UTF-8",
      },
    },
  );
}

export async function handleClientAuthorization(
  request: Request,
  _env: Env,
  _ctx: ExecutionContext,
): Promise<Response> {
  const url = new URL(request.url);
  const clientId = sanitizeText(url.searchParams.get("client_id"), 128);
  const redirectUri = sanitizeText(url.searchParams.get("redirect_uri"), 512);
  const state = sanitizeText(url.searchParams.get("state"), 256);

  if (!clientId || !redirectUri) {
    return new OAuthError(
      400,
      "invalid_request",
      "client_id and redirect_uri are required.",
    ).toResponse();
  }

  const target = new URL("/authorize", request.url);
  target.searchParams.set("response_type", "code");
  target.searchParams.set("client_id", clientId);
  target.searchParams.set("redirect_uri", redirectUri);
  target.searchParams.set("scope", sanitizeText(url.searchParams.get("scope"), 256) || "read:user");
  if (state) {
    target.searchParams.set("state", state);
  }

  return Response.redirect(target.toString(), 302);
}

export async function handleApproval(
  request: Request,
  env: Env,
  _ctx: ExecutionContext,
): Promise<Response> {
  const formData = await request.formData();
  const state = sanitizeText(formData.get("state"), 128);
  const decision = sanitizeText(formData.get("decision"), 32) || "deny";

  const stored = await getOAuthState(env, state);
  if (!stored) {
    return new OAuthError(400, "invalid_grant", "Invalid or expired OAuth state.").toResponse();
  }

  if (decision !== "approve") {
    const denied = new URL(stored.authRequest.redirect_uri);
    denied.searchParams.set("error", "access_denied");
    if (stored.authRequest.state) {
      denied.searchParams.set("state", stored.authRequest.state);
    }
    return Response.redirect(denied.toString(), 302);
  }

  const cookieHeader = await createSignedApprovalCookie(env, stored.authRequest.client_id);
  const authorizeUrl = new URL("/authorize", request.url);
  authorizeUrl.searchParams.set("response_type", "code");
  authorizeUrl.searchParams.set("client_id", stored.authRequest.client_id);
  authorizeUrl.searchParams.set("redirect_uri", stored.authRequest.redirect_uri);
  authorizeUrl.searchParams.set("scope", stored.authRequest.scope || "read:user");
  authorizeUrl.searchParams.set("state", state);

  const headers = new Headers({ Location: authorizeUrl.toString() });
  if (cookieHeader) {
    headers.set("Set-Cookie", cookieHeader);
  }
  return new Response(null, { status: 302, headers });
}

export async function handleToken(
  request: Request,
  env: Env,
  _ctx: ExecutionContext,
): Promise<Response> {
  const { parsed, response } = await parseRedirectCFResponse(request);
  if (response) {
    return response;
  }

  if (parsed.grant_type !== "authorization_code") {
    return new OAuthError(
      400,
      "unsupported_grant_type",
      "Only grant_type=authorization_code is supported.",
    ).toResponse();
  }

  if (!parsed.code) {
    return new OAuthError(400, "invalid_request", "Missing authorization code.").toResponse();
  }

  const kv = (env as EnvWithOAuth)?.OAUTH_KV;
  let tokenValue = parsed.code;
  if (kv) {
    const storedUser = await kv.get(`oauth_code:${parsed.code}`);
    if (storedUser) {
      tokenValue = storedUser;
    }
  }

  return new Response(
    JSON.stringify({
      access_token: tokenValue,
      token_type: "bearer",
      scope: "read:user user:email",
    }),
    {
      status: 200,
      headers: {
        "Content-Type": "application/json;charset=UTF-8",
        "Cache-Control": "no-store",
      },
    },
  );
}

export async function clientAuth(
  request: Request,
  env: Env,
  _ctx: ExecutionContext,
): Promise<Response | null> {
  const authHeader = request.headers.get("Authorization") ?? "";
  if (authHeader.startsWith("Bearer ")) {
    const token = authHeader.slice("Bearer ".length).trim();
    if (token) {
      return null;
    }
  }

  const url = new URL(request.url);
  const resourceMetadataUrl = `${url.origin}/.well-known/oauth-protected-resource`;

  return new Response(
    JSON.stringify({
      error: "unauthorized",
      error_description: "Valid Bearer token required.",
    }),
    {
      status: 401,
      headers: {
        "Content-Type": "application/json;charset=UTF-8",
        "WWW-Authenticate": `Bearer resource_metadata="${resourceMetadataUrl}"`,
      },
    },
  );
}
