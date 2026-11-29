"""Receive the QA stack's real OTLP exports; return only operational receipts."""

from __future__ import annotations

import argparse
import base64
import gzip
import json
import math
import re
import signal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock, Thread

from google.protobuf.json_format import ParseDict
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import ExportMetricsServiceRequest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

ATTRIBUTES = {"http.route", "http.request.method", "http.response.status_code", "operation", "outcome", "job.type"}
RESOURCES = {"service.name", "service.version", "deployment.environment.name"}
OPERATIONS = {"job.execute", "provider.call", "job.complete", "db.query", "db.pool.acquire", "db.transaction", "db.commit", "job.queue"}
APP_OPERATIONS = {
    "next.proxy", "next.upstream", "workspace.ready", "workspace.tab", "workspace.file", "workspace.save",
    "workspace.sheet", "assistant.first_response", "assistant.complete", "assessment.results",
    "feedback.ready", "organization.ready",
}
TRACE_PARENT = re.compile(r"00-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}")


def attributes(items):
    return {item.key: getattr(item.value, item.value.WhichOneof("value")) for item in items}


def protobuf_json(value):
    # OTLP JSON identifiers use hex; the generic protobuf JSON parser expects base64.
    if isinstance(value, dict):
        return {key: base64.b64encode(bytes.fromhex(item)).decode() if key in {"traceId", "spanId", "parentSpanId"}
                else protobuf_json(item) for key, item in value.items()}
    if isinstance(value, list):
        return [protobuf_json(item) for item in value]
    return value


def read_body(handler):
    # The Node OTLP exporter streams chunked bodies; Python sends Content-Length.
    if handler.headers.get("Transfer-Encoding", "").lower() != "chunked":
        return handler.rfile.read(int(handler.headers["Content-Length"]))
    chunks = []
    while True:
        size = int(handler.rfile.readline().split(b";", 1)[0].strip(), 16)
        if size == 0:
            while handler.rfile.readline() not in (b"\r\n", b""):
                pass
            return b"".join(chunks)
        chunk = handler.rfile.read(size)
        if len(chunk) != size or handler.rfile.read(2) != b"\r\n":
            raise ValueError("invalid chunk")
        chunks.append(chunk)


