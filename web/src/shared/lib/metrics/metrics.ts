import client from "@prometheus-io/client";

// Route handlers are separate Next.js bundles but share this registry in one Node process.
const metricsGlobal = globalThis as typeof globalThis & {
  dreamingEnglishDefaultMetricsStarted?: boolean;
};

if (!metricsGlobal.dreamingEnglishDefaultMetricsStarted) {
  client.collectDefaultMetrics();
  metricsGlobal.dreamingEnglishDefaultMetricsStarted = true;
}

export const appEvents =
  (client.register.getSingleMetric("app_events_total") as client.Counter<"method" | "route" | "handler"> | undefined) ??
  new client.Counter({
    name: "app_events_total",
    help: "Total number of application events",
    labelNames: ["method", "route", "handler"],
  });

export const httpRequests =
  (client.register.getSingleMetric("http_requests_total") as
    | client.Counter<"method" | "route" | "status">
    | undefined) ??
  new client.Counter({
    name: "http_requests_total",
    help: "Completed application API requests",
    labelNames: ["method", "route", "status"],
  });

export const httpRequestDuration =
  (client.register.getSingleMetric("http_request_duration_seconds") as
    | client.Histogram<"method" | "route" | "status">
    | undefined) ??
  new client.Histogram({
    name: "http_request_duration_seconds",
    help: "Application API request duration in seconds",
    labelNames: ["method", "route", "status"],
    buckets: [0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10],
  });
