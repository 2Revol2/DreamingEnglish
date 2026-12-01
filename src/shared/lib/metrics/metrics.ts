import client from "@prometheus-io/client";

// Automatically collect Node.js metrics
client.collectDefaultMetrics();

// Custom metric: count application events
export const appEvents = new client.Counter({
  name: "app_events_total",
  help: "Total number of application events",
  labelNames: ["event"],
});
