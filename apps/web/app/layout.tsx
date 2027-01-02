import { ClerkProvider } from "@clerk/nextjs";
import type { Metadata } from "next";
import type { ReactNode } from "react";
import { apiUrl, clerkEnabled } from "../lib/clerk-config";
import { ShellChrome } from "./app-nav";
import { LegalAcceptanceRecorder } from "./legal-acceptance-recorder";
import { WorkspaceProvider } from "./workspace";
import "./globals.css";

export const metadata: Metadata = {
  title: {
    default: "SecureAI Verify",
    template: "%s · SecureAI Verify",
  },
  description:
    "One-tap passkey approval for payment and vendor bank-detail changes. On paid plans, keep a signed record.",
};

function Shell({
  children,
  mode,
  api,
}: {
  children: ReactNode;
  mode: "clerk" | "dev" | "off";
  api: string;
}) {
  return (
    <WorkspaceProvider>
      <ShellChrome mode={mode} api={api}>
        {children}
      </ShellChrome>
    </WorkspaceProvider>
  );
}

export default function RootLayout({ children }: { children: ReactNode }) {
  const enabled = clerkEnabled();
  const dev = process.env.NEXT_PUBLIC_AUTH_MODE === "dev";
  const mode = enabled ? "clerk" : dev ? "dev" : "off";
  const shell = (
    <Shell mode={mode} api={apiUrl()}>
      {children}
    </Shell>
  );
  return (
    <html lang="en">
      <body>
        <div className="shell">
          {enabled ? (
            <ClerkProvider signInUrl="/sign-in" signUpUrl="/sign-up">
              <LegalAcceptanceRecorder />
              {shell}
            </ClerkProvider>
          ) : (
            shell
          )}
        </div>
      </body>
    </html>
  );
}
