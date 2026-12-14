import { apiUrl } from "../../../lib/clerk-config";
import { EnrollClient } from "./enroll-client";

export default async function EnrollPage({ params }: { params: Promise<{ token: string }> }) {
  const { token } = await params;
  return <EnrollClient apiUrl={apiUrl()} token={token} />;
}
