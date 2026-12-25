"""Offline regression tests. No daemon, SSH, API or disk operations."""
from pathlib import Path
import copy
import json
import runpy
import subprocess
from unittest.mock import patch
import jinja2
import jsonschema
import yaml

root = Path(__file__).resolve().parents[1]
def read(p):
    return (root/p).read_text()
filters = runpy.run_path(str(root/'plugins/filter/request_v2.py'))['FilterModule']()
req = yaml.safe_load(read('awx-openresty-plan.yml'))['request_v2']
jsonschema.validate(req, json.loads(read('schemas/request-v2.json')))
assert req['request']['execution_mode']=='plan'
assert filters.normalize_web(req)==req
legacy = copy.deepcopy(req)
profile = legacy['profiles']['monitoring'][0]
profile['nginx'] = profile.pop('openresty')
profile['type']='nginx'
legacy['topology']['ha_groups'][0]['service']='nginx'
for t in legacy['targets']:
    t['operations'][-1]='zabbix-config-for-nginx'
normalized=filters.normalize_web(legacy)
assert normalized['topology']['ha_groups'][0]['service']=='openresty'
assert normalized['targets']==req['targets']
assert legacy['targets'][0]['operations'][-1]=='zabbix-config-for-nginx'
for change in ('stack','duplicate','ha','uri'):
    bad=copy.deepcopy(req)
    t=bad['targets'][0]
    if change=='stack': t['stack']='nginx'
    if change=='duplicate': t['operations'].append('zabbix-config-for-nginx')
    if change=='ha': bad['topology']['ha_groups'][0]['service']='haproxy'
    if change=='uri': bad['profiles']['monitoring'][0]['openresty']['uri_checks']=[{}]
    try:
        filters.normalize_web(bad)
    except ValueError:
        continue
    raise AssertionError(change)
collector=runpy.run_path(str(root/'roles/zabbix/monitoring/nginx/scripts/nginx_auto_monitor.py'))
env=jinja2.Environment(undefined=jinja2.StrictUndefined)
env.filters['bool']=bool
tpl=env.from_string(read('roles/openresty/templates/nginx.conf.j2'))
conf=tpl.render(openresty_listen_port=8080)
assert 'stub_status;' not in tpl.render(openresty_listen_port=8080,openresty_stub_status_enabled=False)
assert 'deny all;' in conf
prefix='/usr/local/openresty/nginx'
cfg=dict(service='openresty',nginx_binary='/usr/local/openresty/bin/openresty',
         nginx_config=prefix+'/conf/nginx.conf',nginx_prefix=prefix)
def result(cmd,**kwargs):
    if cmd[0]=='systemctl':
        assert cmd[-1]=='openresty.service'
        return subprocess.CompletedProcess(cmd,0,'')
    if '-V' in cmd: return subprocess.CompletedProcess(cmd,0,'','test')
    assert cmd==[cfg['nginx_binary'],'-c',cfg['nginx_config'],'-T']
    return subprocess.CompletedProcess(cmd,0,'# configuration file '+cfg['nginx_config']+':\n'+conf)
with patch('subprocess.run',side_effect=result):
    d=collector['make_discovery'](cfg)
    server=next(iter(d['servers'].values()))
    assert server['logs'][0]['path']=='/opt/openresty/logs/access.log'
    assert '$request_time' in server['logs'][0]['format_text']
    assert collector['stub_urls'](d,cfg)[0][0]=='http://127.0.0.1:8080/stub_status'
with patch('subprocess.run',side_effect=FileNotFoundError) as run:
    assert not collector['find_binary_and_args'](cfg)[2]
    assert run.call_count==1
print('PASS: V2, legacy HA, mismatches, log path, response time, status URL, strict binary selection')
