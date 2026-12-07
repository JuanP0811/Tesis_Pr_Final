"""Generate the packaged mirror of the public input schema; never an EGT schema."""
from pathlib import Path


def sync():
    root = Path(__file__).resolve().parents[1]
    original = root / "schemas/run-manifest.schema.json"
    resource = root / "src/rca_b0/resources/run-manifest.schema.json"
    resource.parent.mkdir(exist_ok=True)
    payload = original.read_bytes()
    if resource.exists() and resource.read_bytes() != payload:
        raise FileExistsError("Packaged schema differs: review and version explicitly")
    if not resource.exists():
        with resource.open("xb") as f:
            f.write(payload)


if __name__ == "__main__":
    sync()
