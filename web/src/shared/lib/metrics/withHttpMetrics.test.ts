import { describe, expect, it } from "vitest";
import { httpRequestDuration, httpRequests } from "./metrics";
import { withHttpMetrics } from "./withHttpMetrics";
import type { NextRequest } from "next/server";

describe("withHttpMetrics", () => {
  it("records the returned status and duration, including server errors", async () => {
    const request = new Request("http://localhost/api/monitoring-test") as NextRequest;
    const route = "/api/monitoring-test";
    const ok = withHttpMetrics(route, async () => new Response(null, { status: 200 }));
    const unavailable = withHttpMetrics(route, async () => new Response(null, { status: 503 }));
    const throws = withHttpMetrics(route, async () => {
      throw new Error("unexpected failure");
    });

    expect((await ok(request)).status).toBe(200);
    expect((await unavailable(request)).status).toBe(503);
    await expect(throws(request)).rejects.toThrow("unexpected failure");

    const requests = (await httpRequests.get()).values;
    for (const status of ["200", "503", "500"]) {
      expect(requests).toEqual(
        expect.arrayContaining([
          expect.objectContaining({
            labels: { method: "GET", route, status },
            value: 1,
          }),
        ]),
      );
    }

    const durations = (await httpRequestDuration.get()).values;
    expect(
      durations.filter(
        (sample) =>
          sample.metricName === "http_request_duration_seconds_count" &&
          "route" in sample.labels &&
          sample.labels.route === route,
      ),
    ).toHaveLength(3);
  });
});
