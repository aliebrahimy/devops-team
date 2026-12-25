from pathlib import Path
import copy,runpy,unittest,yaml
root=Path(__file__).resolve().parents[2]
f=runpy.run_path(str(root/'plugins/filter/request_v2.py'))
build=f['build']
base=yaml.safe_load((root/'awx-extra-vars-v2-example.yml').read_text())['request_v2']
class Contract(unittest.TestCase):
    def setUp(self):
        self.r=copy.deepcopy(base)
        self.t=self.r['targets'][0]
        self.g=self.r['topology']['ha_groups'][0]
        self.p=self.r['storage_plans'][0]
        self.v=self.r['storage_profiles'][0]['volume_groups'][0]
    def test_sample(self):
        m=build(self.r)
        self.assertTrue(m['valid'],m)
        self.assertIn('lsyncd',m['rows'][0]['ops'])
        self.assertNotIn('lsyncd',m['rows'][1]['ops'])
        self.assertEqual(len(m['ops']),len(set(m['ops'])))
    def test_shared_storage(self):
        other=self.r['targets'][1]
        other['operations'].append('lvm')
        p=copy.deepcopy(self.p)
        p['target_ip']=other['target_ip']
        p['overrides']['volume_groups']['vg_opt']['physical_volumes']=['/dev/sdg']
        self.r['storage_plans'].append(p)
        m=build(self.r)
        self.assertEqual([x['storage']['volume_groups'][0]['physical_volumes'] for x in m['rows']],[['/dev/sdf'],['/dev/sdg']])
    def test_direct(self):
        self.v.update(physical_volumes=['/dev/sdf'])
        self.r['storage_plans']=[dict(target_ip=self.t['target_ip'],volume_groups=[self.v])]
        self.assertTrue(build(self.r)['valid'])
    def test_unused_plan_warning(self):
        self.r['operations_policy']['fail_on_unassigned_operation']=False
        self.t['operations'].remove('lvm')
        m=build(self.r)
        self.assertTrue(m['valid'] and m['warnings'] and 'lvm' not in m['ops'])
    def test_manual(self):
        self.assertFalse(build(base,True)['valid'])
    def test_sudo_separate(self):
        self.r['connection']=dict(ansible_user='lab',privilege_mode='sudo')
        self.assertTrue(build(self.r)['valid'])
    def test_summary(self):
        m=build(base);m['apply']=True
        log={'set-hostname':dict(status='SUCCESS'),'lvm':dict(status='FAILED',error='disk')}
        results=f['report'](base,m,{'srvb_192_0_2_11':dict(operation_log=log)},'',{})
        self.assertEqual(results[0]['status'],'PARTIAL_FAILURE')
        self.assertEqual(results[0]['errors'],['disk'])
        self.assertEqual(results[0]['operations'][-1]['status'],'SKIPPED')
def reject(name,fn):
    def test(self):
        fn(self)
        self.assertFalse(build(self.r)['valid'])
    setattr(Contract,'test_'+name,test)
reject('dual',lambda s:s.p.update(volume_groups=[dict(s.v,physical_volumes=['/dev/sdc'])]))
reject('missingPV',lambda s:s.p.pop('overrides'))
reject('missingProfile',lambda s:s.p.update(profile='unknown'))
reject('unknownVG',lambda s:s.p['overrides']['volume_groups'].update(other={'physical_volumes':['/dev/sdf']}))
reject('duplicatePlan',lambda s:s.r['storage_plans'].append(s.p))
reject('absentPlan',lambda s:s.r.pop('storage_plans'))
reject('unusedPlan',lambda s:s.t['operations'].remove('lvm'))
reject('invalidFS',lambda s:s.v['logical_volumes'][0].update(filesystem='bad'))
reject('missingHostname',lambda s:s.t.pop('hostname'))
reject('invalidPolicy',lambda s:s.r['operations_policy'].update(fail_on_partial_execution='false'))
reject('unsafeApply',lambda s:s.r['request'].update(execution_mode='apply',preflight='live'))
reject('offlineApply',lambda s:(s.r['request'].update(execution_mode='apply'),s.r['security'].update(apply_acknowledgement=True)))
reject('ackType',lambda s:s.r['security'].update(lvm_wipe_acknowledgement='true'))
reject('ssh',lambda s:s.t['operations'].append('update-sshconfig'))
reject('sudo',lambda s:s.r['connection'].update(privilege_mode='sudo'))
reject('unknownOp',lambda s:s.t['operations'].append('bad'))
reject('duplicateTarget',lambda s:s.r['targets'].append(s.t))
reject('vipTarget',lambda s:s.r['targets'].append(dict(target_ip=s.g['keepalived']['vip'],hostname=dict(mode='manual',value='other'),operations=['install-redis'])))
reject('badVIP',lambda s:s.g['keepalived'].update(vip='999.0.2.1'))
reject('badVRID',lambda s:s.g['keepalived'].update(vrid=300))
reject('badHA',lambda s:s.g['members'].update(backup=s.t['target_ip']))
reject('badRole',lambda s:s.t['topology'].update(ha_role='backup'))
reject('badPath',lambda s:s.g['synchronization'].update(paths=['/']))
reject('badMonitoring',lambda s:s.t['profiles'].update(monitoring='missing'))
reject('manualSelection',lambda s:s.r.update(selected_operations=['install-redis']))
reject('credentialInProfile',lambda s:s.r['profiles']['monitoring'][0].update(password='dummy'))
for op in 'ntp-update patch-management-agent splunk-universal-forwarder tenable-agent kasper-agent new-cluster add-node add_to_argocd add_cluster_apps add_to_rancher'.split():
    reject(op,lambda s,k=op:s.t['operations'].append(k))
if __name__=='__main__':unittest.main()
