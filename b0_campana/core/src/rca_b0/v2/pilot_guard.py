"""Worker-only filesystem/network confinement for approved pilot integration.

Code-level guard for trusted code, not a claim of an OS security sandbox.
"""
import os
from pathlib import Path
import sys


def install_guard(*,read_files,read_roots,write_roots):
    exact={os.path.normcase(os.path.abspath(p)) for p in read_files}
    readers=[Path(os.path.abspath(p)) for p in read_roots]
    writers=[Path(os.path.abspath(p)) for p in write_roots]
    def below(path,roots):
        return any(path==root or path.is_relative_to(root) for root in roots)
    def hook(event,args):
        if event.startswith('socket.') or event in ('subprocess.Popen','os.system','os.fork','os.posix_spawn'):
            raise PermissionError('PILOT_NETWORK_OR_PROCESS_DENIED')
        if event=='open':
            target=args[0]
            if isinstance(target,int):return
            path=Path(os.path.abspath(os.fsdecode(target)))
            mode,flags=args[1],args[2]
            writing=(isinstance(mode,str) and any(c in mode for c in 'wax+')) or (isinstance(flags,int) and flags & (os.O_WRONLY|os.O_RDWR|os.O_CREAT|os.O_TRUNC))
            if writing:
                if not below(path,writers):raise PermissionError('PILOT_WRITE_DENIED')
            elif os.path.normcase(str(path)) not in exact and not below(path,readers+writers):
                raise PermissionError('PILOT_READ_DENIED')
        elif event in ('os.listdir','os.scandir'):
            path=Path(os.path.abspath(os.fsdecode(args[0] or '.')))
            if not below(path,readers+writers):raise PermissionError('PILOT_DISCOVERY_DENIED')
        elif event in ('os.mkdir','os.remove','os.rmdir','os.rename'):
            paths=args[:2] if event=='os.rename' else args[:1]
            for target in paths:
                path=Path(os.path.abspath(os.fsdecode(target)))
                if not below(path,writers):raise PermissionError('PILOT_WRITE_DENIED')
    sys.addaudithook(hook)
    return dict(network='python_socket_audit_denied',filesystem='explicit_inputs_and_new_job_roots',
        os_security_boundary_verified=False)
