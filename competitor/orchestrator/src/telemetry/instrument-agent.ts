import type { AgentEvent, AgentState } from "@earendil-works/pi-agent-core";
import type { AssistantMessage } from "@earendil-works/pi-ai";
import {
  type Attributes,
  context,
  SpanKind,
  SpanStatusCode,
  trace,
  type Context,
  type Span,
  type Tracer,
} from "@opentelemetry/api";

import { normalizeFinishReason, normalizeProvider, usageAttributes } from "./attributes.js";
import {
  encodeContent,
  inputMessages,
  outputMessages,
  parseContentCapture,
  parseContentMaxBytes,
  systemInstructions,
} from "./content.js";
import {
  inputMessageAttributes,
  llmRequestAttributes,
  llmUsageAttributes,
  outputMessageAttributes,
  parseOpenInferenceCompat,
  spanKindAttributes,
  textOf,
  valueAttributes,
  OI,
} from "./openinference.js";

export interface InstrumentableAgent {
  readonly state: AgentState;
  readonly sessionId?: string;
  subscribe(listener: (event: AgentEvent, signal: AbortSignal) => void | Promise<void>): () => void;
}

export interface InstrumentAgentOptions {
  agentName: string;
  agentId?: string;
  conversationId?: string | (() => string | undefined);
  tracer?: Tracer;
  captureMessageContent?: boolean;
  contentMaxBytes?: number;
  /** Also write OpenInference attributes for Arize Phoenix. Defaults to OTEL_OPENINFERENCE_COMPAT (on). */
  openInference?: boolean;
  logger?: Pick<Console, "warn">;
  /** Epoch-ms clock for span times. Defaults to the wall clock; session replay passes historical times. */
  clock?: () => number;
  /** Parent for every invoke_agent span (e.g. a pipeline stage span). Defaults to the active context. */
  parentContext?: Context;
  /** Extra attributes stamped on every span this instrumentation creates (e.g. run id, stage). */
  attributes?: Attributes;
}

interface ChatState {
  span: Span;
}

interface ToolState {
  span: Span;
}

interface RunState {
  invoke: Span;
  invokeContext: Context;
  chat?: ChatState;
  tools: Map<string, ToolState>;
  inputRecorded: boolean;
  abortSignal?: AbortSignal;
  abortListener?: () => void;
}

function isAssistant(message: unknown): message is AssistantMessage {
  return typeof message === "object" && message !== null && (message as { role?: unknown }).role === "assistant";
}

function errorMessageFromResult(result: unknown): string {
  if (typeof result === "string") return result;
  if (typeof result === "object" && result !== null) {
    const content = (result as { content?: unknown }).content;
    if (Array.isArray(content)) {
      const text = content
        .filter((item): item is { type: "text"; text: string } =>
          typeof item === "object" && item !== null && (item as { type?: unknown }).type === "text" &&
          typeof (item as { text?: unknown }).text === "string")
        .map((item) => item.text)
        .join("\n");
      if (text) return text;
    }
  }
  return "Tool execution failed";
}

