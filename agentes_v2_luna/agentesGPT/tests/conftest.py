import asyncio
from pathlib import Path
import shutil
import socket
import tempfile

import pytest

from rca_gpt.case import B1Config, prepare_case
from rca_gpt.io import ROOT


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    # Crear la comunicación interna de asyncio antes de bloquear conexiones.
    loop = asyncio.new_event_loop()

    def denied(*args, **kwargs):
        raise AssertionError("La suite debe permanecer sin red")

    monkeypatch.setattr(socket, "getaddrinfo", denied)
    monkeypatch.setattr(socket, "create_connection", denied)
    monkeypatch.setattr(socket.socket, "connect", denied)
    monkeypatch.setattr(socket.socket, "connect_ex", denied)
    yield loop
    loop.close()


@pytest.fixture
def workspace():
    parent = ROOT / ".test-work"
    parent.mkdir(exist_ok=True)
    directory = Path(tempfile.mkdtemp(dir=parent))
    yield directory
    # Eliminación confinada al directorio temporal creado por esta fixture.
    assert directory.resolve().is_relative_to(parent.resolve()) and directory != parent
    shutil.rmtree(directory)


@pytest.fixture
def case_dir():
    return ROOT.parent / "fixtures_reales/case-dev0001"


@pytest.fixture
def prepared(workspace, case_dir):
    return prepare_case(case_dir, workspace / "run", case_id="case-0001")


@pytest.fixture
def prepare(workspace, case_dir):
    def factory(name="run", **config):
        return prepare_case(case_dir, workspace / name, case_id="case-0001", config=B1Config(**config))
    return factory