class Exports:
    def __init__(self):
        self.lock = Lock()
        self.bodies = []
        self.spans = []
        self.metrics = []
        self.violations = set()

    def receive(self, path, body, content_type="application/x-protobuf"):
        message_type = ExportTraceServiceRequest if path == "/v1/traces" else ExportMetricsServiceRequest
        message = ParseDict(protobuf_json(json.loads(body)), message_type()) if content_type == "application/json" else message_type.FromString(body)
        with self.lock:
            # Raw exports stay in memory so a leaked candidate value never becomes an artifact.
            self.bodies.append(body)
            resources = message.resource_spans if path == "/v1/traces" else message.resource_metrics
            for resource in resources:
                values = attributes(resource.resource.attributes)
                if set(values) != RESOURCES or resource.resource.dropped_attributes_count:
                    self.violations.add("resource.attributes")
                service = values.get("service.name")
                if service not in {"aiw-api", "aiw-worker", "aiw-app", "aiw-browser"}:
                    self.violations.add("resource.service.name")
                scopes = resource.scope_spans if path == "/v1/traces" else resource.scope_metrics
                for scope in scopes:
                    if scope.scope.attributes or scope.scope.dropped_attributes_count:
                        self.violations.add("scope.attributes")
                    if path == "/v1/traces":
                        for span in scope.spans:
                            if set(attributes(span.attributes)) - ATTRIBUTES or span.dropped_attributes_count:
                                self.violations.add("span.attributes")
                            if span.events or span.links or span.trace_state or span.status.message:
                                self.violations.add("span.events_links_trace_state_status_message")
                            values = attributes(span.attributes)
                            expected_name = f"{values.get('http.request.method', 'HTTP')} {values.get('http.route', '')}".strip()
                            allowed = APP_OPERATIONS if service in {"aiw-app", "aiw-browser"} else OPERATIONS | {"operation", "fastapi.dependencies", "fastapi.endpoint", "fastapi.serialize", "fastapi.background_task", expected_name}
                            if span.name not in allowed:
                                self.violations.add("span.name")
                            self.spans.append((service, span))
                    else:
                        for metric in scope.metrics:
                            data = getattr(metric, metric.WhichOneof("data"))
                            for point in data.data_points:
                                if set(attributes(point.attributes)) - ATTRIBUTES:
                                    self.violations.add("metric.attributes")
                                if point.exemplars:
                                    self.violations.add("metric.exemplars")
                            self.metrics.append((service, metric))

    def check(self, request):
        jobs = request["jobs"]
        if not jobs:
            raise ValueError("jobs required")
        with self.lock:
            violations = set(self.violations)
            if any(value.encode() in body for value in request.get("forbiddenValues", []) for body in self.bodies):
                violations.add("candidate_value_in_export")
            spans = {(span.trace_id.hex(), span.span_id.hex()): (service, span) for service, span in self.spans}
            missing = []
            receipts = []

            def descendants(span, ancestor_id):
                visited = set()
                parent_id = span.parent_span_id.hex()
                while parent_id and parent_id not in visited:
                    if parent_id == ancestor_id:
                        return True
                    visited.add(parent_id)
                    parent = spans.get((span.trace_id.hex(), parent_id))
                    parent_id = parent[1].parent_span_id.hex() if parent else ""
                return False

            for job in jobs:
                match = TRACE_PARENT.fullmatch(job["traceParent"])
                if not match:
                    raise ValueError("invalid trace parent")
                trace_id, parent_id = match.groups()
                job_type = job["jobType"]
                parent = spans.get((trace_id, parent_id))
                api_requests = [span for service, span in self.spans if service == "aiw-api" and span.kind == 2 and span.trace_id.hex() == trace_id]
                if not parent or parent[0] != "aiw-api" or not any(parent_id == span.span_id.hex() or descendants(parent[1], span.span_id.hex()) for span in api_requests):
                    missing.append(f"{job_type}: API request parent")
                related = [span for service, span in self.spans if service == "aiw-worker" and span.trace_id.hex() == trace_id and attributes(span.attributes).get("job.type") == job_type]
                executions = [span for span in related if span.name == "job.execute" and span.parent_span_id.hex() == parent_id and attributes(span.attributes).get("outcome") == "ok"]
                queues = [span for span in related if span.name == "job.queue" and span.parent_span_id.hex() == parent_id]
                completions = [span for span in related if span.name == "job.complete" and span.parent_span_id.hex() == parent_id and attributes(span.attributes).get("outcome") == "ok"]
                databases = [span for span in related if span.name == "db.query" and any(descendants(span, execute.span_id.hex()) for execute in executions)]
                completion_queries = [span for span in related if span.name == "db.query" and any(descendants(span, complete.span_id.hex()) for complete in completions)]
                providers = [span for span in related if span.name == "provider.call" and any(descendants(span, execute.span_id.hex()) for execute in executions)]
                for label, found in [("worker execution", executions), ("queue wait", queues), ("job completion", completions), ("worker SQL timing", databases), ("completion SQL timing", completion_queries)]:
                    if not found:
                        missing.append(f"{job_type}: {label}")
                if request.get("requireProvider") and not providers:
                    missing.append(f"{job_type}: worker provider call")
                if any(span.end_time_unix_nano < span.start_time_unix_nano for span in related):
                    missing.append(f"{job_type}: nonnegative span duration")
                receipts.append({
                    "jobType": job_type, "traceId": trace_id,
                    "apiRequestLinked": bool(parent and api_requests),
                    "workerExecutions": len(executions), "providerCalls": len(providers),
                    "databaseQueries": len(databases), "completionQueries": len(completion_queries),
                    "queueSeconds": sum((span.end_time_unix_nano - span.start_time_unix_nano) / 1e9 for span in queues),
                })

            timings = {}
            request_metrics = False
            for service, metric in self.metrics:
                if metric.name not in {"aiw.operation.duration", "http.server.request.duration"}:
                    continue
                if metric.unit != "s" or metric.WhichOneof("data") != "histogram":
                    missing.append("seconds histogram duration metrics")
                    continue
                if metric.histogram.aggregation_temporality != 1:
                    missing.append("delta duration metrics")
                for point in metric.histogram.data_points:
                    values = attributes(point.attributes)
                    if not point.count or not math.isfinite(point.sum) or point.sum < 0:
                        missing.append("nonnegative duration metric samples")
                    if service == "aiw-api" and metric.name == "http.server.request.duration" and point.count:
                        request_metrics = True
                    if service == "aiw-worker" and metric.name == "aiw.operation.duration":
                        key = (values.get("job.type"), values.get("operation"))
                        if key[0] in {job["jobType"] for job in jobs} and key[1] in OPERATIONS and values.get("outcome") == "ok":
                            timing = timings.setdefault(key, {"jobType": key[0], "operation": key[1], "count": 0, "seconds": 0})
                            timing["count"] += point.count
                            timing["seconds"] += point.sum
            if not request_metrics:
                missing.append("API request duration metrics")
            expected_operations = {"job.queue", "job.execute", "job.complete", "db.query", "db.pool.acquire"}
            if request.get("requireProvider"):
                expected_operations.add("provider.call")
            for job_type in {job["jobType"] for job in jobs}:
                for operation in expected_operations:
                    if (job_type, operation) not in timings:
                        missing.append(f"{job_type}: {operation} duration metric")
            return {
                "ready": not missing and not violations,
                "missing": sorted(set(missing)), "privacyViolations": sorted(violations),
                "jobs": receipts, "timings": list(timings.values()),
                "providerRequired": bool(request.get("requireProvider")),
            }

    def check_performance(self, request):
        parents = request["traceParents"]
        if not isinstance(parents, list) or not 1 <= len(parents) <= 20:
            raise ValueError("trace parents required")
        with self.lock:
            violations = set(self.violations)
            if any(value.encode() in body for value in request.get("forbiddenValues", []) for body in self.bodies):
                violations.add("candidate_value_in_export")
            missing = []
            for parent in parents:
                match = TRACE_PARENT.fullmatch(parent)
                if not match:
                    raise ValueError("invalid trace parent")
                trace_id, action_id = match.groups()
                related = [(service, span) for service, span in self.spans if span.trace_id.hex() == trace_id]
                actions = [span for service, span in related if service == "aiw-browser" and span.span_id.hex() == action_id]
                proxies = [span for service, span in related if service == "aiw-app" and span.name == "next.proxy" and span.parent_span_id.hex() == action_id]
                upstreams = [span for service, span in related if service == "aiw-app" and span.name == "next.upstream" and any(span.parent_span_id == proxy.span_id for proxy in proxies)]
                apis = [span for service, span in related if service == "aiw-api" and span.kind == 2 and any(span.parent_span_id == upstream.span_id for upstream in upstreams)]
                queries = [span for service, span in related if service == "aiw-api" and span.name == "db.query" and any(span.parent_span_id == api.span_id for api in apis)]
                for label, spans in [("browser action", actions), ("Next proxy", proxies), ("Next upstream", upstreams), ("API request", apis), ("database query", queries)]:
                    if not spans:
                        missing.append(label)
            return {"ready": not missing and not violations, "missing": sorted(set(missing)), "privacyViolations": sorted(violations)}


def serve(port):
    exports = Exports()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.respond(200 if self.path == "/health" else 404, {"ok": self.path == "/health"})

        def do_POST(self):
            try:
                body = read_body(self)
                if self.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
                if self.path in {"/v1/traces", "/v1/metrics"}:
                    content_type = self.headers.get("Content-Type", "").split(";", 1)[0]
                    exports.receive(self.path, body, content_type)
                    if content_type == "application/json":
                        self.respond(200, {})
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", "application/x-protobuf")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                elif self.path == "/check":
                    self.respond(200, exports.check(json.loads(body)))
                elif self.path == "/performance-check":
                    self.respond(200, exports.check_performance(json.loads(body)))
                else:
                    self.respond(404, {"error": "unknown endpoint"})
            except Exception:
                self.respond(400, {"error": "invalid export or check payload"})

        def respond(self, status, payload):
            body = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    signal.signal(signal.SIGTERM, lambda *_: Thread(target=server.shutdown, daemon=True).start())
    try:
        print(f"OTLP collector listening on http://127.0.0.1:{server.server_port}", flush=True)
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=4319)
    serve(parser.parse_args().port)
