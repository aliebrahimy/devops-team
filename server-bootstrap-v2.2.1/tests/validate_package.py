"""Run from the project root using Python with PyYAML and jsonschema."""
import json
from pathlib import Path
import yaml
import jsonschema
root = Path(__file__).resolve().parents[1]
def read_yaml(filename):
    return yaml.safe_load((root / filename).read_text())
expected = set('set-hostname generate-hostname ad-realm-join update-sshconfig lvm nginx openresty haproxy redis keepalived lsyncd zabbix app-server'.split())
assert {p.name for p in (root/'roles').iterdir() if p.is_dir()} == expected
assert [p['import_playbook'] for p in read_yaml('bootstrap-v2.yml')[:3]] == ['playbooks/'+s+'.yml' for s in ('validate','plan','apply')]
for path in root.rglob('*.y*ml'):
    if path.suffix in ('.yml','.yaml'):
        list(yaml.safe_load_all(path.read_text()))
found = set()
def check(obj):
    if isinstance(obj, list):
        for v in obj:
            check(v)
    elif isinstance(obj, dict):
        for k,v in obj.items():
            if k in ('ansible.builtin.include_role','ansible.builtin.import_role'):
                role = v['name']
                found.add(role)
                for folder,key in [('tasks','tasks_from'),('defaults','defaults_from')]:
                    if folder == 'tasks' or key in v:
                        assert list((root/'roles'/role/folder).glob(v.get(key,'main')+'.y*ml')), role
            check(v)
for f in root.glob('playbooks/*.yml'): check(read_yaml(f))
assert found == expected
schema = json.loads((root/'schemas/request-v2.json').read_text())
sample = read_yaml('awx-extra-vars-v2-example.yml')['request_v2']
jsonschema.validate(sample,schema)
assert sample['request']['execution_mode'] == 'plan'
assert (root/'plugins/filter/request_v2.py').is_file()
print('PASS: YAML, imports, 13 roles, filters path and sample plan schema')