export function instrumentAgent(agent: InstrumentableAgent, options: InstrumentAgentOptions): () => void {
  const tracer = options.tracer ?? trace.getTracer("competitor-tracker-pi-agent", "0.1.0");
  const logger = options.logger ?? console;
  const captureContent = options.captureMessageContent ?? parseContentCapture();
  const contentMaxBytes = options.contentMaxBytes ?? parseContentMaxBytes();
  const openInference = options.openInference ?? parseOpenInferenceCompat();
  const now = options.clock ?? Date.now;
  let run: RunState | undefined;

  const setContent = (span: Span, key: string, value: unknown): void => {
    const encoded = encodeContent(value, contentMaxBytes);
    span.setAttribute(key, encoded.value);
    if (encoded.truncated) span.setAttribute(`app.${key}.truncated`, true);
  };

  const conversationId = (): string | undefined => {
    if (typeof options.conversationId === "function") return options.conversationId();
    return options.conversationId ?? agent.sessionId;
  };

  const endChatAsAborted = (): void => {
    if (!run?.chat) return;
    run.chat.span.setAttribute("error.type", "aborted");
    run.chat.span.setStatus({ code: SpanStatusCode.ERROR, message: "Agent run aborted" });
    run.chat.span.end(now());
    run.chat = undefined;
  };

  const endToolsAsAborted = (): void => {
    if (!run) return;
    for (const { span } of run.tools.values()) {
      span.setAttribute("error.type", "aborted");
      span.setStatus({ code: SpanStatusCode.ERROR, message: "Agent run aborted" });
      span.end(now());
    }
    run.tools.clear();
  };

  const cleanupAbortListener = (): void => {
    if (run?.abortSignal && run.abortListener) {
      run.abortSignal.removeEventListener("abort", run.abortListener);
    }
  };

  const closeRun = (aborted = false): void => {
    if (!run) return;
    if (aborted) {
      endChatAsAborted();
      endToolsAsAborted();
      run.invoke.setAttribute("error.type", "aborted");
      run.invoke.setStatus({ code: SpanStatusCode.ERROR, message: "Agent run aborted" });
    } else {
      if (run.chat) {
        run.chat.span.setAttribute("error.type", "incomplete");
        run.chat.span.setStatus({ code: SpanStatusCode.ERROR, message: "Chat span did not finish" });
        run.chat.span.end(now());
      }
      for (const { span } of run.tools.values()) {
        span.setAttribute("error.type", "incomplete");
        span.setStatus({ code: SpanStatusCode.ERROR, message: "Tool span did not finish" });
        span.end(now());
      }
    }
    cleanupAbortListener();
    run.invoke.end(now());
    run = undefined;
  };

  const handleEvent = (event: AgentEvent, signal: AbortSignal): void => {
    switch (event.type) {
      case "agent_start": {
        closeRun(true);
        const attributes: Record<string, string> = {
          "gen_ai.operation.name": "invoke_agent",
          "gen_ai.agent.name": options.agentName,
        };
        if (options.agentId) attributes["gen_ai.agent.id"] = options.agentId;
        const currentConversationId = conversationId();
        if (currentConversationId) attributes["gen_ai.conversation.id"] = currentConversationId;
        const parent = options.parentContext ?? context.active();
        const invoke = tracer.startSpan(`invoke_agent ${options.agentName}`, {
          kind: SpanKind.INTERNAL,
          startTime: now(),
          attributes,
        }, parent);
        if (options.attributes) invoke.setAttributes(options.attributes);
        if (openInference) {
          invoke.setAttributes({
            ...spanKindAttributes("AGENT", currentConversationId),
            [OI.agentName]: options.agentName,
          });
        }
        const abortListener = (): void => {
          try {
            endChatAsAborted();
            endToolsAsAborted();
          } catch (error) {
            logger.warn("[telemetry] failed to close aborted spans", error);
          }
        };
        run = {
          invoke,
          invokeContext: trace.setSpan(parent, invoke),
          tools: new Map(),
          inputRecorded: false,
          abortSignal: signal,
          abortListener,
        };
        signal.addEventListener("abort", abortListener, { once: true });
        break;
      }
      case "turn_start": {
        if (!run) return;
        if (run.chat) {
          run.chat.span.setAttribute("error.type", "incomplete");
          run.chat.span.setStatus({ code: SpanStatusCode.ERROR, message: "A new turn started before the prior chat ended" });
          run.chat.span.end(now());
        }
        const model = agent.state.model;
        const requestAttributes: Record<string, string | number> = {
          "gen_ai.operation.name": "chat",
          "gen_ai.provider.name": normalizeProvider(model.provider),
          "gen_ai.request.model": model.id,
          "gen_ai.request.max_tokens": model.maxTokens,
          "gen_ai.agent.name": options.agentName,
        };
        const temperature = model.samplingParams?.temperature;
        if (typeof temperature === "number") requestAttributes["gen_ai.request.temperature"] = temperature;
        const currentConversationId = conversationId();
        if (currentConversationId) requestAttributes["gen_ai.conversation.id"] = currentConversationId;
        run.chat = {
          span: tracer.startSpan(`chat ${model.id}`, { kind: SpanKind.CLIENT, attributes: requestAttributes, startTime: now() }, run.invokeContext),
        };
        if (options.attributes) run.chat.span.setAttributes(options.attributes);
        if (openInference) {
          run.chat.span.setAttributes({
            ...spanKindAttributes("LLM", currentConversationId),
            ...llmRequestAttributes({ id: model.id, provider: model.provider, maxTokens: model.maxTokens, temperature: typeof temperature === "number" ? temperature : undefined }),
          });
        }
        break;
      }
      case "message_start": {
        if (run && openInference && captureContent && !run.inputRecorded &&
          (event.message as { role?: unknown }).role === "user") {
          run.invoke.setAttributes(valueAttributes("input", textOf((event.message as { content?: unknown }).content), contentMaxBytes));
          run.inputRecorded = true;
        }
        if (!run?.chat || !isAssistant(event.message)) return;
        run.chat.span.updateName(`chat ${event.message.model}`);
        run.chat.span.setAttributes({
          "gen_ai.provider.name": normalizeProvider(event.message.provider),
          "gen_ai.request.model": event.message.model,
        });
        if (openInference) {
          run.chat.span.setAttributes({
            [OI.modelName]: event.message.model,
            [OI.provider]: llmRequestAttributes({ id: event.message.model, provider: event.message.provider })[OI.provider],
          });
        }
        if (captureContent) {
          if (agent.state.systemPrompt) {
            setContent(run.chat.span, "gen_ai.system_instructions", systemInstructions(agent.state.systemPrompt));
          }
          setContent(run.chat.span, "gen_ai.input.messages", inputMessages(agent.state.messages));
          if (openInference) {
            run.chat.span.setAttributes(
              inputMessageAttributes(agent.state.systemPrompt, agent.state.messages, contentMaxBytes),
            );
          }
        }
        break;
      }
      case "message_end": {
        if (!run?.chat || !isAssistant(event.message)) return;
        const message = event.message;
        run.chat.span.setAttributes({
          "gen_ai.provider.name": normalizeProvider(message.provider),
          "gen_ai.request.model": message.model,
          "gen_ai.response.model": message.responseModel ?? message.model,
          "gen_ai.response.finish_reasons": [normalizeFinishReason(message.stopReason)],
          ...usageAttributes(message.usage),
        });
        if (message.responseId) run.chat.span.setAttribute("gen_ai.response.id", message.responseId);
        if (captureContent) setContent(run.chat.span, "gen_ai.output.messages", outputMessages(message));
        if (openInference) {
          run.chat.span.setAttributes({
            [OI.modelName]: message.responseModel ?? message.model,
            ...llmUsageAttributes(message.usage),
          });
          if (captureContent) {
            run.chat.span.setAttributes(outputMessageAttributes(message, contentMaxBytes));
            // Explicit value for Phoenix's output column; otherwise Phoenix derives one from gen_ai.response.*.
            const replyText = textOf(message.content);
            const toolCalls = message.content
              .filter((block) => block.type === "toolCall")
              .map((block) => ({ name: block.name, arguments: block.arguments }));
            run.chat.span.setAttributes(
              valueAttributes("output", toolCalls.length ? { text: replyText || undefined, tool_calls: toolCalls } : replyText, contentMaxBytes),
            );
          }
        }
        if (message.stopReason === "error") {
          const error = new Error(message.errorMessage ?? "Provider request failed");
          error.name = "ProviderError";
          run.chat.span.recordException(error, now());
          run.chat.span.setAttribute("error.type", "provider_error");
          run.chat.span.setStatus({ code: SpanStatusCode.ERROR, message: error.message });
        } else if (message.stopReason === "aborted") {
          run.chat.span.setAttribute("error.type", "aborted");
          run.chat.span.setStatus({ code: SpanStatusCode.ERROR, message: message.errorMessage ?? "Request aborted" });
        }
        run.chat.span.end(now());
        run.chat = undefined;
        break;
      }
      case "tool_execution_start": {
        if (!run) return;
        const attributes: Record<string, string> = {
          "gen_ai.operation.name": "execute_tool",
          "gen_ai.tool.name": event.toolName,
          "gen_ai.tool.call.id": event.toolCallId,
          "gen_ai.tool.type": "extension",
          "gen_ai.agent.name": options.agentName,
        };
        const currentConversationId = conversationId();
        if (currentConversationId) attributes["gen_ai.conversation.id"] = currentConversationId;
        run.tools.set(event.toolCallId, {
          span: tracer.startSpan(`execute_tool ${event.toolName}`, { kind: SpanKind.INTERNAL, attributes, startTime: now() }, run.invokeContext),
        });
        const toolSpan = run.tools.get(event.toolCallId)!.span;
        if (options.attributes) toolSpan.setAttributes(options.attributes);
        if (openInference) {
          toolSpan.setAttributes({
            ...spanKindAttributes("TOOL", currentConversationId),
            [OI.toolName]: event.toolName,
            [OI.toolId]: event.toolCallId,
          });
        }
        if (captureContent) {
          setContent(toolSpan, "gen_ai.tool.call.arguments", event.args);
          if (openInference) toolSpan.setAttributes(valueAttributes("input", event.args, contentMaxBytes));
        }
        break;
      }
      case "tool_execution_end": {
        const tool = run?.tools.get(event.toolCallId);
        if (!tool || !run) return;
        if (event.durationMs !== undefined) tool.span.setAttribute("app.gen_ai.tool.duration_ms", event.durationMs);
        if (captureContent) {
          setContent(tool.span, "gen_ai.tool.call.result", event.result);
          if (openInference) {
            const resultText = textOf((event.result as { content?: unknown } | undefined)?.content);
            tool.span.setAttributes(valueAttributes("output", resultText || event.result, contentMaxBytes));
          }
        }
        if (event.isError) {
          const error = new Error(errorMessageFromResult(event.result));
          error.name = "ToolExecutionError";
          tool.span.recordException(error, now());
          tool.span.setAttribute("error.type", "tool_error");
          tool.span.setStatus({ code: SpanStatusCode.ERROR, message: error.message });
        }
        tool.span.end(now());
        run.tools.delete(event.toolCallId);
        break;
      }
      case "agent_end": {
        const lastAssistant = [...event.messages].reverse().find(isAssistant);
        if (run && openInference && captureContent && lastAssistant) {
          const finalText = textOf(lastAssistant.content);
          if (finalText) run.invoke.setAttributes(valueAttributes("output", finalText, contentMaxBytes));
        }
        if (lastAssistant?.stopReason === "error") {
          run?.invoke.setAttribute("error.type", "provider_error");
          run?.invoke.setStatus({ code: SpanStatusCode.ERROR, message: lastAssistant.errorMessage });
        } else if (lastAssistant?.stopReason === "aborted") {
          run?.invoke.setAttribute("error.type", "aborted");
          run?.invoke.setStatus({ code: SpanStatusCode.ERROR, message: lastAssistant.errorMessage });
        }
        closeRun(lastAssistant?.stopReason === "aborted");
        break;
      }
    }
  };

  const unsubscribe = agent.subscribe((event, signal) => {
    try {
      handleEvent(event, signal);
    } catch (error) {
      logger.warn("[telemetry] agent instrumentation failed", error);
    }
  });

  return () => {
    try {
      unsubscribe();
      closeRun(true);
    } catch (error) {
      logger.warn("[telemetry] instrumentation disposal failed", error);
    }
  };
}
