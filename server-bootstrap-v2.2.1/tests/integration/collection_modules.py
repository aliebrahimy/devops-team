"""Call actual collection module entrypoints with a simulated Linux command layer."""
from ansible.module_utils import basic
from ansible_collections.community.general.plugins.modules import lvg,lvol,filesystem
from contextlib import redirect_stdout
from unittest.mock import patch
import io,json,os,tempfile
def invoke(module,params,responses):
    calls=[]
    def command(self,args,**kw):
        calls.append(args)
        result=responses[args[0]]
        return result if isinstance(result,tuple) else (0,result,'')
    out=io.StringIO()
    args=json.dumps({'ANSIBLE_MODULE_ARGS':params}).encode()
    with patch.object(basic,'_ANSIBLE_ARGS',args),patch.object(basic.AnsibleModule,'get_bin_path',lambda self,k,*a,**kw:k),patch.object(basic.AnsibleModule,'run_command',command),redirect_stdout(out):
        try:module.main()
        except SystemExit as exc:assert exc.code==0,(out.getvalue(),calls)
    return json.loads(out.getvalue()),calls
with tempfile.NamedTemporaryFile() as disk:
    opts=dict(vg='data',pvs=[disk.name],remove_extra_pvs=False,force=False,pvresize=False,state='present')
    r,c=invoke(lvg,opts,dict(vgs='data;1;0',pvs='/dev/old;data',pvcreate='',vgextend=''))
    assert r['changed'] and any(x[0]=='vgextend' for x in c)
    assert not any(x[0]=='vgreduce' for x in c)
    r,c=invoke(lvg,opts,dict(vgs='data;2;0',pvs='/dev/old;data\n'+disk.name+';data'))
    assert not r['changed']
    r,c=invoke(lvg,opts,dict(vgs='',pvs='',pvcreate='',vgcreate=''))
    assert r['changed'] and any(x[0]=='vgcreate' for x in c)
    print('PASS: lvg new, additive extend, repeat')
    for size,action in [(0,'lvcreate'),(1048576,'lvextend'),(2097152,None),(3145728,None)]:
        args=dict(vg='data',lv='logs',size='2097152K',shrink=False,force=False,resizefs=bool(size))
        r,c=invoke(lvol,args,dict(lvm='LVM version: 2.03.16 (2022-05-01)',vgs='data;4194304;3145728;4096',lvs='logs;%s;-wi-ao----'%size if size else '',lvcreate='',lvextend='',lvchange=''))
        assert r['changed']==bool(action),(r,c)
        if action:assert any(x[0]==action for x in c),c
        assert not any(x[0]=='lvreduce' for x in c)
    print('PASS: lvol create, grow, same, shrink disabled')
    for fs in ['ext4','xfs']:
        for existing in [False,True]:
            r,c=invoke(filesystem,dict(dev=disk.name,fstype=fs,force=False,state='present'),
                {'blkid':fs if existing else (2,'',''),'mkfs.'+fs:'','mke2fs':''})
            assert r['changed']!=existing,(r,c)
    print('PASS: filesystem ext4/xfs creation and repeat')
from ansible_collections.ansible.posix.plugins.modules import mount
with tempfile.TemporaryDirectory() as d:
    table=os.path.join(d,'fstab')
    path=os.path.join(d,'volume')
    open(table,'w').close()
    args=dict(src='/dev/data/logs',path=path,fstype='ext4',state='mounted',fstab=table)
    r,c=invoke(mount,args,dict(mount=''))
    assert r['changed'] and '/dev/data/logs' in open(table).read()
    with patch.object(mount,'ismount',return_value=True):
        r,c=invoke(mount,args,dict(mount=''))
        assert not r['changed']
    print('PASS: mount temporary fstab, repeat with simulated mounted state')
