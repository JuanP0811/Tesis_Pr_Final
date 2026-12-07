"""Recorrido MCP real dentro del sandbox, sin agente ni solicitud LLM."""

import asyncio

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .case import B1_TOOLS
from .finalize import finalize
from .io import parse_json, write_new
from .isolation import load_stage
from .launcher import ready_evidence, require_isolation
from .process import controlled_environment


def sandbox_smoke(prepared):
    root, _, _, receipt, stage, spec, manifest = load_stage(prepared)
    require_isolation(prepared)
    connection = spec["exec_settings"]["mcp_servers"]["tesis_b1"]

    async def scenario():
        parameters = StdioServerParameters(command=connection["command"], args=connection["args"],
                                           cwd=connection["cwd"], env=controlled_environment())
        responses = {}
        async with stdio_client(parameters) as (reader, writer):
            async with ClientSession(reader, writer) as client:
                initialized = await client.initialize()
                tools = await client.list_tools()
                if initialized.serverInfo.name != "tesis-b1" or tuple(t.name for t in tools.tools) != B1_TOOLS:
                    raise ValueError("Catálogo MCP inesperado")

                async def call(name, arguments):
                    result = await client.call_tool(name, arguments)
                    if result.isError:
                        raise ValueError("La herramienta MCP local no pudo completar " + name)
                    value = parse_json(result.content[0].text)
                    responses[name] = len(value.get("citable_ids", []))
                    return value

                services = (await call("list_services", {}))["services"]
                await call("get_topology", {})
                service = services[0]
                for name, arguments in (
                    ("query_metrics", {"service": service, "metrics": ["cpu_cores"]}),
                    ("query_logs", {"service": service, "phase": "POST"}),
                    ("query_traces", {"dst": service}),
                    ("get_k8s_state", {"service": service}),
                    ("resolve_ip", {"ip": "127.0.0.1"}),
                ):
                    await call(name, arguments)
                invalid = await client.call_tool("query_logs", {
                    "service": service, "phase": "POST", "path": "../not-authorized"})
                if not invalid.isError:
                    raise ValueError("El servidor aceptó un parámetro de archivo no autorizado")
        return responses

    async def bounded():
        return await asyncio.wait_for(scenario(), timeout=60)

    responses = asyncio.run(bounded())
    ready_evidence(root, receipt, manifest)
    report = {"status": "passed", "case_id": receipt["case_id"],
              "source_manifest_sha256": receipt["source_manifest_sha256"], "model_called": False,
              "mcp_tools": list(B1_TOOLS), "citable_records_by_tool": responses,
              "invalid_file_parameter_rejected": True,
              "scope": "sandboxed_MCP_catalog_and_tools_only; not the native Codex agent catalog"}
    write_new(stage / "sandbox-smoke-report.json", report)
    diagnosis = {"status": "abstained", "ranking": [], "evidence_interpretations": [],
                 "limitations": ["Prueba local MCP dentro del sandbox, sin modelo ni inferencia causal."]}
    path = stage / "local-scripted-diagnosis.json"
    write_new(path, diagnosis)
    execution = finalize(root, path, execution_kind="offline_sandbox_wiring_test")
    return {"sandbox_smoke": report, "execution": execution}
