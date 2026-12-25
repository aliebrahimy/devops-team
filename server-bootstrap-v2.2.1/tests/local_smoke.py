"""Non-destructive Linux checks. Run from the project root using Python 3."""
import concurrent.futures
import os
from pathlib import Path
import subprocess
import tempfile
import tarfile
import re, yaml
from jinja2 import Environment

root = Path(__file__).resolve().parents[1]
for script in (root/'roles').rglob('*.sh'):
    subprocess.run(['bash','-n',script],check=True)
with tarfile.open(next((root/'roles/openresty/files').glob('openresty-*.tar.gz'))) as archive:
    assert any(p.endswith('/ngx/balancer.lua') for p in archive.getnames())
for path in (root/'playbooks').glob('*.yml'):
    def parse(obj):
        if isinstance(obj,dict):
            for v in obj.values():parse(v)
        elif isinstance(obj,list):
            for v in obj:parse(v)
        elif isinstance(obj,str) and '{{' in obj:Environment().parse(obj)
    parse(yaml.safe_load(path.read_text()))
with tempfile.TemporaryDirectory(dir=root) as temp:
    d = Path(temp)
    assert subprocess.run(['findmnt','-rn','-o','SOURCE','--target',d],capture_output=True).returncode == 0
    assert subprocess.run(['findmnt','-rn','-o','SOURCE','--mountpoint',d],capture_output=True).returncode == 1
    listing=d/'servers'
    listing.write_text('0007 | plva107 | 192.0.2.1 | test | lab')
    def allocate(i):
        return subprocess.check_output(['bash',root/'roles/generate-hostname/update_server_list.sh',f'192.0.2.{i}','lab','test'],env=dict(os.environ,SERVER_PREPARATION_FILE=str(listing)),text=True).splitlines()[0]
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        assert set(pool.map(allocate,range(11,15))) == {f'inventory_hostname=plva{i}' for i in range(108,112)}
    assert len(listing.read_text().splitlines())==5
print('PASS: bash syntax, OpenResty archive, Jinja expressions, findmnt, parallel hostname allocation')
