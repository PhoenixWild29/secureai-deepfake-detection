import { apiUrl } from "../../../lib/clerk-config";
import { ApproveClient } from "./approve-client";

export default async function ApprovePage({ params }: { params: Promise<{ token: string }> }) {
  const { token } = await params;
  return <ApproveClient apiUrl={apiUrl()} token={token} />;
}
