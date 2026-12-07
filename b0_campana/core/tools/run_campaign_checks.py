"""Run the two official suites, keeping pytest temporary files and logs under core."""
import json
import os
from pathlib import Path
import subprocess
import sys


def main():
    core = Path(__file__).resolve().parents[1]
    project = core.parent
    results = []
    for mode, flags in (('normal', []), ('optimized', ['-O'])):
        command = [sys.executable, *flags, '-m', 'pytest', 'core/tests', '-q']
        environment = dict(os.environ, PYTHONDONTWRITEBYTECODE='1',
            PYTEST_ADDOPTS=f'--basetemp=core/.pytest_tmp_{mode} -o cache_dir=core/.pytest_cache --tb=no')
        run = subprocess.run(command, cwd=project, env=environment, capture_output=True, text=True)
        log = core / f'campaign_pytest_{mode}.log'
        log.write_text(run.stdout + run.stderr, encoding='utf-8')
        results.append(dict(mode=mode, command=command, returncode=run.returncode, log=log.name))
        print(f'{mode}: exit={run.returncode}; {log.name}', flush=True)
        print(run.stdout, flush=True)
        if run.stderr:print(run.stderr, file=sys.stderr, flush=True)
    (core/'campaign_check_results.json').write_text(json.dumps(results,indent=2)+'\n',encoding='utf-8')
    return int(any(row['returncode'] for row in results))


if __name__=='__main__':
    sys.exit(main())
