import os
import tempfile
import unittest

from ejecutor.exporter import ExporterClient, ProcessResult


class FakeExporterRunner:
    """Doble de pruebas: no lanza `python -m rca_exporter` real. Simula que
    el proceso crea manifest.json cuando se le pide (returncode controlable)."""

    def __init__(self, returncode=0, create_manifest=True):
        self.returncode = returncode
        self.create_manifest = create_manifest
        self.calls = []

    def __call__(self, argv, cwd):
        self.calls.append((list(argv), cwd))
        if self.create_manifest and self.returncode == 0:
            case_id = argv[argv.index("--case-id") + 1]
            out_dir = argv[argv.index("--output-dir") + 1]
            case_dir = os.path.join(out_dir, case_id)
            os.makedirs(case_dir, exist_ok=True)
            with open(os.path.join(case_dir, "manifest.json"), "w", encoding="utf-8") as fh:
                fh.write("{}")
        return ProcessResult(self.returncode, "ok", "")


class TestExporterClient(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="exp_test_")

    def test_build_argv_has_required_fields(self):
        client = ExporterClient("exportador", runner=FakeExporterRunner())
        argv = client.build_argv(
            case_id="case-2001",
            t_inject="2030-01-01T00:00:00Z",
            pre_seconds=300,
            post_seconds=300,
            topology_file="topo.txt",
            other_injections=[],
            output_dir=self.tmp,
            first_case=True,
        )
        self.assertIn("--case-id", argv)
        self.assertIn("case-2001", argv)
        self.assertIn("--allow-unknown-window-cleanliness", argv)
        self.assertEqual(argv[:4], ["python", "-B", "-m", "rca_exporter"])

    def test_other_injections_grows_with_each_case(self):
        client = ExporterClient("exportador", runner=FakeExporterRunner())
        argv1 = client.build_argv(
            case_id="case-2001", t_inject="t1", pre_seconds=300, post_seconds=300,
            topology_file="topo.txt", other_injections=[], output_dir=self.tmp, first_case=True,
        )
        self.assertNotIn("--other-injections", argv1)

        argv2 = client.build_argv(
            case_id="case-2002", t_inject="t2", pre_seconds=300, post_seconds=300,
            topology_file="topo.txt", other_injections=["t1"], output_dir=self.tmp, first_case=False,
        )
        self.assertIn("--other-injections", argv2)
        self.assertIn("t1", argv2)

        argv3 = client.build_argv(
            case_id="case-2003", t_inject="t3", pre_seconds=300, post_seconds=300,
            topology_file="topo.txt", other_injections=["t1", "t2"], output_dir=self.tmp, first_case=False,
        )
        idx = argv3.index("--other-injections") + 1
        self.assertEqual(argv3[idx], "t1,t2")

    def test_export_ok_when_returncode_zero_and_manifest_exists(self):
        runner = FakeExporterRunner(returncode=0, create_manifest=True)
        client = ExporterClient("exportador", runner=runner)
        result = client.export_case(
            case_id="case-2001", t_inject="t", pre_seconds=300, post_seconds=300,
            topology_file="topo.txt", other_injections=[], output_dir=self.tmp, first_case=True,
        )
        self.assertTrue(result.ok)
        self.assertTrue(result.manifest_exists)

    def test_export_fallido_when_manifest_missing(self):
        runner = FakeExporterRunner(returncode=0, create_manifest=False)
        client = ExporterClient("exportador", runner=runner)
        result = client.export_case(
            case_id="case-2002", t_inject="t", pre_seconds=300, post_seconds=300,
            topology_file="topo.txt", other_injections=[], output_dir=self.tmp, first_case=False,
        )
        self.assertFalse(result.ok)
        self.assertFalse(result.manifest_exists)

    def test_export_fallido_when_nonzero_returncode(self):
        runner = FakeExporterRunner(returncode=3, create_manifest=True)
        client = ExporterClient("exportador", runner=runner)
        result = client.export_case(
            case_id="case-2003", t_inject="t", pre_seconds=300, post_seconds=300,
            topology_file="topo.txt", other_injections=[], output_dir=self.tmp, first_case=False,
        )
        self.assertFalse(result.ok)


if __name__ == "__main__":
    unittest.main()
