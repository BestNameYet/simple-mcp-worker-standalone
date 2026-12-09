import type { Context } from "hono";

export interface AuthRequest {
  response_type: string;
  client_id: string;
  redirect_uri: string;
  scope: string;
  state: string;
}

export interface OAuthTokenRequest {
  grant_type?: string;
  code?: string;
  redirect_uri?: string;
  client_id?: string;
  client_secret?: string;
  code_verifier?: string;
  refresh_token?: string;
}

export class OAuthError extends Error {
  status: number;
  code: string;
  description: string;

  constructor(status: number, code: string, description: string) {
    super(description);
    this.name = "OAuthError";
    this.status = status;
    this.code = code;
    this.description = description;
  }

  toResponse(): Response {
    return new Response(
      JSON.stringify({
        error: this.code,
        error_description: this.description,
      }),
      {
        status: this.status,
        headers: {
          "Content-Type": "application/json;charset=UTF-8",
          "Cache-Control": "no-store",
        },
      },
    );
  }
}

export function sanitizeText(input: unknown, maxLength = 256): string {
  if (typeof input !== "string") {
    return "";
  }
  return input.replace(/[\u0000-\u001F\u007F]/g, "").trim().slice(0, maxLength);
}

export function getUpstreamAuthorizeUrl(params: {
  upstream_url: string;
  client_id: string;
  scope: string;
  redirect_uri: string;
  state: string;
}): string {
  const target = new URL(params.upstream_url);
  target.searchParams.set("client_id", params.client_id);
  target.searchParams.set("redirect_uri", params.redirect_uri);
  target.searchParams.set("scope", params.scope);
  target.searchParams.set("state", params.state);
  return target.toString();
}

export async function fetchUpstreamAuthToken(params: {
  client_id: string;
  client_secret: string;
  code: string;
  redirect_uri: string;
  upstream_url: string;
}): Promise<[string | null, Response | null]> {
  try {
    const response = await fetch(params.upstream_url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify({
        client_id: params.client_id,
        client_secret: params.client_secret,
        code: params.code,
        redirect_uri: params.redirect_uri,
      }),
    });

    if (!response.ok) {
      return [null, response];
    }

    const contentType = response.headers.get("content-type") ?? "";
    let accessToken: string | undefined;

    if (contentType.includes("application/json")) {
      const json = (await response.json()) as { access_token?: unknown };
      if (typeof json.access_token === "string") {
        accessToken = json.access_token;
      }
    } else {
      const text = await response.text();
      const parsed = new URLSearchParams(text);
      const token = parsed.get("access_token");
      if (token) {
        accessToken = token;
      } else {
        try {
          const json = JSON.parse(text) as { access_token?: unknown };
          if (typeof json.access_token === "string") {
            accessToken = json.access_token;
          }
        } catch {
          accessToken = undefined;
        }
      }
    }

    if (!accessToken) {
      return [null, response];
    }

    return [accessToken, null];
  } catch {
    return [null, null];
  }
}

export async function parseRedirectCFResponse(
  request: Request | Context,
): Promise<{ parsed: OAuthTokenRequest; response: Response | null }> {
  const req = "req" in request ? request.req.raw : request;
  const contentType = req.headers.get("content-type") ?? "";
  let parsed: OAuthTokenRequest = {};

  try {
    if (contentType.includes("application/json")) {
      const body = (await req.json()) as Record<string, unknown>;
      parsed = {
        grant_type: sanitizeText(body.grant_type),
        code: sanitizeText(body.code),
        redirect_uri: sanitizeText(body.redirect_uri),
        client_id: sanitizeText(body.client_id),
        client_secret: sanitizeText(body.client_secret),
        code_verifier: sanitizeText(body.code_verifier),
        refresh_token: sanitizeText(body.refresh_token),
      };
    } else {
      const rawText = await req.text();
      const formParams = new URLSearchParams(rawText);
      parsed = {
        grant_type: sanitizeText(formParams.get("grant_type")),
        code: sanitizeText(formParams.get("code")),
        redirect_uri: sanitizeText(formParams.get("redirect_uri")),
        client_id: sanitizeText(formParams.get("client_id")),
        client_secret: sanitizeText(formParams.get("client_secret")),
        code_verifier: sanitizeText(formParams.get("code_verifier")),
        refresh_token: sanitizeText(formParams.get("refresh_token")),
      };
    }
  } catch {
    return {
      parsed: {},
      response: new OAuthError(
        400,
        "invalid_request",
        "Unable to parse token request body.",
      ).toResponse(),
    };
  }

  return { parsed, response: null };
}
