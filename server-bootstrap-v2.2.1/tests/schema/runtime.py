"""Check request rejection and AWX reporting. Cases only use offline mode."""
import concurrent.futures,copy,subprocess,yaml,json,os
from pathlib import Path
root=Path(__file__).resolve().parents[2]
base=yaml.safe_load((root/'awx-extra-vars-v2-example.yml').read_text())
def test(case):
    v=copy.deepcopy(base)
    r=v['request_v2']
    if case=='duplicate':r['targets'].append(r['targets'][0])
    if case=='manual':v['selected_operations']=['install-redis']
    if case=='policy':r['operations_policy']['fail_on_unassigned_operation']='true'
    if case=='vip':r['topology']['ha_groups'][0]['keepalived']['vip']='999.0.2.1'
    if case=='fs':r['storage_profiles'][0]['volume_groups'][0]['logical_volumes'][0]['filesystem']='other'
    if case=='apply':r['request']['execution_mode']='apply'
    if case=='openresty':v=yaml.safe_load((root/'awx-openresty-plan.yml').read_text())
    proc=subprocess.run(['ansible-playbook','-i','localhost,','bootstrap-v2.yml','-e',json.dumps(v)],cwd=root,env=dict(os.environ,ANSIBLE_NOCOLOR='1',ANSIBLE_CONFIG=str(root/'ansible.cfg')),stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=90)
    valid=case in ('plan','openresty')
    assert proc.returncode==(0 if valid else 2),(case,proc.stdout[-600:])
    assert 'Publish machine-readable summary' in proc.stdout
    assert ('"status": "PLANNED"' if valid else '"status": "VALIDATION_FAILED"') in proc.stdout
    assert 'changed: [' not in proc.stdout
    print(case,'PASS')
with concurrent.futures.ThreadPoolExecutor(2) as pool:
    list(pool.map(test,'plan openresty duplicate manual policy vip fs apply'.split()))
