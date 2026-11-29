import "server-only"

import { context, ROOT_CONTEXT, SpanKind, SpanStatusCode, trace, type SpanContext } from "@opentelemetry/api"
import { AsyncLocalStorageContextManager } from "@opentelemetry/context-async-hooks"
import { ExportResultCode, type ExportResult } from "@opentelemetry/core"
import { OTLPTraceExporter } from "@opentelemetry/exporter-trace-otlp-http"
import { resourceFromAttributes } from "@opentelemetry/resources"
import { BatchSpanProcessor, ParentBasedSampler, TracerProvider, TraceIdRatioBasedSampler, type ReadableSpan, type SpanExporter } from "@opentelemetry/sdk-trace"

export const BROWSER_OPERATIONS = [
  "workspace.ready", "workspace.tab", "workspace.file", "workspace.save", "workspace.sheet",
  "assistant.first_response", "assistant.complete", "assessment.results", "feedback.ready", "organization.ready",
] as const
type BrowserOperation = typeof BROWSER_OPERATIONS[number]
export type PerformanceMeasurement = {
  operation: BrowserOperation
  duration_ms: number
  ended_at_ms: number
  outcome: "ok" | "error" | "cancelled"
  trace_parent?: string
}
export const WEB_VITAL_OPERATIONS = ["web.vital.lcp", "web.vital.inp", "web.vital.cls"] as const
export const PERFORMANCE_PAGES = ["workspace", "feedback", "organization", "results"] as const
export type WebVitalMeasurement = {
  operation: typeof WEB_VITAL_OPERATIONS[number]
  value: number
  page: typeof PERFORMANCE_PAGES[number]
  ended_at_ms: number
}
const OPERATIONS = new Set<string>([...BROWSER_OPERATIONS, "next.proxy", "next.upstream"])
const callerCancelled = (signal?: AbortSignal | null) => signal?.aborted && signal.reason?.name !== "TimeoutError"

export function traceParentContext(value: string | null | undefined): SpanContext | undefined {
  const match = value?.match(/^00-([0-9a-f]{32})-([0-9a-f]{16})-(00|01)$/)
  if (!match || /^0+$/.test(match[1]) || /^0+$/.test(match[2])) return undefined
  return { traceId: match[1], spanId: match[2], traceFlags: Number.parseInt(match[3], 16), isRemote: true }
}

/** Construct a fresh export record: Next's automatic spans may contain URLs and headers. */
export class OperationalExporter implements SpanExporter {
  constructor(private readonly exporter: SpanExporter) {}

  export(spans: ReadableSpan[], callback: (result: ExportResult) => void): void {
    const safe = spans.filter((span) => span.instrumentationScope.name === "aiw" && OPERATIONS.has(span.name)).map((span): ReadableSpan => {
      const cleanContext = (value: SpanContext): SpanContext => ({ traceId: value.traceId, spanId: value.spanId, traceFlags: value.traceFlags })
      const isBrowser = BROWSER_OPERATIONS.includes(span.name as BrowserOperation)
      const browserContext = isBrowser ? traceParentContext(span.attributes["browser.trace_parent"] as string | undefined) : undefined
      return {
        name: span.name, kind: span.kind,
        spanContext: () => cleanContext(browserContext ? { ...browserContext, traceFlags: span.spanContext().traceFlags } : span.spanContext()),
        parentSpanContext: browserContext ? undefined : span.parentSpanContext && cleanContext(span.parentSpanContext),
        startTime: span.startTime, endTime: span.endTime, duration: span.duration, ended: span.ended,
        resource: isBrowser ? resourceFromAttributes({ ...span.resource.attributes, "service.name": "aiw-browser" }) : span.resource,
        instrumentationScope: { name: "aiw" },
        attributes: { operation: span.name, outcome: span.attributes.outcome === "error" ? "error" : span.attributes.outcome === "cancelled" ? "cancelled" : "ok" },
        status: { code: span.status.code }, events: [], links: [],
        droppedAttributesCount: 0, droppedEventsCount: 0, droppedLinksCount: 0,
      }
    })
    if (!safe.length) { callback({ code: ExportResultCode.SUCCESS }); return }
    this.exporter.export(safe, (result) => {
      if (result.code !== ExportResultCode.SUCCESS) console.error("Operational trace export failed")
      callback({ code: result.code })
    })
  }

