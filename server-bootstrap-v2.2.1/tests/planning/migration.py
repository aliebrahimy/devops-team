"""Non-destructive planner + actual filesystem transaction test with simulated mounts/rsync."""
import copy, os, sys, json, stat, tempfile, shutil, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'library'))
import bootstrap_storage as b
from storage import lv, group, fresh, G, M
class Planner(unittest.TestCase):
    def setUp(self):
        self.l=lv('data','2G','ext4');self.l['existing_data_policy']='migrate'
        self.g=[group(l=self.l)];self.s=fresh(self.g)
        self.s['mounts']['/data']['migration']={'bytes':32*M,'inodes':12,'tree':'mock-tree'}
    def test_opt_in_plans_copy(self):
        self.assertEqual([x['kind'] for x in b.plan(self.g,self.s)],['vg','lv','filesystem','migration'])
    def test_default_refusal(self):
        self.l.pop('existing_data_policy')
        with self.assertRaisesRegex(ValueError,'Non-empty'):b.plan(self.g,self.s)
    def test_insufficient_capacity(self):
        self.s['mounts']['/data']['migration']['bytes']=2*G
        with self.assertRaisesRegex(ValueError,'capacity'):b.plan(self.g,self.s)
    def test_existing_lv_refused(self):
        self.s['lvs']['vg/data']=dict(bytes=2*G,fs='ext4',linear=True)
        with self.assertRaisesRegex(ValueError,'Existing LV'):b.plan(self.g,self.s)
    def test_conflict_refused(self):
        self.s['mounts']['/data']['conflict']=True
        with self.assertRaisesRegex(ValueError,'conflicts'):b.plan(self.g,self.s)
    def test_fstab_refused(self):
        self.s['mounts']['/data']['persisted']=True
        with self.assertRaisesRegex(ValueError,'fstab'):b.plan(self.g,self.s)
    def test_policy_invalid(self):
        self.l['existing_data_policy']='overwrite'
        with self.assertRaisesRegex(ValueError,'policy'):b.plan(self.g,self.s)
    def test_backup_overlap(self):
        self.g.append(group('vg2','/dev/sdc',lv('data.bootstrap-backup','2G','ext4')))
        with self.assertRaisesRegex(ValueError,'backup overlaps'):b.validate(self.g)
    def test_no_migration_after_mount(self):
        self.s['mounts']['/data'].pop('migration')
        self.s['mounts']['/data'].update(mounted=True,persisted=True)
        self.s['devices']['/dev/sdb'].update(pv=True,owner='vg',sigs=['LVM2_member'])
        self.s['vgs']['vg']=dict(pe=b.PE,free=512)
        self.s['lvs']['vg/data']=dict(bytes=2*G,fs='ext4',linear=True)
        self.assertEqual(b.plan(self.g,self.s),[])
