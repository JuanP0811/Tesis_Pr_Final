"""Hash only Python files and JSON resources in a supplied rca_b0 source tree."""
import argparse
import hashlib
import json
from pathlib import Path


def hashes(root):
    root = Path(root)
    if not root.is_dir() or root.is_symlink():
        raise ValueError('Expected a non-symlink rca_b0 source directory')
    result = {}
    for path in sorted(root.rglob('*')):
        if path.is_symlink():
            raise ValueError('Symlinks are not accepted')
        if path.is_file() and (path.suffix == '.py' or
                path.suffix == '.json' and path.relative_to(root).parts[0] == 'resources'):
            result[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source_tree', type=Path)
    args = parser.parse_args()
    print(json.dumps(hashes(args.source_tree), sort_keys=True, indent=2))


if __name__ == '__main__':
    main()
