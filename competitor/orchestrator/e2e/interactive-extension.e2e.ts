// End-to-end check (not part of npm test): load the project the way the `pi` CLI does,
// with the .pi/extensions/otel-tracing.ts extension, and run two prompts against a faux model.
// Requires Phoenix on http://localhost:6006.
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import {
  createAgentSession,
  DefaultResourceLoader,
  ModelRuntime,
  SessionManager,
  SettingsManager,
} from "@earendil-works/pi-coding-agent";
import { createFauxCore, fauxAssistantMessage, fauxText, fauxToolCall } from "@earendil-works/pi-ai";

const cwd = process.cwd();
const agentDir = mkdtempSync(join(tmpdir(), "pi-agent-"));

const faux = createFauxCore({
  provider: "faux",
  models: [{ id: "faux-model", cost: { input: 1, output: 2, cacheRead: 0, cacheWrite: 0 }, maxTokens: 1000 }],
});
faux.setResponses([
  fauxAssistantMessage([fauxText("先读取说明"), fauxToolCall("read", { path: "README.md" })], { stopReason: "toolUse" }),
  fauxAssistantMessage("扫描完成，3 条待确认"),
  fauxAssistantMessage("已按确认结果写作完成"),
]);

const modelRuntime = await ModelRuntime.create({ agentDir } as never);
modelRuntime.registerProvider("faux", {
  api: faux.api as never,
  apiKey: "faux-key",
  baseUrl: "http://faux.invalid",
  streamSimple: faux.streamSimple as never,
  models: [{
    id: "faux-model",
    name: "Faux",
    api: faux.api as never,
    reasoning: false,
    input: ["text"],
    cost: { input: 1, output: 2, cacheRead: 0, cacheWrite: 0 },
    contextWindow: 100_000,
    maxTokens: 1000,
  }] as never,
});
const model = modelRuntime.getModel("faux", "faux-model");
if (!model) throw new Error("faux model not registered");

const resourceLoader = new DefaultResourceLoader({ cwd, agentDir });
await resourceLoader.reload({ resolveProjectTrust: async () => true });
const extensions = resourceLoader.getExtensions();
console.log("extensions:", extensions.extensions.map((extension) => extension.path));
if (extensions.errors.length) console.log("extension errors:", extensions.errors);

const { session } = await createAgentSession({
  cwd,
  agentDir,
  resourceLoader,
  modelRuntime,
  model,
  settingsManager: SettingsManager.inMemory(),
  sessionManager: SessionManager.inMemory(),
} as never);
await session.bindExtensions({});
console.log("session:", session.sessionId);

await session.prompt("/daily-competitor-e2e 扫描并筛选");
await session.prompt("确认，开始写作");
console.log("last:", session.getLastAssistantText());
await new Promise((resolve) => setTimeout(resolve, 500));
session.dispose();
