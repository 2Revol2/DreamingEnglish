import { httpRequestDuration, httpRequests } from "./metrics";
import type { NextRequest } from "next/server";

export function withHttpMetrics<TArgs extends [NextRequest, ...unknown[]]>(
  route: string,
  handler: (...args: TArgs) => Promise<Response>,
) {
  return async (...args: TArgs): Promise<Response> => {
    const started = process.hrtime.bigint();
    let status = 500;

    try {
      const response = await handler(...args);
      status = response.status;
      return response;
    } finally {
      const labels = { method: args[0].method, route, status: String(status) };
      httpRequests.inc(labels);
      httpRequestDuration.observe(labels, Number(process.hrtime.bigint() - started) / 1e9);
    }
  };
}
