"""Adaptador explícito al paquete hermano. No usa su bucle LLM ni proveedores."""

import sys
import importlib.util
from pathlib import Path

from .io import LEGACY_ROOT

# No instalar ni escribir en agent_runtime. Los entrypoints y pruebas usan -B.
sys.dont_write_bytecode = True
# Cargar la dependencia por su ruta exacta: el importador normal enumera el
# directorio padre (agentes), que deliberadamente no es legible en el sandbox.
# No ampliar permisos al padre, donde viven otros casos y resultados.
package_path = LEGACY_ROOT / "agent_runtime"
existing = sys.modules.get("agent_runtime")
if existing is not None:
    if Path(existing.__file__).resolve() != (package_path / "__init__.py").resolve():
        raise ImportError("agent_runtime procede de una ubicación no autorizada")
else:
    spec = importlib.util.spec_from_file_location("agent_runtime", package_path / "__init__.py",
                                                 submodule_search_locations=[str(package_path)])
    module = importlib.util.module_from_spec(spec)
    sys.modules["agent_runtime"] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop("agent_runtime", None)
        raise

from agent_runtime.case_source import CaseSource, OnlineCaseSource  # noqa: E402
from agent_runtime.online_tools import OnlineToolBackend, observational_core  # noqa: E402
from agent_runtime.audit import canonical  # noqa: E402
from agent_runtime.diagnosis import ValidationError  # noqa: E402
from agent_runtime.llm import ToolSpec  # noqa: E402
from agent_runtime.tools import Evidence, ToolResult  # noqa: E402


class FrozenSource(CaseSource):
    def __init__(self, snapshot):
        from copy import deepcopy
        self._snapshot = deepcopy(snapshot)

    def snapshot(self):
        from copy import deepcopy
        return deepcopy(self._snapshot)
