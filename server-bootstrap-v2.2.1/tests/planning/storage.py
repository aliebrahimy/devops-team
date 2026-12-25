"""Deterministic tests of the exact module planner. No external devices."""
import copy,sys,unittest,random,json,subprocess,tempfile,shutil
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'library'))
import bootstrap_storage as b
M=b.M
G=M*1024
def lv(n='data',size='1G',fs='xfs'):
    return dict(lv_name=n,size=size,filesystem=fs,mount_point='/'+n)
def group(n='vg',pv='/dev/sdb',l=None):
    return dict(vg_name=n,physical_volumes=[pv],logical_volumes=[l or lv()])
def disk(name):
    return dict(type='disk',id=name,ro=False,mounted=False,children=False,owner='',pv=False,sigs=[],bytes=4*G+16*M)
def mp():
    return dict(conflict=False,mounted=False,persisted=False)
def fresh(gs):
    s=dict(devices={},vgs={},lvs={},mounts={})
    for g in gs:
        for path in g['physical_volumes']:s['devices'][path]=disk(path)
        for l in g['logical_volumes']:s['mounts'][l['mount_point']]=mp()
    return s
def apply(gs,s):
    # Independent state machine for the four standard module types.
    history=[]
    for phase in ('vg','lv','filesystem','mount'):
        for a in b.plan(gs,s,history):
            if a['kind']!=phase:continue
            if phase=='vg':
                v=s['vgs'].setdefault(a['vg'],dict(pe=b.PE,free=0))
                for path in a['pvs']:
                    d=s['devices'][path]
                    if not d['owner']:
                        v['free']+=(d['bytes']-(0 if d['pv'] else 16*M))//v['pe']
                        d.update(pv=True,owner=a['vg'],sigs=['LVM2_member'])
            if phase=='lv':
                k=a['vg']+'/'+a['lv']
                v=s['vgs'][a['vg']]
                l=s['lvs'].setdefault(k,dict(linear=True,fs='',bytes=0))
                size=b.size_bytes(a['size'])
                assert size>l['bytes']
                v['free']-=(size-l['bytes'])//v['pe']
                assert v['free']>=0
                l['bytes']=size
                if a['action']=='create':history.append(k)
            if phase=='filesystem':
                k=a['dev'][5:]
                assert k in history and not s['lvs'][k]['fs']
                s['lvs'][k]['fs']=a['fs']
            if phase=='mount':
                s['mounts'][a['path']].update(mounted=True,persisted=True)
    return b.plan(gs,s)
class Storage(unittest.TestCase):
    def setUp(self):
        self.g=[group()]
        self.s=fresh(self.g)
        self.d=self.s['devices']['/dev/sdb']
        self.l=self.g[0]['logical_volumes'][0]
    def rejects(self,regex='.'):
        with self.assertRaisesRegex(ValueError,regex):b.plan(self.g,self.s)
    def create(self):
        self.assertEqual(apply(self.g,self.s),[])
    def test_multi(self):
        self.g[0]['physical_volumes'].append('/dev/sdc')
        self.g[0]['logical_volumes'].append(lv('logs','100%FREE','ext4'))
        self.g.append(group('backup','/dev/sdd',lv('backup','2G')))
        self.s=fresh(self.g)
        self.create()
        self.assertEqual(self.s['lvs']['vg/logs']['bytes'],7*G)
    def test_second_vg_stops_first(self):
        self.g.append(group('bad','/dev/sdc',lv('backup','10G')))
        self.s=fresh(self.g)
        before=copy.deepcopy(self.s)
        self.rejects('Insufficient')
        self.assertEqual(self.s,before)
    def test_alias(self):
        self.g[0]['physical_volumes'].append('/dev/disk/by-id/alias')
        self.s['devices']['/dev/disk/by-id/alias']=copy.deepcopy(self.d)
        self.rejects('aliases')
    def test_stale(self):
        first=b.inspect(self.g,self.s)
        self.d['id']='changed'
        with self.assertRaisesRegex(ValueError,'drift'):b.inspect(self.g,self.s,first['fingerprint'])
    def test_existing_unlisted_pv(self):
        self.create()
        self.s['devices']['/dev/sdc']=disk('new')
        self.g[0]['physical_volumes']=['/dev/sdc']
        self.assertEqual(b.plan(self.g,self.s)[0]['action'],'extend')
        self.create()
        self.assertEqual(self.d['owner'],'vg')
    def test_free_extend(self):
        self.create()
        self.l['size']='100%FREE'
        self.assertFalse(b.plan(self.g,self.s))
        self.l['allow_extend']=True
        self.create()
        self.assertEqual(self.s['lvs']['vg/data']['bytes'],4*G)
    def test_explicit_extend(self):
        self.create()
        self.l.update(allow_extend=True,size='2GiB')
        self.assertEqual(b.plan(self.g,self.s)[0]['size'],'2097152K')
        self.create()
    def test_nonstandard_extent(self):
        self.create()
        self.s['vgs']['vg']['pe']=8*M
        self.l['size']='1021M'
        self.assertFalse(b.plan(self.g,self.s))
    def test_empty_pv(self):
        self.d.update(pv=True,sigs=['LVM2_member'])
        self.rejects('Orphan PV')
    def test_mount_only(self):
        self.create()
        for f in ('persisted','mounted'):
            self.s['mounts']['/data'][f]=False
            self.assertEqual([x['kind'] for x in b.plan(self.g,self.s)],['mount'])
            self.create()
    def test_partition(self):
        self.d['type']='part'
        self.create()
    def test_random_sizes(self):
        rng=random.Random(187)
        for _ in range(250):
            a,c=rng.randint(300,4096),rng.randint(300,4096)
            gs=[group(l=lv(size=str(a)+'M'))]
            gs[0]['logical_volumes'].append(lv('backup',str(c)+'M','ext4'))
            s=fresh(gs)
            if (a+3)//4+(c+3)//4<=1024:self.assertEqual(apply(gs,s),[])
            else:
                with self.assertRaisesRegex(ValueError,'Insufficient'):b.plan(gs,s)
    def test_real_signatures(self):
        if not shutil.which('mkswap'):self.skipTest('No mkswap')
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'fixture'
            with open(path,'wb') as f:f.truncate(20*M)
            path.chmod(0o600)
            def types():
                return [x['type'] for x in json.loads(subprocess.check_output(['wipefs','-n','-J','--output','TYPE',path]))['signatures']]
            self.assertEqual(types(),[])
            subprocess.run(['mkswap',path],check=True,capture_output=True)
            self.assertIn('swap',types())
            self.d['sigs']=types()
            self.rejects('signature')
            self.assertEqual(subprocess.check_output(['blkid','-p','-s','TYPE','-o','value',path],text=True).strip(),'swap')
