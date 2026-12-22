import type { Metadata } from "next";
import { apiUrl } from "../../../lib/clerk-config";
import { ApproveClient } from "./approve-client";

export const metadata: Metadata = {
  title: "Approve request",
  description: "Review and approve a SecureAI Verify payment or bank-detail change request.",
};

export default async function ApprovePage({ params }: { params: Promise<{ token: string }> }) {
  const { token } = await params;
  return <ApproveClient apiUrl={apiUrl()} token={token} />;
}
