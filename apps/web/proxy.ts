import { clerkMiddleware } from "@clerk/nextjs/server";
import { NextRequest, NextResponse } from "next/server";
import type { NextFetchEvent } from "next/server";

import {
  applyPublicOriginHeaders,
  parsePublicAppUrl,
  rewriteLocationForPublicOrigin,
} from "./lib/public-origin";

const clerk = clerkMiddleware();

function upstreamHosts(request: NextRequest): string[] {
  const hosts: string[] = [];
  const headerHost = request.headers.get("host");
  if (headerHost) {
    hosts.push(headerHost);
  }
  try {
    hosts.push(new URL(request.url).host);
  } catch {
    // ignore malformed request.url
  }
  const railwayDomain = process.env.RAILWAY_PUBLIC_DOMAIN?.trim();
  if (railwayDomain) {
    hosts.push(railwayDomain);
  }
  const railwayStatic = process.env.RAILWAY_STATIC_URL?.trim();
  if (railwayStatic) {
    try {
      const withScheme = railwayStatic.includes("://") ? railwayStatic : `https://${railwayStatic}`;
      hosts.push(new URL(withScheme).host);
    } catch {
      // ignore malformed Railway static URL
    }
  }
  return hosts;
}

function requestWithPublicOrigin(request: NextRequest): NextRequest {
  const publicOrigin = parsePublicAppUrl(process.env.PUBLIC_APP_URL);
  if (!publicOrigin) {
    return request;
  }
  return new NextRequest(request, {
    headers: applyPublicOriginHeaders(request.headers, publicOrigin),
  });
}

function rewriteAuthRedirectResponse(
  result: Awaited<ReturnType<typeof clerk>>,
  request: NextRequest,
) {
  if (!(result instanceof Response)) {
    return result;
  }
  const publicOrigin = parsePublicAppUrl(process.env.PUBLIC_APP_URL);
  if (!publicOrigin) {
    return result;
  }
  const location = result.headers.get("location");
  if (!location) {
    return result;
  }
  const rewritten = rewriteLocationForPublicOrigin(location, publicOrigin, upstreamHosts(request));
  if (rewritten === location) {
    return result;
  }
  const headers = new Headers(result.headers);
  headers.set("location", rewritten);
  return new NextResponse(result.body, {
    status: result.status,
    statusText: result.statusText,
    headers,
  });
}

/**
 * When Clerk keys are unset, pass the request through unchanged.
 * Do not copy caller headers onto the forwarded request.
 * When both keys are set, Clerk attaches the session for protected pages.
 *
 * Behind verify.secureai.dev the Worker strips Host, so Next sees the Railway
 * host. PUBLIC_APP_URL restores the browser origin for Clerk redirect_url
 * values (and Location rewriting) without changing Cloudflare.
 */
export async function proxy(request: NextRequest, event: NextFetchEvent) {
  if (!process.env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY || !process.env.CLERK_SECRET_KEY) {
    return NextResponse.next();
  }
  const scoped = requestWithPublicOrigin(request);
  const result = await clerk(scoped, event);
  return rewriteAuthRedirectResponse(result, request);
}

export const config = {
  matcher: [
    "/upload",
    "/upload/:path*",
    "/jobs",
    "/jobs/:path*",
    "/verify",
    "/verify/:path*",
    "/billing",
    "/billing/:path*",
    "/sign-in",
    "/sign-in/:path*",
    "/sign-up",
    "/sign-up/:path*",
  ],
};