  shutdown() { return this.exporter.shutdown() }
}

export class OperationalTelemetry {
  readonly provider: TracerProvider

  constructor(endpoint: string, sampleRatio: number, exporter?: SpanExporter) {
    const parsed = new URL(endpoint)
    if (!["http:", "https:"].includes(parsed.protocol) || parsed.username || parsed.password || parsed.search || parsed.hash || parsed.pathname !== "/") {
      throw new Error("AIW_TELEMETRY_OTLP_ENDPOINT must be an HTTP(S) base URL without credentials, query, or path")
    }
    if (!Number.isFinite(sampleRatio) || sampleRatio < 0 || sampleRatio > 1) throw new Error("AIW_TELEMETRY_SAMPLE_RATIO must be between 0 and 1")
    // The SDK merges environment headers even when its explicit headers are empty.
    if (process.env.OTEL_EXPORTER_OTLP_HEADERS || process.env.OTEL_EXPORTER_OTLP_TRACES_HEADERS) throw new Error("Ambient OTLP exporter headers are not permitted")
    const ratio = new TraceIdRatioBasedSampler(sampleRatio)
    this.provider = new TracerProvider({
      resource: resourceFromAttributes({
        "service.name": "aiw-app",
        "service.version": /^[0-9a-f]{7,40}$/.test(process.env.AIW_GIT_SHA ?? "") ? process.env.AIW_GIT_SHA! : "local",
        "deployment.environment.name": ["development", "staging", "production", "test"].includes(process.env.AIW_RUNTIME_ENV ?? "") ? process.env.AIW_RUNTIME_ENV! : "development",
      }),
      // Browser-supplied sampling flags must not force trace collection.
      sampler: new ParentBasedSampler({ root: ratio, remoteParentSampled: ratio, remoteParentNotSampled: ratio }),
      spanProcessors: [new BatchSpanProcessor({
        exporter: new OperationalExporter(exporter ?? new OTLPTraceExporter({ url: `${parsed.origin}/v1/traces`, headers: {}, timeoutMillis: 2000 })),
        maxQueueSize: 256, maxExportBatchSize: 128, scheduledDelayMillis: 1000, exportTimeoutMillis: 2000,
      })],
    })
  }

  async proxy<T extends Response>(parent: string | null, run: () => Promise<T>, signal?: AbortSignal): Promise<T> {
    const remote = traceParentContext(parent)
    const parentContext = remote ? trace.setSpanContext(ROOT_CONTEXT, remote) : ROOT_CONTEXT
    return this.provider.getTracer("aiw").startActiveSpan("next.proxy", { kind: SpanKind.SERVER }, parentContext, async (span) => {
      const started = performance.now()
      let outcome: "ok" | "error" | "cancelled" = "error"
      try {
        const response = await run()
        outcome = response.status >= 500 ? "error" : "ok"
        return response
      } finally {
        if (callerCancelled(signal)) outcome = "cancelled"
        span.setAttribute("outcome", outcome)
        if (outcome === "error") span.setStatus({ code: SpanStatusCode.ERROR })
        span.end()
        emitDuration("aiw-app", "next.proxy", (performance.now() - started) / 1000, outcome)
      }
    })
  }

