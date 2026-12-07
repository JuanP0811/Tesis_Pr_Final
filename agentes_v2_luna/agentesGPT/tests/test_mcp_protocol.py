import io
import json

from rca_gpt.mcp_server import serve_stream
from rca_gpt.tools import B1ToolSession


def request(identifier, method, params=None):
    return {"jsonrpc": "2.0", "id": identifier, "method": method, "params": params or {}}


def test_mcp_does_not_execute_uninitialized_calls_or_notifications(prepared):
    messages = [request(1, "tools/call", {"name": "list_services"}),
                {"jsonrpc": "2.0", "method": "notifications/tools/call", "params": {"name": "list_services"}}]
    reader = io.BytesIO("\n".join(json.dumps(x) for x in messages).encode("utf-8"))
    writer = io.BytesIO()
    with B1ToolSession(prepared) as session:
        serve_stream(session, reader, writer)
        assert session.calls == 0
    responses = [json.loads(line) for line in writer.getvalue().splitlines()]
    assert len(responses) == 1 and "error" in responses[0]


def test_mcp_rejects_second_initialization_and_unknown_method(prepared):
    messages = [request(1, "initialize", {"protocolVersion": "2025-11-25"}),
                request(2, "initialize"), request(3, "resources/read", {"uri": "file:///secret"}),
                request(4, "ping")]
    reader = io.BytesIO("\n".join(json.dumps(x) for x in messages).encode("utf-8"))
    writer = io.BytesIO()
    with B1ToolSession(prepared) as session:
        serve_stream(session, reader, writer)
        assert session.calls == 0
    responses = [json.loads(line) for line in writer.getvalue().splitlines()]
    assert responses[0]["result"]["protocolVersion"] == "2025-11-25"
    assert "error" in responses[1] and responses[2]["error"]["code"] == -32601
    assert responses[3]["result"] == {}
