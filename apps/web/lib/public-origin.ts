/**
 * Public browser origin for Verify when the app sits behind a reverse proxy
 * that forwards to the Railway host (Host / x-forwarded-* may be the upstream).
 *
 * Clerk builds absolute redirect_url values from x-forwarded-host ?? Host.
 * Set PUBLIC_APP_URL to the browser-facing origin (for example
 * https://verify.secureai.dev) so those redirects stay on that host.
 * Leave unset for direct local serving.
 */
export function parsePublicAppUrl(raw: string | undefined | null): URL | null {
  const value = raw?.trim();
  if (!value) {
    return null;
  }
  try {
    const url = new URL(value);
    if (url.protocol !== "http:" && url.protocol !== "https:") {
      return null;
    }
    if (!url.hostname) {
      return null;
    }
    return new URL(url.origin);
  } catch {
    return null;
  }
}

/** Override forwarded host/proto so Clerk's clerkUrl uses the public origin. */
export function applyPublicOriginHeaders(headers: Headers, publicOrigin: URL): Headers {
  const next = new Headers(headers);
  next.set("x-forwarded-host", publicOrigin.host);
  next.set("x-forwarded-proto", publicOrigin.protocol.replace(/:$/, ""));
  return next;
}

function rewriteIfUpstreamHost(value: string, publicOrigin: URL, upstreamHosts: Set<string>): string {
  try {
    const url = new URL(value, publicOrigin);
    if (!upstreamHosts.has(url.host.toLowerCase())) {
      return value;
    }
    return new URL(`${url.pathname}${url.search}${url.hash}`, publicOrigin).toString();
  } catch {
    return value;
  }
}

/**
 * Rewrite Location (and nested redirect_url) when they still point at the
 * upstream Railway host so the browser stays on the public origin.
 */
export function rewriteLocationForPublicOrigin(
  location: string,
  publicOrigin: URL,
  upstreamHosts: Iterable<string>,
): string {
  const hosts = new Set(
    [...upstreamHosts].map((host) => host.trim().toLowerCase()).filter(Boolean),
  );
  hosts.delete(publicOrigin.host.toLowerCase());
  if (hosts.size === 0) {
    return location;
  }

  let loc: URL;
  try {
    loc = new URL(location, publicOrigin);
  } catch {
    return location;
  }

  for (const key of ["redirect_url", "redirect_uri", "return_back_url"] as const) {
    const current = loc.searchParams.get(key);
    if (current) {
      loc.searchParams.set(key, rewriteIfUpstreamHost(current, publicOrigin, hosts));
    }
  }

  if (hosts.has(loc.host.toLowerCase())) {
    return new URL(`${loc.pathname}${loc.search}${loc.hash}`, publicOrigin).toString();
  }
  return loc.toString();
}
