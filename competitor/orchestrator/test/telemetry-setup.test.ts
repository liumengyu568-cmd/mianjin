import assert from "node:assert/strict";
import test from "node:test";

import { resetTracingForTest, setupTracing } from "../src/telemetry/setup.js";

test("setupTracing is idempotent within one process", async () => {
  const first = setupTracing({ startSdk: false });
  const second = setupTracing({ startSdk: false });

  assert.equal(second, first);

  await first.shutdown();
  resetTracingForTest();
});
