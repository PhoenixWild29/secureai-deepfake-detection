import type { Metadata } from "next";
import { apiUrl } from "../../../lib/clerk-config";
import { EnrollClient } from "./enroll-client";

export const metadata: Metadata = {
  title: "Enroll passkey",
  description: "Create a SecureAI Verify passkey to approve payment and bank-detail requests.",
};

export default async function EnrollPage({ params }: { params: Promise<{ token: string }> }) {
  const { token } = await params;
  return <EnrollClient apiUrl={apiUrl()} token={token} />;
}
