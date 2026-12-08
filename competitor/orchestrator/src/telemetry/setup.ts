import { trace, type Tracer } from "@opentelemetry/api";
import { OTLPTraceExporter } from "@opentelemetry/exporter-trace-otlp-proto";
import { NodeSDK } from "@opentelemetry/sdk-node";
import { BatchSpanProcessor } from "@opentelemetry/sdk-trace";

const INSTRUMENTATION_NAME = "competitor-tracker-pi-agent";
const INSTRUMENTATION_VERSION = "0.1.0";

export interface SetupTracingOptions {
  /** Test hook: construct the SDK without registering a global provider. */
  startSdk?: boolean;
}

export interface TracingHandle {
  readonly tracer: Tracer;
  /** Exports buffered spans now without stopping the SDK. */
  flush(): Promise<void>;
  shutdown(): Promise<void>;
}

// Kept on globalThis so a Pi `/reload` that re-imports this module reuses the registered SDK
// instead of starting a second global provider.
const HANDLE_KEY = Symbol.for("competitor-tracker.otel.tracing-handle");
const store = globalThis as Record<symbol, TracingHandle | undefined>;

export function setupTracing(options: SetupTracingOptions = {}): TracingHandle {
  const existing = store[HANDLE_KEY];
  if (existing) return existing;

  const exporter = new OTLPTraceExporter();
  const processor = new BatchSpanProcessor({ exporter });
  const sdk = new NodeSDK({ spanProcessors: [processor] });
  let stopped = false;

  if (options.startSdk !== false) {
    sdk.start();
  }

  const handle: TracingHandle = {
    tracer: trace.getTracer(INSTRUMENTATION_NAME, INSTRUMENTATION_VERSION),
    async flush(): Promise<void> {
      if (!stopped) await processor.forceFlush();
    },
    async shutdown(): Promise<void> {
      if (stopped) return;
      stopped = true;
      if (store[HANDLE_KEY] === handle) store[HANDLE_KEY] = undefined;
      try {
        await processor.forceFlush();
      } finally {
        await sdk.shutdown();
      }
    },
  };

  store[HANDLE_KEY] = handle;
  return handle;
}

export async function shutdown(): Promise<void> {
  await store[HANDLE_KEY]?.shutdown();
}

/** Test-only state reset; callers must shut down the active handle first. */
export function resetTracingForTest(): void {
  store[HANDLE_KEY] = undefined;
}
