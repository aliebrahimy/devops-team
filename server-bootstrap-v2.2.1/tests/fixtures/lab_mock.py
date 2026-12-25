from ansible.plugins.action import ActionBase
from pathlib import Path
import base64
class ActionModule(ActionBase):
 _requires_connection=False
 def run(self,tmp=None,task_vars=None):
  v=task_vars
  a=self._task.args
  m=a['kind'];p=a['params'];reg=self._task.register
  h=v['inventory_hostname']; role=v.get('role_name','main')
  cmd=(p.get('argv') or [''])[0]
  with open('effects.log','a') as f:f.write(f'{h} {role} {m} {cmd}\n')
  out='';rc=0
  ret={'changed':m in ['package','template','hostname','pip','copy','lineinfile'],'stderr':'','content':base64.b64encode(b'dummy').decode(),'stat':dict(exists=reg!='openresty_marker',executable=True,isreg=True,isdir=True,mode='0755'),'files':[],'matched':0,'path':'/mock','public_key':'fake'}
  if m=='bootstrap_storage':
   if v.get('bad_storage') and h.endswith('_11'):return dict(failed=True,msg='Insufficient free extents')
   actions=[dict(kind='vg',action='create',vg='vg_opt',pvs=['/dev/sdf']),dict(kind='lv',action='create',vg='vg_opt',lv='lv_opt',size='1048576K'),dict(kind='filesystem',fs='xfs',dev='/dev/vg_opt/lv_opt'),dict(kind='mount',dev='/dev/vg_opt/lv_opt',fs='xfs',path='/opt',persisted=False,mounted=False)]
   ret.update(actions=actions[{'storage_probe':0,'disks_before':0,'after_vg':1,'after_lv':2,'after_fs':3,'storage_verified':4}[reg]:],fingerprint='fixture')
  if m in ['lvg','lvol','filesystem','mount']:ret['changed']=True
  if role=='nginx' and h.endswith('_11') and v.get('bad_nginx'):return dict(failed=True,msg='install failed')
  if reg=='srvb_zbx_sync':out='PROXY_UNCHANGED'
  if reg=='hostname_file':ret['content']=base64.b64encode(b'{"target_ip":"192.0.2.11","final_hostname":"web01"}').decode()
  if m=='uri':
   import time
   vals={'zabbix_auth':'mock','zabbix_proxies':[dict(name='test',proxyid='20',state=2,compatibility=1,hosts=12)],'zabbix_monitoring_hosts':[dict(host='monitor',hostid='1',status=0)],'zabbix_metrics':[dict(hostid='1',key_=k,lastvalue=10,state=0,status=0,lastclock=int(time.time())) for k in ['system.cpu.util','vm.memory.utilization']]}
   ret['json']={'result':vals.get(reg,[])}
  if m=='template':
   src=self._find_needle('templates',p['src'])
   rendered=self._templar.template(Path(src).read_text(),preserve_trailing_newlines=True)
   ret['rendered_length']=len(rendered)
   if p['src'].endswith('nginx_auto_monitor.json.j2'):
    import json
    settings=json.loads(rendered) if isinstance(rendered,str) else rendered
    Path(h+'.json').write_text(json.dumps(settings))
   if p['src']=='nginx.conf.j2':Path(h+'.conf').write_text(rendered)
   if p['src']=='add-host-to-zabbix.sh.j2':Path(h+'.group').write_text(next(x for x in rendered.splitlines() if x.startswith('HOST_GROUP_NAMES=')))
  if m=='copy' and p.get('src') and not p.get('remote_src'):self._find_needle('files',p['src'])
  if m=='service_facts':ret['ansible_facts']={'services':{('openresty.service' if v.get('stack')=='openresty' or h.startswith('web') else 'nginx.service'):{'state':'running','status':'enabled'}}}
  if m=='setup':
   ip=dict(address=v.get('row',{}).get('ip','192.0.2.11'),netmask='255.255.255.0',interface='eth0')
   ret['ansible_facts']=dict(ansible_user_id='root',ansible_os_family='Debian',ansible_distribution='Ubuntu',ansible_distribution_major_version='22',ansible_distribution_version='22.04',ansible_system='Linux',ansible_default_ipv4=ip,ansible_eth0=dict(ipv4=ip),ansible_architecture='x86_64',ansible_hostname='web01')
  if reg=='keepalived_calculated_prefix':out='24'
  if reg=='script_output':out='inventory_hostname=plva108\nallocation_status=CREATED'
  if reg=='lsyncd_effective_unit':out='/usr/bin/lsyncd /etc/lsyncd/lsyncd.conf.lua'
  ret.update(rc=rc,stdout=out,stdout_lines=out.splitlines())
  return ret