def case(name,fn,existing=False):
    def test(self):
        if existing:self.create()
        fn(self)
        self.rejects()
    setattr(Storage,'test_'+name,test)
for key,val in dict(ro=True,children=True,mounted=True,owner='other',type='loop',bytes=M,pv=True).items():
    case(key,lambda x,k=key,v=val:x.d.update({k:v}))
for sig in ('ext4','xfs','dos','gpt','crypto_LUKS','linux_raid_member','LVM2_member','swap','unknown'):
    case('signature_'+sig,lambda x,s=sig:x.d.update(sigs=[s]))
for n,v in enumerate(['0G','-3G','+10G','11%FREE','90%VG','10','1.5G','10MB','5G','']):
    case('invalid_size_'+str(n),lambda x,val=v:x.l.update(size=val))
for n,v in enumerate(['/','/../home','/etc','/dev/test','/var/../opt','/sys','/proc','relative','/app/']):
    case('bad_mount_'+str(n),lambda x,val=v:x.l.update(mount_point=val))
for k,change in dict(shrink={'size':'500M','allow_extend':True},denied={'size':'2G'},too_large={'size':'6G','allow_extend':True},fs={'filesystem':'ext4'}).items():
    case(k,lambda x,v=change:x.l.update(v),True)
case('existing_blank',lambda x:x.s['lvs']['vg/data'].update(fs=''),True)
case('nonlinear',lambda x:x.s['lvs']['vg/data'].update(linear=False),True)
case('xfs_offline',lambda x:(x.s['mounts']['/data'].update(mounted=False),x.l.update(size='2G',allow_extend=True)),True)
case('occupied',lambda x:x.s['mounts']['/data'].update(conflict=True))
case('mount_mismatch',lambda x:x.s['mounts']['/data'].update(conflict=True),True)
case('missing_pv',lambda x:x.g[0].update(physical_volumes=[]))
case('duplicate_pv',lambda x:x.g[0]['physical_volumes'].append('/dev/sdb'))
case('duplicate_vg',lambda x:x.g.append(copy.deepcopy(x.g[0])))
case('duplicate_lv',lambda x:x.g[0]['logical_volumes'].append(lv()))
case('free_not_last',lambda x:(x.l.update(size='100%FREE'),x.g[0]['logical_volumes'].append(lv('b'))))
case('nested_mount',lambda x:x.g[0]['logical_volumes'].append(lv('data/x')))
case('reserved_lv',lambda x:x.l.update(lv_name='snapshot'))
case('duplicate_mount',lambda x:x.g[0]['logical_volumes'].append(dict(lv('b'),mount_point='/data')))
case('unknown_fs',lambda x:x.l.update(filesystem='other'))
case('bad_pv_path',lambda x:x.g[0].update(physical_volumes=['/dev/../etc']))
if __name__=='__main__':unittest.main()
