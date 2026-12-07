"""Cliente del exportador congelado `rca_exporter` (invocado como subproceso).

El ejecutor NUNCA importa `rca_exporter`; lo llama como
`python -B -m rca_exporter ...` con cwd en la carpeta `exportador/`, tal como
exige el enunciado. El `runner` (callable) es inyectable para pruebas: en
pruebas se usa un doble que nunca lanza un proceso real ni toca
`exportador/` de verdad.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Callable, Sequence


@dataclass
class ExportResult:
    returncode: int
    stdout: str
    stderr: str
    manifest_path: str
    manifest_exists: bool
    ok: bool


@dataclass
class ProcessResult:
    returncode: int
    stdout: str = ""
    stderr: str = ""


class RealSubprocessRunner:
    """Ejecuta el modulo en su cwd; pruebas CLI con un modulo falso."""

    def __call__(self, argv: Sequence[str], cwd: str) -> ProcessResult:
        import subprocess  # import local a proposito

        proc = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=1800)
        return ProcessResult(proc.returncode, proc.stdout, proc.stderr)


class ExporterClient:
    def __init__(
        self,
        exportador_dir: str,
        python_bin: str = "python",
        runner: Callable[[Sequence[str], str], ProcessResult] | None = None,
    ):
        self.exportador_dir = exportador_dir
        self.python_bin = python_bin
        self.runner = runner or RealSubprocessRunner()

    def build_argv(
        self,
        *,
        case_id: str,
        t_inject: str,
        pre_seconds: int,
        post_seconds: int,
        topology_file: str,
        other_injections: Sequence[str],
        output_dir: str,
        kube_context: str = "docker-desktop",
        first_case: bool = False,
        other_intervals=None,
        require_clean_window: bool = False,
        overwrite: bool = False,
    ) -> list[str]:
        argv = [
            self.python_bin,
            "-B",
            "-m",
            "rca_exporter",
            "--case-id",
            case_id,
            "--t-inject",
            t_inject,
            "--pre-seconds",
            str(pre_seconds),
            "--post-seconds",
            str(post_seconds),
            "--topology-file",
            topology_file,
            "--output-dir",
            output_dir,
            "--kube-context",
            kube_context,
        ]
        if other_injections:
            argv += ["--other-injections", ",".join(other_injections)]
        if other_intervals is not None:
            argv += ["--other-intervals", ",".join(f"{start}/{end or ''}" for start, end in other_intervals)]
        if require_clean_window:
            argv.append("--require-clean-window")
        if overwrite:
            argv.append("--overwrite")
        if first_case and not other_injections:
            argv.append("--allow-unknown-window-cleanliness")
        return argv

    def export_case(
        self,
        *,
        case_id: str,
        t_inject: str,
        pre_seconds: int,
        post_seconds: int,
        topology_file: str,
        other_injections: Sequence[str],
        output_dir: str,
        kube_context: str = "docker-desktop",
        first_case: bool = False,
        other_intervals=None,
        require_clean_window: bool = False,
        overwrite: bool = False,
    ) -> ExportResult:
        argv = self.build_argv(
            case_id=case_id,
            t_inject=t_inject,
            pre_seconds=pre_seconds,
            post_seconds=post_seconds,
            topology_file=topology_file,
            other_injections=other_injections,
            output_dir=output_dir,
            kube_context=kube_context,
            first_case=first_case,
            other_intervals=other_intervals,
            require_clean_window=require_clean_window,
            overwrite=overwrite,
        )
        result = self.runner(argv, self.exportador_dir)
        manifest_path = os.path.join(output_dir, case_id, "manifest.json")
        manifest_exists = os.path.exists(manifest_path)
        ok = result.returncode == 0 and manifest_exists
        return ExportResult(
            returncode=result.returncode,
            stdout=result.stdout,
            stderr=result.stderr,
            manifest_path=manifest_path,
            manifest_exists=manifest_exists,
            ok=ok,
        )
