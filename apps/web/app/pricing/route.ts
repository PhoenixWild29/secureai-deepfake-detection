import { NextResponse } from "next/server";

/** Match the public Worker: /pricing → /#pricing. */
export function GET() {
  return new NextResponse(null, {
    status: 301,
    headers: { Location: "/#pricing" },
  });
}
