import assert from "node:assert/strict";
import { createServer } from "node:http";
import test from "node:test";

import { SpanKind } from "@opentelemetry/api";

import { resetTracingForTest, setupTracing } from "../src/telemetry/setup.js";

test("exports a protobuf trace to an OTLP HTTP endpoint before shutdown", async () => {
  let resolveRequest!: (value: { path: string; contentType: string; bytes: number }) => void;
  const received = new Promise<{ path: string; contentType: string; bytes: number }>((resolve) => {
    resolveRequest = resolve;
  });
  const server = createServer((request, response) => {
    const chunks: Buffer[] = [];
    request.on("data", (chunk: Buffer) => chunks.push(chunk));
    request.on("end", () => {
      resolveRequest({
        path: request.url ?? "",
        contentType: request.headers["content-type"] ?? "",
        bytes: Buffer.concat(chunks).byteLength,
      });
      response.writeHead(200, { "content-type": "application/x-protobuf" });
      response.end();
    });
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  const address = server.address();
  assert.ok(address && typeof address === "object");
  process.env.OTEL_EXPORTER_OTLP_TRACES_ENDPOINT = `http://127.0.0.1:${address.port}/v1/traces`;
  process.env.OTEL_SERVICE_NAME = "competitor-tracker-test";
  try {
    const tracing = setupTracing();
    const span = tracing.tracer.startSpan("invoke_agent telemetry-smoke", {
      kind: SpanKind.INTERNAL,
      attributes: {
        "gen_ai.operation.name": "invoke_agent",
        "gen_ai.agent.name": "telemetry-smoke",
      },
    });
    span.end();
    await tracing.shutdown();
    const request = await received;

    assert.equal(request.path, "/v1/traces");
    assert.match(request.contentType, /application\/x-protobuf/);
    assert.ok(request.bytes > 0);
  } finally {
    resetTracingForTest();
    delete process.env.OTEL_EXPORTER_OTLP_TRACES_ENDPOINT;
    delete process.env.OTEL_SERVICE_NAME;
    await new Promise<void>((resolve, reject) => server.close((error) => error ? reject(error) : resolve()));
  }
});