  browser(measurement: PerformanceMeasurement): void {
    emitDuration("aiw-browser", measurement.operation, measurement.duration_ms / 1000, measurement.outcome, measurement.ended_at_ms)
    const remote = traceParentContext(measurement.trace_parent)
    const end = measurement.ended_at_ms
    const span = this.provider.getTracer("aiw").startSpan(measurement.operation, {
      startTime: end - measurement.duration_ms,
      attributes: { outcome: measurement.outcome, ...(remote ? { "browser.trace_parent": measurement.trace_parent } : {}) },
    }, remote ? trace.setSpanContext(ROOT_CONTEXT, remote) : ROOT_CONTEXT)
    if (measurement.outcome === "error") span.setStatus({ code: SpanStatusCode.ERROR })
    span.end(end)
  }

  vital(measurement: WebVitalMeasurement): void {
    const metric = measurement.operation.replace("web.vital.", "aiw.web_vital.")
    const isScore = measurement.operation === "web.vital.cls"
    console.log(JSON.stringify({
      _aws: { Timestamp: measurement.ended_at_ms, CloudWatchMetrics: [{
        Namespace: "AIW/Service", Dimensions: [["service.name", "page"]],
        Metrics: [{ Name: metric, Unit: isScore ? "None" : "Seconds" }],
      }] },
      "service.name": "aiw-browser", page: measurement.page,
      [metric]: isScore ? measurement.value : measurement.value / 1000,
    }))
  }

  async upstream(url: string, init: RequestInit): Promise<Response> {
    return this.provider.getTracer("aiw").startActiveSpan("next.upstream", { kind: SpanKind.CLIENT }, async (span) => {
      const started = performance.now()
      let outcome: "ok" | "error" | "cancelled" = "error"
      try {
        const sc = span.spanContext()
        const headers = new Headers(init.headers)
        headers.set("traceparent", `00-${sc.traceId}-${sc.spanId}-${sc.traceFlags & 1 ? "01" : "00"}`)
        const response = await fetch(url, { ...init, headers })
        outcome = response.status < 500 ? "ok" : "error"
        return response
      } finally {
        if (callerCancelled(init.signal)) outcome = "cancelled"
        span.setAttribute("outcome", outcome)
        if (outcome === "error") span.setStatus({ code: SpanStatusCode.ERROR })
        span.end()
        emitDuration("aiw-app", "next.upstream", (performance.now() - started) / 1000, outcome)
      }
    })
  }
}

// Raw samples preserve CloudWatch percentiles; aggregated OTLP histograms do not.
export function emitDuration(service: "aiw-app" | "aiw-browser", operation: string, seconds: number, outcome: string, timestamp = Date.now()): void {
  try {
    console.log(JSON.stringify({
      _aws: { Timestamp: timestamp, CloudWatchMetrics: [{ Namespace: "AIW/Service", Dimensions: [["service.name", "operation", "outcome"]], Metrics: [{ Name: "aiw.operation.duration", Unit: "Seconds" }] }] },
      "service.name": service, operation, outcome, "aiw.operation.duration": seconds,
    }))
  } catch { console.error("Operational metric export failed") }
}

let runtime: OperationalTelemetry | undefined
export function getTelemetry(): OperationalTelemetry | undefined {
  if (process.env.AIW_TELEMETRY_ENABLED !== "true") return undefined
  runtime ??= new OperationalTelemetry(process.env.AIW_TELEMETRY_OTLP_ENDPOINT ?? "http://127.0.0.1:4318", Number(process.env.AIW_TELEMETRY_SAMPLE_RATIO ?? "0.1"))
  return runtime
}

export function registerTelemetry(): void {
  const telemetry = getTelemetry()
  if (!telemetry) return
  context.setGlobalContextManager(new AsyncLocalStorageContextManager().enable())
}

export function withCandidateTelemetry(request: Request, run: () => Promise<Response>): Promise<Response> {
  const telemetry = getTelemetry()
  return telemetry ? telemetry.proxy(request.headers.get("traceparent"), run, request.signal) : run()
}

export function candidateUpstreamFetch(url: string, init: RequestInit): Promise<Response> {
  const telemetry = getTelemetry()
  return telemetry ? telemetry.upstream(url, init) : fetch(url, init)
}
