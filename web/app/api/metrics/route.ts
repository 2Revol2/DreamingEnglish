import client from "@prometheus-io/client";
import "@/shared/lib/metrics/metrics";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function GET() {
  const metrics = await client.register.metrics();

  return new Response(metrics, {
    headers: {
      "Content-Type": client.register.contentType,
    },
  });
}
