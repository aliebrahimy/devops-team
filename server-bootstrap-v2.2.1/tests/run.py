"""Local suite. No live storage test, no contact with AWX or remote servers."""
import os,subprocess,sys
from pathlib import Path
root=Path(__file__).resolve().parents[1]
env=dict(os.environ,ANSIBLE_CONFIG=str(root/'ansible.cfg'),ANSIBLE_NOCOLOR='1')
paths=env.get('ANSIBLE_COLLECTIONS_PATH','~/.ansible/collections:/usr/share/ansible/collections').split(':')
env['PYTHONPATH']=os.pathsep.join([str(Path(p).expanduser()) for p in paths]+[env.get('PYTHONPATH','')])
def run(*cmd):
    print('Running',*cmd,flush=True)
    subprocess.run(cmd,check=True,cwd=root,env=env)
for name in ['validate_package','local_smoke','openresty','v22_regression','hostname_modes','planning/storage','planning/probes','planning/migration','validation/contract','integration/collection_modules','schema/runtime','proxy_sync']:
    run(sys.executable,'tests/'+name+'.py')
run('ansible-playbook','-i','localhost,','tests/integration/role-syntax.yml','--syntax-check')
run('ansible-playbook','-i','localhost,','bootstrap-v2.yml','-e','@awx-storage-plan.yml','--syntax-check')
if '--full' in sys.argv:
    for mode in ('success','invalid-storage','strict','lenient'):
        run(sys.executable,'tests/integration/simulate.py',mode)
