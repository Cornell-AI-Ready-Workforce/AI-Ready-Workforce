import json
from io import BytesIO
from pathlib import Path
from runpy import run_path
from types import SimpleNamespace

import pytest


def test_qa_collector_reads_node_chunked_export_and_python_fixed_length_export():
    read_body = run_path(str(Path(__file__).parents[3] / "apps/app/tests/support/otlp_collector.py"))["read_body"]
    chunked = SimpleNamespace(headers={"Transfer-Encoding": "chunked"}, rfile=BytesIO(b'7\r\n{"value\r\n4\r\n":1}\r\n0\r\n\r\n'))
    fixed = SimpleNamespace(headers={"Content-Length": "11"}, rfile=BytesIO(b'{"value":1}'))
    assert read_body(chunked) == read_body(fixed) == b'{"value":1}'


def test_qa_collector_rejects_private_attributes_in_app_otlp_json():
    exports = run_path(str(Path(__file__).parents[3] / "apps/app/tests/support/otlp_collector.py"))["Exports"]()
    attributes = [{"key": "operation", "value": {"stringValue": "next.proxy"}}]
    attributes.append({"key": "candidate.email", "value": {"stringValue": "private@example.test"}})
    body = json.dumps({
        "resourceSpans": [{
            "resource": {"attributes": [
                {"key": "service.name", "value": {"stringValue": "aiw-app"}},
                {"key": "service.version", "value": {"stringValue": "local"}},
                {"key": "deployment.environment.name", "value": {"stringValue": "development"}},
            ]},
            "scopeSpans": [{"scope": {"name": "aiw"}, "spans": [{
                "name": "next.proxy", "kind": 2, "attributes": attributes,
                "traceId": "1234567890abcdef1234567890abcdef",
                "spanId": "1234567890abcdef",
                "parentSpanId": "abcdef1234567890",
            }]}],
        }],
    }).encode()
    exports.receive("/v1/traces", body, "application/json")
    assert len(exports.spans) == 1
    assert exports.spans[0][0] == "aiw-app"
    assert exports.spans[0][1].trace_id.hex() == "1234567890abcdef1234567890abcdef"
    assert exports.spans[0][1].span_id.hex() == "1234567890abcdef"
    assert exports.spans[0][1].parent_span_id.hex() == "abcdef1234567890"
    assert exports.violations == {"span.attributes"}


@pytest.mark.parametrize("broken_parent", [False, True])
def test_performance_receipt_requires_browser_proxy_upstream_api_database_chain(broken_parent):
    exports = run_path(str(Path(__file__).parents[3] / "apps/app/tests/support/otlp_collector.py"))["Exports"]()
    trace_id = "1" * 32
    nodes = [
        ("aiw-browser", "workspace.save", "2" * 16, "", 1),
        ("aiw-app", "next.proxy", "3" * 16, "2" * 16, 2),
        ("aiw-app", "next.upstream", "4" * 16, "3" * 16, 3),
        ("aiw-api", "HTTP", "5" * 16, "9" * 16 if broken_parent else "4" * 16, 2),
        ("aiw-api", "db.query", "6" * 16, "5" * 16, 1),
    ]
    for service, name, span_id, parent_id, kind in nodes:
        exports.receive("/v1/traces", json.dumps({"resourceSpans": [{
            "resource": {"attributes": [
                {"key": key, "value": {"stringValue": value}} for key, value in {
                    "service.name": service, "service.version": "local",
                    "deployment.environment.name": "development",
                }.items()
            ]},
            "scopeSpans": [{"spans": [{
                "name": name, "traceId": trace_id, "spanId": span_id,
                "parentSpanId": parent_id, "kind": kind,
            }]}],
        }]}).encode(), "application/json")
    receipt = exports.check_performance({"traceParents": [f"00-{trace_id}-{'2' * 16}-00"]})
    assert receipt["ready"] is not broken_parent
    assert receipt["privacyViolations"] == []
    assert receipt["missing"] == (["API request", "database query"] if broken_parent else [])
