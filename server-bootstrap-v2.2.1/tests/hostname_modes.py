"""Non-destructive request validation and hostname resolution regression."""
from pathlib import Path
import copy, json, runpy, unittest, yaml
from jinja2 import Environment, StrictUndefined
ROOT=Path(__file__).resolve().parents[1]
build=runpy.run_path(str(ROOT/'plugins/filter/request_v2.py'))['build']
def load(path): return yaml.safe_load((ROOT/path).read_text())
class HostnameModes(unittest.TestCase):
    def setUp(self):
        self.r=load('awx-storage-plan.yml')['request_v2']
        self.r['targets']=self.r['targets'][:1]
        self.r['storage_plans']=self.r['storage_plans'][:1]
        self.t=self.r['targets'][0]
    def case(self,mode,ops,value=None,valid=True):
        self.t['hostname']={'mode':mode}
        if value is not None:self.t['hostname']['value']=value
        self.t['operations']=['lvm']+ops
        m=build(self.r)
        self.assertEqual(m['valid'],valid,m)
        if valid:
            self.assertEqual(m['rows'][0]['hostname_mode'],mode)
            self.assertEqual(set(m['rows'][0]['ops']),set(self.t['operations']))
        return m
    def test_existing_lvm(self):self.case('existing',[])
    def test_existing_gen_rejected(self):self.case('existing',['generate-hostname'],valid=False)
    def test_existing_set_rejected(self):self.case('existing',['set-hostname'],valid=False)
    def test_existing_value_rejected(self):self.case('existing',[],'docker',False)
    def test_generated_without_operation_rejected(self):self.case('generated',[],valid=False)
    def test_generated_with_operation(self):
        self.t['server_description']='A server'
        self.case('generated',['generate-hostname'])
        self.case('generated',['generate-hostname','set-hostname'])
    def test_legacy_manual(self):
        self.case('manual',[],'docker')
        self.case('manual',['set-hostname'],'docker')
    def test_manual_missing_rejected(self):self.case('manual',['set-hostname'],valid=False)
    def test_live_plan_no_hostname_credentials_required(self):
        self.r['request']['preflight']='live'
        m=self.case('existing',[])
        self.assertTrue(m['live'])
    def test_discovered_monitoring_name(self):
        env=Environment(undefined=StrictUndefined)
        plan=load('playbooks/plan.yml')
        self.assertTrue(any(x.get('name')=='Preview Zabbix assignments after target fact discovery' for x in plan[2]['tasks']))
        p=load('playbooks/monitoring-preview.yml')[0]['ansible.builtin.uri']['body']['params']['filter']['host'][0]
        a=load('playbooks/apply.yml')[1]['vars']['user_defined_hostname']
        for mode,manual,control,expected in [('existing','',{},'actual-host'),('manual','custom',{},'custom'),('generated','',{'generate-hostname':{'hostname':'new-host'}},'new-host')]:
            row={'hostname_mode':mode,'hostname':manual,'alias':'srvb_test'}
            facts={'hostname':'actual-host'}
            if mode!='generated':
                self.assertEqual(env.from_string(p).render(item=row,hostvars={'srvb_test':{'ansible_facts':facts}}),expected)
            self.assertEqual(env.from_string(a).render(row=row,ansible_facts=facts,control_results=control),expected)
    def test_existing_monitoring_only(self):
        self.t['hostname']={'mode':'existing'}
        self.t['operations']=['zabbix-config-base']
        self.r['storage_plans']=[]
        self.r['storage_profiles']=[]
        m=build(self.r)
        self.assertTrue(m['valid'],m)
        self.assertTrue(m['rows'][0]['needs_target'])
        self.assertEqual(m['rows'][0]['ops'],['zabbix-config-base'])
if __name__=='__main__':unittest.main(verbosity=2)