class Transaction(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.p=Path(self.temp.name);self.source=self.p/'docker';self.source.mkdir()
        (self.source/'file').write_bytes(b'actual content\0\x01')
        (self.source/'.hidden').write_text('hidden')
        os.link(self.source/'file',self.source/'hardlink')
        self.fstab=self.p/'fstab';self.fstab.write_text('# original\n')
        self.backup=self.p/'backup';self.stage=self.p/'stage'/'tmp';self.journal=self.p/'state'/'journal.json'
        self.backing=self.p/'backing';self.backing.mkdir()
        self.mounted={};self.fail_at=None;self.calls=[];self.dev='/dev/vg/data'
        self.info=b.tree_info(str(self.source))[0];self.a=dict(kind='migration',dev=self.dev,path=str(self.source),fs='ext4',source=self.info,lv_uuid='lv-id')
        # use real source tree, real file renames, real journal and fstab bytes; fake only kernel mounts, rsync and process visibility.
        real_stat=os.stat
        def stat_dev(p,*a,**kw):
            return SimpleNamespace(st_rdev=os.makedev(253,5)) if p==self.dev else real_stat(p,*a,**kw)
        def secure(p):Path(p).mkdir(exist_ok=True,parents=True)
        for name,val in [
            ('migration_paths',lambda p:(str(self.backup),str(self.stage),str(self.journal))),
            ('secure_dir',secure),('mount_records',lambda *a:[('253:5','/',p) for p in self.mounted]),
            ('check_quiescent',lambda *a:None),('migration_source',lambda p:b.tree_info(p)[0]),
            ('snapshot',lambda *a:{}),('plan',lambda *a:[self.a])]:
            q=patch.object(b,name,val);q.start();self.addCleanup(q.stop)
        q=patch('os.stat',stat_dev);q.start();self.addCleanup(q.stop)
    def run_cmd(self,args):
        self.calls.append(args)
        cmd=args[0]
        if cmd=='blkid':return '1234-abcd\n'
        if cmd=='sync':return ''
        if cmd=='mount':
            p=Path(args[-1])
            if p==self.source and self.fail_at=='final_mount':raise ValueError('injected final mount failure')
            for x in self.backing.iterdir():os.rename(x,p/x.name)
            self.mounted[str(p)]=True
            return ''
        if cmd=='umount':
            p=Path(args[-1])
            for x in p.iterdir():os.rename(x,self.backing/x.name)
            del self.mounted[str(p)]
            return ''
        if cmd=='rsync':
            src=Path(args[-2]);dst=Path(args[-1])
            if '--dry-run' in args:
                if self.fail_at=='verify':return '>f.. different\n'
                return '' if {x.name:x.read_bytes() for x in src.iterdir()}=={x.name:x.read_bytes() for x in dst.iterdir()} else 'diff'
            if self.fail_at=='copy':raise ValueError('injected copy failure')
            # simulate rsync preserving hardlinks; actual file operations.
            seen={}
            for x in src.iterdir():
                ino=x.stat().st_ino
                if ino in seen:os.link(seen[ino],dst/x.name)
                else:shutil.copy2(x,dst/x.name);seen[ino]=dst/x.name
            return ''
        raise AssertionError(args)
    def invoke(self):return b.migrate(self.a,[],['vg/data'],self.run_cmd,str(self.fstab))
    def assert_original(self):
        self.assertEqual((self.source/'file').read_bytes(),b'actual content\0\x01')
        self.assertEqual((self.source/'.hidden').read_text(),'hidden')
        self.assertEqual((self.source/'file').stat().st_ino,(self.source/'hardlink').stat().st_ino)
    def test_success(self):
        m=self.invoke();self.assertEqual(m['status'],'MIGRATED')
        self.assertTrue(self.backup.is_dir());self.assert_original()
        self.assertTrue((self.backup/'file').exists())
        self.assertIn('UUID=1234-abcd',self.fstab.read_text())
        self.assertEqual(json.loads(self.journal.read_text())['stage'],'committed')
        self.assertNotIn(str(self.stage),self.mounted)
        self.assertEqual(len([c for c in self.calls if c[0]=='rsync' and '--dry-run' in c]),2)
    def test_copy_failure(self):
        self.fail_at='copy'
        with self.assertRaisesRegex(ValueError,'source retained/restored'):self.invoke()
        self.assert_original();self.assertEqual(self.fstab.read_text(),'# original\n')
        self.assertEqual(json.loads(self.journal.read_text())['stage'],'rolled_back')
    def test_verify_failure(self):
        self.fail_at='verify'
        with self.assertRaisesRegex(ValueError,'verification differs'):self.invoke()
        self.assert_original();self.assertFalse(self.backup.exists())
    def test_cutover_failure(self):
        self.fail_at='final_mount'
        with self.assertRaisesRegex(ValueError,'source retained/restored'):self.invoke()
        self.assert_original();self.assertFalse(self.backup.exists());self.assertEqual(self.fstab.read_text(),'# original\n')
    def test_fstab_failure_restores_source(self):
        original=b.atomic_bytes
        calls=[]
        def atomic(path,data,template=None):
            if path==str(self.fstab) and b'UUID=' in data and not calls:
                calls.append(path);raise OSError('injected fstab write failure')
            return original(path,data,template)
        with patch.object(b,'atomic_bytes',atomic):
            with self.assertRaisesRegex(ValueError,'source retained/restored'):self.invoke()
        self.assert_original();self.assertFalse(self.backup.exists());self.assertEqual(self.fstab.read_text(),'# original\n')
    def test_existing_lv_not_allowed(self):
        with self.assertRaisesRegex(ValueError,'newly created'):b.migrate(self.a,[],[],self.run_cmd,str(self.fstab))
        self.assert_original()
class ActualTree(unittest.TestCase):
    def test_external_hardlink_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'data';p.mkdir();(p/'x').write_text('x');os.link(p/'x',Path(d)/'outside')
            with self.assertRaisesRegex(ValueError,'Hardlink outside'):b.tree_info(str(p))
    def test_open_file_detected_in_real_proc(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'data';p.mkdir();(p/'x').write_text('x')
            _,inodes=b.tree_info(str(p));listdir=os.listdir
            with open(p/'x') as fh, patch('os.listdir',side_effect=lambda x:[str(os.getpid())] if x=='/proc' else listdir(x)):
                with self.assertRaisesRegex(ValueError,'PID .* uses'):b.check_quiescent(str(p),inodes)
    def test_inodes_and_content_size(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);(p/'x').write_bytes(b'x'*8192);os.link(p/'x',p/'y')
            info,_=b.tree_info(d)
            self.assertEqual(info['inodes'],2);self.assertEqual(info['bytes'],4096+8192)
            (p/'x').write_bytes(b'changed')
            self.assertNotEqual(b.tree_info(d)[0]['tree'],info['tree'])
if __name__=='__main__':unittest.main(verbosity=2)
