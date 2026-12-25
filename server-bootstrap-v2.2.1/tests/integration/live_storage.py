"""Opt-in disposable lab only. Does not remove created resources."""
from pathlib import Path
import argparse,ipaddress,subprocess,re,json,os
root=Path(__file__).resolve().parents[2]
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--ip',required=True,type=ipaddress.IPv4Address)
parser.add_argument('--blank-disk',required=True)
parser.add_argument('--commit-to-disposable-lab',action='store_true')
args=parser.parse_args()
if not re.fullmatch('/dev/disk/by-id/[A-Za-z0-9._+-]+',args.blank_disk):
    parser.error('Use a stable /dev/disk/by-id path for a blank lab disk')
lv=dict(lv_name='one',filesystem='ext4',size='512M',mount_point='/mnt/srvb_test_one')
other=dict(lv_name='two',filesystem='xfs',size='512M',mount_point='/mnt/srvb_test_two')
r=dict(api_version='2.0',request=dict(project_name='disposable-lvm',execution_mode='plan',preflight='live'),
       connection=dict(ansible_user='root',privilege_mode='direct_root'),
       targets=[dict(target_ip=str(args.ip),hostname=dict(mode='manual',value='test'),operations=['lvm'])],
       storage_plans=[dict(target_ip=str(args.ip),volume_groups=[dict(vg_name='srvb_test',physical_volumes=[args.blank_disk],logical_volumes=[lv,other])])])
def run():
    p=subprocess.run(['ansible-playbook','-i','localhost,','bootstrap-v2.yml','-e',json.dumps({'request_v2':r})],cwd=root,
                     capture_output=True,text=True,env=dict(os.environ,ANSIBLE_NOCOLOR='1',ANSIBLE_STDOUT_CALLBACK='default',ANSIBLE_CONFIG=str(root/'ansible.cfg')))
    if p.returncode:raise RuntimeError(p.stdout[-1400:])
    result=json.JSONDecoder().raw_decode(p.stdout.split('"bootstrap_results": ',1)[1])[0][0]
    print(result)
    return result
preview=run()
if args.commit_to_disposable_lab:
    if preview['status']!='PLANNED' or not any(a['kind']=='vg' and a['action']=='create' for a in preview['storage_actions']):
        raise RuntimeError('Expected a new disposable VG')
    r.update(security=dict(apply_acknowledgement=True))
    r['request']['execution_mode']='apply'
    if run()['status']!='SUCCESS':raise RuntimeError('First apply failed')
    repeat=run()
    if repeat['storage_actions'] or repeat['operations'][0]['changed']:raise RuntimeError('Second apply did not converge')
