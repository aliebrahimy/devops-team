import os,shutil,yaml
from pathlib import Path
from ansible.parsing.mod_args import ModuleArgsParser
import subprocess,tempfile,sys,json
src=Path(__file__).resolve().parents[2]
tmp=tempfile.TemporaryDirectory()
os.chdir(tmp.name)
Path('action_plugins').mkdir()
shutil.copy(src/'tests/fixtures/lab_mock.py','action_plugins')

for name in ['roles','playbooks','plugins','library','schemas','vars']:
 shutil.copytree(src/name,name,dirs_exist_ok=True)
for name in ['bootstrap-v2.yml','ansible.cfg']:
 shutil.copy(src/name,name)
def write(p,x):Path(p).write_text(yaml.safe_dump(x,sort_keys=False,width=1000))
def convert(tasks):
 for t in tasks:
  if 'block' in t:
   for b in ['block','rescue','always']:convert(t.get(b,[]))
   continue
  mod,args,_=ModuleArgsParser(t).parse(skip_action_validation=True)
  m=mod.split('.')[-1]
  if m in ['include_tasks','import_tasks','include_role','import_role','debug','assert','fail','meta','set_fact','add_host','set_stats']:continue
  t.pop(mod)
  t.pop('args',None)
  t['lab_mock']={'kind':m,'params':args}
for p in [*Path('roles').rglob('*.y*ml'),*Path('playbooks').glob('*.yml')]:

 if not {'handlers','tasks','playbooks'}.intersection(p.parts):continue
 obj=yaml.safe_load(p.read_text())
 if not obj:continue
 if 'playbooks' in p.parts and 'hosts' in obj[0]:
  for play in obj:
   for k in ['tasks','pre_tasks','post_tasks']:convert(play.get(k,[]))
 else:convert(obj)
 write(p,obj)

s=yaml.safe_load((src/'awx-extra-vars-v2-example.yml').read_text())
r=s['request_v2']
r['request'].update(execution_mode='apply',preflight='live')
r['security'].update(apply_acknowledgement=True,sshconfig_acknowledgement=True)
for i,(stack,op) in enumerate([('redis','install-redis'),('haproxy','install-haproxy'),('openresty','install-openresty'),('app','app_server')],13):
 r['targets'].append(dict(target_ip='192.0.2.'+str(i),stack=stack,operations=[op],hostname=dict(mode='manual',value='node'+str(i))))
t=r['targets'][0]
t['hostname']={'mode':'generated'}
t['operations']+=['generate-hostname','update-sshconfig','ad-realm-join']
s['ansible_connection']='local'
write('full.yml',s)
env=dict(os.environ,ANSIBLE_CONFIG=str(Path('ansible.cfg').resolve()),ANSIBLE_ROLES_PATH=str(Path('roles').resolve()),
         ZABBIX_USER='mock',ZABBIX_URL='https://zabbix.invalid',ZABBIX_PASSWORD='mock',
         ZABBIX_PROXY_MAP_JSON='{"test":"192.0.2.40"}',ZABBIX_PROXY_MONITORING_HOSTS_JSON='{"test":"monitor"}',
         CONTROLLER_HOST='https://controller.invalid',CONTROLLER_OAUTH_TOKEN='mock',GITLAB_SSH_KEY_FILE=str(Path('full.yml').resolve()),
         AD_JOIN_USER='test',AD_JOIN_PASS='mock',ANSIBLE_NOCOLOR='1')
mode=sys.argv[1] if len(sys.argv)>1 else 'success'
assert mode in ['success','invalid-storage','strict','lenient']
if mode=='invalid-storage':s['bad_storage']=True
if mode in ('strict','lenient'):s['bad_nginx']=True
if mode=='lenient':r['operations_policy']['fail_on_partial_execution']=False
write('full.yml',s)
proc=subprocess.run(['ansible-playbook','-i','localhost,','bootstrap-v2.yml','-e','@full.yml'],env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=240)
log=proc.stdout
if '"bootstrap_results": [' not in log:
 print(log[-1200:])
 sys.exit(1)
results=json.JSONDecoder().raw_decode(log.split('"bootstrap_results": ',1)[1])[0]
print(mode,proc.returncode,[(x['target_ip'],x['status']) for x in results])
assert len(results)==6
assert proc.returncode==(2 if mode in ('strict','invalid-storage') else 0)
effects=Path('effects.log').read_text().splitlines()
if mode=='success':
 assert all(x['status']=='SUCCESS' for x in results)
 assert {p.name for p in Path('roles').iterdir() if p.is_dir()}<={x.split()[1] for x in effects}
 assert all(any(' '+k+' ' in x for x in effects) for k in ['lvg','lvol','filesystem','mount'])
elif mode=='invalid-storage':
 assert all(x['status']=='VALIDATION_FAILED' for x in results)
 assert not any(x.split()[1] not in ('main','zabbix') for x in effects)
else:
 assert results[0]['status']=='PARTIAL_FAILURE'
 assert any(o['status']=='FAILED' and o['name']=='install-nginx' for o in results[0]['operations'])
 assert results[0]['operations'][-1]['status']=='SKIPPED'
 assert all(x['status']=='SUCCESS' for x in results[1:])
