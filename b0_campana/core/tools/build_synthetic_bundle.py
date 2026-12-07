"""Small neutral artificial data, with endpoints, nulls and uncollected sources."""
from pathlib import Path
import argparse

import pyarrow as pa
from bundle_support import absent, manifest, write_manifest, write_source


def build(root):
    root=Path(root)
    root.mkdir(parents=True,exist_ok=False)
    table=pa.table({'time':pa.array([0,719,720,1439,1440,None],type=pa.int64()),
                    'entity':pa.array(['service-a']*6,type=pa.string()),
                    'signal':pa.array(['signal-a']*6,type=pa.string()),
                    'value':pa.array([0.0,None,2.0,0.0,9.0,1.0],type=pa.float64())})
    source=write_source(root,'metrics',table,dict(timestamp='time',entity='entity',signal='signal',value='value'),'s','metrics_long_v1')
    doc=manifest([source,absent('logs'),absent('traces','not_collected'),absent('kubernetes')])
    write_manifest(root,doc)
    return doc


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',required=True)
    args=p.parse_args();build(args.output)
    print('Synthetic neutral bundle created; no diagnostic labels.')
