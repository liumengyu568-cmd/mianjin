import type { AgentEvent, AgentMessage, AgentState } from "@earendil-works/pi-agent-core";

type Listener = (event: AgentEvent, signal: AbortSignal) => void | Promise<void>;

export class FakeAgent {
  readonly sessionId = "conversation-123";
  readonly state: AgentState;
  private readonly listeners = new Set<Listener>();
  private controller = new AbortController();

  constructor() {
    this.state = {
      systemPrompt: "You track competitors.",
      model: {
        id: "claude-test",
        name: "Claude Test",
        api: "anthropic-messages",
        provider: "anthropic",
        baseUrl: "https://example.invalid",
        input: ["text"],
        cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
        reasoning: true,
        contextWindow: 100_000,
        maxTokens: 4096,
        samplingParams: { temperature: 0.2 },
      },
      thinkingLevel: "medium",
      tools: [],
      messages: [],
      isStreaming: false,
      pendingToolCalls: new Set<string>(),
    } as AgentState;
  }

  subscribe(listener: Listener): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  async emit(event: AgentEvent): Promise<void> {
    if (event.type === "message_end") {
      this.state.messages = [...this.state.messages, event.message];
    }
    for (const listener of this.listeners) {
      await listener(event, this.controller.signal);
    }
  }

  abort(): void {
    this.controller.abort();
  }

  resetSignal(): void {
    this.controller = new AbortController();
  }
}

export function userMessage(text: string): AgentMessage {
  return { role: "user", content: [{ type: "text", text }], timestamp: Date.now() };
}

export function assistantMessage(options: {
  model?: string;
  responseModel?: string;
  stopReason: "stop" | "toolUse" | "error" | "aborted";
  input: number;
  output: number;
  cacheRead?: number;
  cacheWrite?: number;
  reasoning?: number;
  errorMessage?: string;
  content?: AgentMessage extends infer _ ? any[] : never;
}): AgentMessage {
  const cacheRead = options.cacheRead ?? 0;
  const cacheWrite = options.cacheWrite ?? 0;
  return {
    role: "assistant",
    content: options.content ?? [{ type: "text", text: "done" }],
    api: "anthropic-messages",
    provider: "anthropic",
    model: options.model ?? "claude-test",
    responseModel: options.responseModel,
    responseId: `response-${Math.random()}`,
    usage: {
      input: options.input,
      output: options.output,
      cacheRead,
      cacheWrite,
      reasoning: options.reasoning,
      totalTokens: options.input + options.output + cacheRead + cacheWrite,
      cost: { input: 0.01, output: 0.02, cacheRead: 0.001, cacheWrite: 0.002, total: 0.033 },
    },
    stopReason: options.stopReason,
    errorMessage: options.errorMessage,
    timestamp: Date.now(),
  };
}
