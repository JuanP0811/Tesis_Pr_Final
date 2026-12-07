"""Recorrido MCP real dentro del sandbox de un rol, sin agente ni solicitud LLM."""

import asyncio

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from ..io import parse_json, write_new
from ..process import controlled_environment
from .launch import load_stage_role, require_isolation_role
from .prompts import role_of, role_tools, server_name
from .runner import ready_evidence_role

LOCAL_CALLS = {
    "metrics": [("query_metrics", lambda s: {"service": s, "metrics": ["cpu_cores"]})],
    "logs": [("query_logs", lambda s: {"service": s, "phase": "POST"}), ("resolve_ip", lambda s: {"ip": "127.0.0.1"})],
    "traces": [("query_traces", lambda s: {"dst": s})],
    "k8s": [("get_k8s_state", lambda s: {"service": s}), ("resolve_ip", lambda s: {"ip": "127.0.0.1"})],
    "rca": [],
}
FOREIGN = {"metrics": "query_logs", "logs": "query_metrics", "traces": "query_logs", "k8s": "query_traces",
           "rca": "query_metrics"}
BAD_PARAMETER = {"metrics": ("query_metrics", lambda s: {"service": s, "metrics": ["cpu_cores"], "path": "../x"}),
                 "logs": ("query_logs", lambda s: {"service": s, "phase": "POST", "path": "../x"}),
                 "traces": ("query_traces", lambda s: {"dst": s, "path": "../x"}),
                 "k8s": ("get_k8s_state", lambda s: {"service": s, "path": "../x"}),
                 "rca": ("read_findings", lambda s: {"path": "../x"})}


def sandbox_smoke_role(prepared, role):
    root, _, _, receipt, stage, spec, manifest = load_stage_role(prepared, role)
    require_isolation_role(prepared, role)
    connection = spec["exec_settings"]["mcp_servers"][server_name(role)]
    expected = role_tools(role)

    async def scenario():
        parameters = StdioServerParameters(command=connection["command"], args=connection["args"],
                                           cwd=connection["cwd"], env=controlled_environment())
        counts = {}
        async with stdio_client(parameters) as (reader, writer):
            async with ClientSession(reader, writer) as client:
                initialized = await client.initialize()
                tools = await client.list_tools()
                if initialized.serverInfo.name != "tesis-p1-" + role or tuple(t.name for t in tools.tools) != expected:
                    raise ValueError("Catálogo MCP inesperado para el rol " + role)

                async def call(name, arguments):
                    result = await client.call_tool(name, arguments)
                    if result.isError:
                        raise ValueError("La herramienta MCP local no pudo completar " + name)
                    value = parse_json(result.content[0].text)
                    counts[name] = counts.get(name, 0) + len(value.get("citable_ids", []))
                    return value

                service = (await call("list_services", {}))["services"][0]
                await call("get_topology", {})
                for name, arguments in LOCAL_CALLS[role_of(role)]:
                    await call(name, arguments(service))
                if role_of(role) == "rca":
                    cursor = 0
                    while cursor is not None:
                        cursor = (await call("read_findings", {"cursor": cursor}))["next_cursor"]
                name, arguments = BAD_PARAMETER[role_of(role)]
                if not (await client.call_tool(name, arguments(service))).isError:
                    raise ValueError("El servidor aceptó un parámetro de archivo no autorizado")
                if not (await client.call_tool(FOREIGN[role_of(role)], {"service": service})).isError:
                    raise ValueError("El servidor aceptó una herramienta de otro rol")
        return counts

    async def bounded():
        return await asyncio.wait_for(scenario(), timeout=60)

    counts = asyncio.run(bounded())
    ready_evidence_role(root, role, receipt, manifest)
    report = {"status": "passed", "role": role, "case_id": receipt["case_id"],
              "source_manifest_sha256": receipt["source_manifest_sha256"], "model_called": False,
              "mcp_tools": list(expected), "citable_records_by_tool": counts,
              "invalid_file_parameter_rejected": True, "foreign_role_tool_rejected": True,
              "scope": "sandboxed_MCP_catalog_and_tools_only; not the native Codex agent catalog"}
    write_new(stage / "sandbox-smoke-report.json", report)
    return report
