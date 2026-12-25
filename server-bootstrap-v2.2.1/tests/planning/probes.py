"""Feed realistic LVM/util-linux JSON into the real parser, independent from planner fixtures."""
import sys,unittest,json,io,stat
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'library'))
import bootstrap_storage as b
class Probe(unittest.TestCase):
    def setUp(self):
        self.g=[dict(vg_name='data',physical_volumes=['/dev/sdb'],logical_volumes=[dict(lv_name='logs',mount_point='/logs',size='1G',filesystem='ext4')])]
        self.fstab='UUID=1234 /logs ext4 defaults 0 2\n'
        self.mount='/dev/data/logs /logs ext4\n'
        self.pv=dict(pv_name='/dev/sdb',vg_name='data',pv_size='4294967296',pv_uuid='test')
        self.vg=dict(vg_name='data',vg_extent_size='4194304',vg_free_count='768',vg_attr='wz--n-',vg_uuid='vg')
        self.lv=dict(vg_name='data',lv_name='logs',lv_size='1073741824',lv_attr='-wi-ao----',lv_uuid='lv',segtype='linear')
        self.device={'type':'disk','size':4294967296,'ro':False,'mountpoint':None,'maj:min':'8:16','children':[dict(type='lvm')]}
        self.sigs=['ext4']
    def run_probe(self,args):
        cmd=args[0]
        if cmd in ('pvs','vgs','lvs'):
            return json.dumps(dict(report=[{cmd[:2]:[getattr(self,cmd[:2])]}]))
        if cmd=='findmnt':return self.mount
        if cmd=='lsblk':return json.dumps(dict(blockdevices=[self.device]))
        if cmd=='wipefs':
            self.assertIn('--output',args)
            return json.dumps(dict(signatures=[dict(type=t) for t in (['LVM2_member'] if args[-1]=='/dev/sdb' else self.sigs)]))
        if cmd=='blkid':return 'TYPE=ext4\nUUID=1234\n'
        raise AssertionError(cmd)
    def inspect(self):
        with patch('builtins.open',return_value=io.StringIO(self.fstab)),patch('os.path.realpath',side_effect=lambda x:x),patch('os.stat',return_value=SimpleNamespace(st_mode=stat.S_IFBLK)),patch('os.path.lexists',return_value=False):
            return b.plan(self.g,b.snapshot(self.g,self.run_probe))
    def test_converged(self):self.assertEqual(self.inspect(),[])
    def test_unpersisted(self):
        self.fstab=''
        self.assertEqual(self.inspect()[0]['kind'],'mount')
    def test_existing_fstab(self):
        self.mount=''
        self.lv['lv_attr']='-wi-a-----'
        self.assertTrue(self.inspect()[0]['persisted'])
    def test_diagnostic_nested_overlay(self):
        self.mount='/dev/data/logs /logs ext4\noverlay /logs/overlay2/id/merged overlay\n'
        with self.assertRaisesRegex(ValueError,'active mount: nested mount /logs/overlay2/id/merged'):
            self.inspect()
    def test_diagnostic_fstab_other_source(self):
        self.fstab='UUID=previous /logs ext4 defaults 0 2\n'
        with self.assertRaisesRegex(ValueError,'fstab: UUID=previous -> /logs .*different source'):
            self.inspect()
    def test_diagnostic_lv_elsewhere(self):
        self.mount='/dev/data/logs /other ext4\n'
        with self.assertRaisesRegex(ValueError,'active mount: /dev/data/logs -> /other .*assigned elsewhere'):
            self.inspect()
    def test_diagnostic_open_unmounted_lv(self):
        self.mount=''
        with self.assertRaisesRegex(ValueError,'LV /dev/data/logs is open but has no matching mount'):
            self.inspect()
def negative(name,fn):
    def test(self):
        fn(self)
        with self.assertRaises(ValueError):self.inspect()
    setattr(Probe,'test_'+name,test)
negative('wrong_target',lambda t:setattr(t,'mount','/dev/data/logs /elsewhere ext4'))
negative('other_device',lambda t:setattr(t,'mount','/dev/other /logs ext4'))
negative('fstab_conflict',lambda t:setattr(t,'fstab','UUID=someone /logs ext4 defaults 0 2'))
negative('fstab_duplicate',lambda t:setattr(t,'fstab',2*t.fstab))
negative('nested',lambda t:setattr(t,'mount',t.mount+'/dev/other /logs/archive ext4'))
negative('partitioned',lambda t:t.device['children'].append(dict(type='part')))
negative('multiplesigs',lambda t:t.sigs.append('xfs'))
negative('partialvg',lambda t:t.vg.update(vg_attr='wz-pn-'))
negative('inactive',lambda t:t.lv.update(lv_attr='-wi-------'))
negative('thin',lambda t:t.lv.update(segtype='thin'))
negative('unformatted',lambda t:t.sigs.clear())
negative('other_vg',lambda t:t.pv.update(vg_name='foreign'))
if __name__=='__main__':unittest.main()
