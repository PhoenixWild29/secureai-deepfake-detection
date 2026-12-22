import assert from "node:assert/strict";
import test from "node:test";

import {
  applyPublicOriginHeaders,
  parsePublicAppUrl,
  rewriteLocationForPublicOrigin,
} from "./public-origin.ts";

test("parsePublicAppUrl accepts http(s) origins and strips paths", () => {
  assert.equal(parsePublicAppUrl(undefined), null);
  assert.equal(parsePublicAppUrl(""), null);
  assert.equal(parsePublicAppUrl("not a url"), null);
  assert.equal(parsePublicAppUrl("ftp://verify.secureai.dev"), null);
  assert.equal(
    parsePublicAppUrl("https://verify.secureai.dev/verify")?.origin,
    "https://verify.secureai.dev",
  );
  assert.equal(parsePublicAppUrl(" http://localhost:3000 ")?.origin, "http://localhost:3000");
});

test("applyPublicOriginHeaders sets forwarded host and proto", () => {
  const headers = applyPublicOriginHeaders(
    new Headers({ host: "verify-web-production.up.railway.app" }),
    new URL("https://verify.secureai.dev"),
  );
  assert.equal(headers.get("x-forwarded-host"), "verify.secureai.dev");
  assert.equal(headers.get("x-forwarded-proto"), "https");
  assert.equal(headers.get("host"), "verify-web-production.up.railway.app");
});

test("rewriteLocationForPublicOrigin rewrites Railway Location and redirect_url", () => {
  const publicOrigin = new URL("https://verify.secureai.dev");
  const upstream = ["verify-web-production.up.railway.app"];
  const location =
    "https://verify-web-production.up.railway.app/sign-in?redirect_url=" +
    encodeURIComponent("https://verify-web-production.up.railway.app/verify");
  const rewritten = rewriteLocationForPublicOrigin(location, publicOrigin, upstream);
  assert.equal(
    rewritten,
    "https://verify.secureai.dev/sign-in?redirect_url=" +
      encodeURIComponent("https://verify.secureai.dev/verify"),
  );
});

test("rewriteLocationForPublicOrigin rewrites nested redirect_url when Location is already public", () => {
  const publicOrigin = new URL("https://verify.secureai.dev");
  const location =
    "https://verify.secureai.dev/sign-in?redirect_url=" +
    encodeURIComponent("https://verify-web-production.up.railway.app/verify?x=1");
  const rewritten = rewriteLocationForPublicOrigin(location, publicOrigin, [
    "verify-web-production.up.railway.app",
  ]);
  assert.equal(
    rewritten,
    "https://verify.secureai.dev/sign-in?redirect_url=" +
      encodeURIComponent("https://verify.secureai.dev/verify?x=1"),
  );
});

test("rewriteLocationForPublicOrigin leaves unrelated hosts alone", () => {
  const publicOrigin = new URL("https://verify.secureai.dev");
  const location =
    "https://accounts.example.clerk.accounts.dev/sign-in?redirect_url=" +
    encodeURIComponent("https://other.example/callback");
  assert.equal(
    rewriteLocationForPublicOrigin(location, publicOrigin, [
      "verify-web-production.up.railway.app",
    ]),
    location,
  );
});

test("rewriteLocationForPublicOrigin is a no-op when upstream is the public host", () => {
  const publicOrigin = new URL("http://localhost:3000");
  const location = "http://localhost:3000/sign-in?redirect_url=http%3A%2F%2Flocalhost%3A3000%2Fverify";
  assert.equal(
    rewriteLocationForPublicOrigin(location, publicOrigin, ["localhost:3000"]),
    location,
  );
});
