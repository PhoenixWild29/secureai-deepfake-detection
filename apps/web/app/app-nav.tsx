"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";
import { AuthButtons } from "./auth-buttons";
import { WorkspaceSwitcher } from "./workspace";

export function AppNav({
  mode,
  api,
}: {
  mode: "clerk" | "dev" | "off";
  api: string;
}) {
  const pathname = usePathname() || "";
  if (pathname.startsWith("/v/") || pathname.startsWith("/enroll/")) {
    return (
      <nav className="nav nav-public">
        <strong>SecureAI Verify</strong>
      </nav>
    );
  }
  return (
    <nav className="nav">
      <strong>SecureAI</strong>
      <Link href="/">Home</Link>
      <Link href="/upload">Upload</Link>
      <Link href="/jobs">History</Link>
      <Link href="/verify">Verify</Link>
      <Link href="/billing">Billing</Link>
      <Link href="/webhooks">Webhooks</Link>
      <Link href="/keys">API keys</Link>
      <Link href="/docs">Docs</Link>
      {mode === "off" ? null : <WorkspaceSwitcher mode={mode} apiUrl={api} />}
      {mode === "clerk" ? <AuthButtons /> : null}
    </nav>
  );
}

export function AppFooter() {
  const pathname = usePathname() || "";
  if (pathname.startsWith("/v/") || pathname.startsWith("/enroll/")) {
    return null;
  }
  return (
    <footer className="footer">
      <Link href="/docs">How detection works</Link>
      <Link href="/privacy">Privacy</Link>
      <Link href="/terms">Terms</Link>
    </footer>
  );
}

export function ShellChrome({
  children,
  mode,
  api,
}: {
  children: ReactNode;
  mode: "clerk" | "dev" | "off";
  api: string;
}) {
  return (
    <>
      <AppNav mode={mode} api={api} />
      {children}
      <AppFooter />
    </>
  );
}
