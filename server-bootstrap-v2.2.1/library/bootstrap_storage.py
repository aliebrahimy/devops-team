#!/usr/bin/python
"""Read-only inventory and additive LVM reconciliation. No shell, removal or force flags."""
import json
import os
import re
import shutil
import stat
import hashlib
from decimal import Decimal

M = 1024**2
PE = 4*M

def require(test, message):
    if not test:
        raise ValueError(message)

def size_bytes(value):
    m = re.fullmatch(r'([1-9][0-9]{0,14})([KMGTPE])(?:i?B)?', value, re.I)
    require(m, 'Invalid absolute size (use e.g. 200G)')
    return int(m[1]) * 1024**(' KMGTPE'.index(m[2].upper()))

def ceil(n,unit):
    return (n+unit-1)//unit

def validate(groups):
    vgs, devices, mounts = set(), set(), set()
    require(groups,'Empty VG list')
    for g in groups:
        vg = g['vg_name']
        require(vg not in vgs and g.get('physical_volumes') and g.get('logical_volumes'), 'Duplicate VG or missing PV/LV')
        vgs.add(vg)
        require(re.fullmatch('[a-zA-Z0-9_][a-zA-Z0-9_.+-]{0,126}',vg),'Invalid VG name')
        for path in g['physical_volumes']:
            require(re.fullmatch('/dev/(?:[A-Za-z0-9_+.-]+/)*[A-Za-z0-9_+.-]+',path) and
                    os.path.normpath(path)==path and path not in devices,'Invalid or repeated PV')
            devices.add(path)
        names=set()
        for i,l in enumerate(g['logical_volumes']):
            name=l['lv_name']
            require(re.fullmatch('[a-zA-Z0-9_][a-zA-Z0-9_.+-]{0,126}',name) and name not in names and
                    not re.search(r'^(snapshot|pvmove)|_(?:tdata|tmeta|pmspare|rimage|rmeta|mimage|mlog|vorigin|cdata|cmeta|corig|wcorig)',name)
                    and len((vg+'-'+name).replace('-','--'))<=127,'Invalid or duplicate LV name')
            names.add(name)
            mount=l['mount_point']
            require(re.fullmatch('/[a-zA-Z0-9_+.-]+(?:/[a-zA-Z0-9_+.-]+)*',mount) and
                    os.path.normpath(mount)==mount and mount.split('/')[1] not in ('dev','proc','sys','run','etc','boot','bin','sbin','usr','lib','lib64') and
                    not any((mount+'/').startswith(m+'/') or (m+'/').startswith(mount+'/') for m in mounts),
                    'Unsafe, nested or duplicate mount')
            mounts.add(mount)
            require(l['filesystem'] in ('xfs','ext4') and type(l.get('allow_extend',False)) is bool,'Invalid filesystem or allow_extend')
            if l['size']=='100%FREE':
                require(i==len(g['logical_volumes'])-1,'100%FREE must occur once and last')
            else:
                size_bytes(l['size'])

def plan(groups, state, created=()):
    validate(groups)
    actions=[]
    seen=set()
    for g in groups:
        vg=g['vg_name']
        current=state['vgs'].get(vg)
        pe=current['pe'] if current else PE
        free=current['free'] if current else 0
        new=[]
        require(pe>0 and free>=0,'Invalid VG metadata')
        for path in g['physical_volumes']:
            d=state['devices'][path]
            require(d['id'] not in seen,'PV aliases reference same device')
            seen.add(d['id'])
            require(d['type'] in ('disk','part','mpath') and not d['ro'] and not d['mounted'] and not d['children'],path+' is not an eligible device')
            require(d['owner'] in ('',vg),path+' belongs to another VG')
            require(not d['owner'] or current, 'Inconsistent VG inventory')
            if d['pv']:
                require(d['owner'], 'Orphan PV requires manual review: '+path)
                require(set(d['sigs'])=={'LVM2_member'},'PV signature mismatch on '+path)
            else:
                require(not d['sigs'] and not d['owner'], 'Unexpected signature on '+path)
            if not d['owner']:
                # Reserve 16 MiB per blank device for alignment and LVM metadata.
                alloc=(d['bytes']-16*M)//pe
                require(alloc>0,'PV too small: '+path)
                free+=alloc
                new.append(path)

        if new:
            actions.append(dict(kind='vg',action='extend' if current else 'create',vg=vg,pvs=g['physical_volumes']))
        for l in g['logical_volumes']:
            key=vg+'/'+l['lv_name']
            lv=state['lvs'].get(key)
            fs=l['filesystem']
            mount=l['mount_point']
            mp=state['mounts'][mount]
            require(not mp['conflict'], 'Mount or fstab conflicts with '+mount)
            now=lv['bytes']//pe if lv else 0
            auto=l['size']=='100%FREE'
            grow=l.get('allow_extend',False)
            desired=now+(free if not lv or grow else 0) if auto else ceil(size_bytes(l['size']),pe)
            need=desired-now
            require(need>=0, 'Shrink refused: '+key)
            require(need<=free, 'Insufficient free extents: '+key)
            require(desired>0, 'No free space for '+key)
            if lv:
                require(lv['linear'] and lv['bytes']%pe==0 and now>0,'Unsupported or inactive LV: '+key)
                require(lv['fs']==fs or (key in created and not lv['fs']), 'Existing LV filesystem mismatch or unknown: '+key)
                if need:
                    require(grow,'Growth requires allow_extend: '+key)
                    require(mp['mounted'] or fs=='ext4','XFS growth requires mounted LV: '+key)
                    actions.append(dict(kind='lv',action='extend',vg=vg,lv=l['lv_name'],size=str(desired*pe//1024)+'K',before=now*pe))
            else:
                require(not mp['mounted'] and not mp['persisted'],'Mount exists without LV')
                actions.append(dict(kind='lv',action='create',vg=vg,lv=l['lv_name'],size=str(desired*pe//1024)+'K',before=0))
            if not lv or not lv['fs']:
                require(desired*pe >= (300*M if fs=='xfs' else 16*M),'Volume below filesystem minimum: '+key)
                actions.append(dict(kind='filesystem',dev='/dev/'+key,fs=fs))
            if not mp['mounted'] or not mp['persisted']:
                actions.append(dict(kind='mount',dev='/dev/'+key,path=mount,fs=fs,persisted=mp['persisted'],mounted=mp['mounted']))
            free-=need
    return actions

def number(x):
    return int(Decimal(str(x).strip()))

def snapshot(groups,run):
    validate(groups)
    def table(tool,key,fields):
        rows=json.loads(run([tool,'--reportformat','json','--units','b','--nosuffix','-o',fields]))['report'][0][key]
        return [{k:str(v).strip() for k,v in row.items()} for row in rows]
    pvs=table('pvs','pv','pv_name,vg_name,pv_size,pv_uuid')
    vgs=table('vgs','vg','vg_name,vg_extent_size,vg_free_count,vg_attr,vg_uuid')
    lvs=table('lvs','lv','vg_name,lv_name,lv_size,lv_attr,lv_uuid,segtype')
    s=dict(devices={},vgs={},lvs={},mounts={})
    real=os.path.realpath
    def signatures(path):
        data=json.loads(run(['wipefs','-n','-J','--output','TYPE',path]))
        return sorted(x['type'] for x in data['signatures'])
    def same(src,dev):
        return os.path.isabs(src) and real(src)==real(dev)
    mounts=[x.split()[:3] for x in run(['findmnt','-rn','-o','SOURCE,TARGET,FSTYPE']).splitlines() if x.strip()]
    with open('/etc/fstab') as f:
        fstab=[x.split()[:3] for x in f if x.strip() and not x.lstrip().startswith('#')]
    for g in groups:
        vg=g['vg_name']
        match=[v for v in vgs if v['vg_name']==vg]
        require(len(match)<=1,'Ambiguous VG')
        if match:
            v=match[0]
            require(v['vg_attr'].startswith('wz--'),'VG not writable, partial or exported')
            s['vgs'][vg]=dict(pe=number(v['vg_extent_size']),free=number(v['vg_free_count']),uuid=v['vg_uuid'])
        for path in g['physical_volumes']:
            require(real(path).startswith('/dev/') and stat.S_ISBLK(os.stat(path).st_mode),'Not a block device: '+path)
            tree=json.loads(run(['lsblk','-b','-J','-p','-o','NAME,TYPE,SIZE,RO,MOUNTPOINT,MAJ:MIN',path]))['blockdevices']
            require(len(tree)==1,'Ambiguous device: '+path)
            d=tree[0]
            pv=[v for v in pvs if same(v['pv_name'],path)]
            require(len(pv)<=1,'Ambiguous PV: '+path)
            p=pv[0] if pv else {}
            children=d.get('children') or []
            if not p:
                # A signature scanner alone cannot establish that an entire disk has no partitions.
                require(not children, 'Disk has dependent block devices: '+path)
                require(not any(len(e)>1 and same(e[0],path) for e in fstab),'PV path present in fstab')
                require(not d['type']=='mpath','New multipath devices require manual initialization')
            used=any(not (p.get('vg_name')==vg and c['type']=='lvm') for c in children)
            s['devices'][path]=dict(id=d['maj:min'],type=d['type'],ro=str(d['ro']).lower() not in ('0','false'),
                mounted=bool(d['mountpoint']) or any(same(x[0],path) for x in mounts),
                children=used,pv=bool(pv),owner=p.get('vg_name',''),uuid=p.get('pv_uuid',''),
                bytes=number(p.get('pv_size',d['size'])),sigs=signatures(path))
        for l in g['logical_volumes']:
            key=vg+'/'+l['lv_name']
            path='/dev/'+key
            mp=l['mount_point']
            rows=[x for x in lvs if x['vg_name']==vg and x['lv_name']==l['lv_name']]
            uuid=''
            require(not os.path.lexists(mp) or os.path.isdir(mp),'Mount must be directory')
            require(real(mp)==mp,'Symlinked mount path')
            if not rows:
                require(not os.path.lexists(path),'Unrecognized LV device: '+key)
            if rows:
                require(os.path.exists(path) and stat.S_ISBLK(os.stat(path).st_mode),'Missing LV device: '+key)
                lv=rows[0]
                sigs=signatures(path)
                fs=''
                if sigs:
                    info=dict(x.split('=',1) for x in run(['blkid','-p','-o','export',path]).splitlines() if '=' in x)
                    fs=info.get('TYPE','')
                    uuid=info.get('UUID','')
                    require(fs and set(sigs)=={fs},'Ambiguous LV signatures')
                s['lvs'][key]=dict(bytes=number(lv['lv_size']),uuid=lv['lv_uuid'],fs=fs,
                    linear=all(x['segtype']=='linear' for x in rows) and lv['lv_attr'].startswith('-w') and lv['lv_attr'][4:6] in ('a-','ao'))
            def matches(src):
                return same(src,path) or bool(uuid and src=='UUID='+uuid)
            conflict=False
            if rows and lv['lv_attr'][5]=='o' and not any(same(x[0],path) for x in mounts):
                conflict=True
            flags=[]
            for entries in [mounts,fstab]:
                selected=[e for e in entries if len(e)==3 and (e[1]==mp or matches(e[0]))]
                conflict |= len(selected)>1 or any(not matches(src) or dst!=mp or typ!=l['filesystem'] for src,dst,typ in selected)
                flags.append(bool(selected))
            conflict |= any(len(e)>1 and e[1].startswith(mp+'/') for e in mounts+fstab)
            if not flags[0] and os.path.isdir(mp):
                conflict |= bool(os.listdir(mp))
            s['mounts'][mp]=dict(mounted=flags[0],persisted=flags[1],conflict=conflict)
    return s

def digest(state):
    return hashlib.sha256(json.dumps(state,sort_keys=True).encode()).hexdigest()

def inspect(groups, state, expected=None, created=()):
    token=digest(state)
    require(not expected or expected==token,'Storage drift after preflight. Run a fresh plan.')
    actions=plan(groups,state,created)
    return dict(actions=actions,fingerprint=token,changed=False)

def main():
    from ansible.module_utils.basic import AnsibleModule
    m=AnsibleModule(argument_spec=dict(groups=dict(type='list',elements='dict',required=True),
        fingerprint=dict(type='str'),created=dict(type='list',elements='str',default=[])),supports_check_mode=True)
    def run(args):
        rc,out,err=m.run_command(args,environ_update={'LC_ALL':'C'},expand_user_and_vars=False)
        require(rc==0,args[0]+' probe failed (rc '+str(rc)+')')
        return out
    try:
        g=m.params['groups']
        validate(g)
        for tool in ['lvm','lvchange','lsblk','blkid','wipefs','findmnt','pvs','vgs','lvs','pvcreate','vgcreate','vgextend','lvcreate','lvextend','mount']+['mkfs.'+l['filesystem'] for v in g for l in v['logical_volumes']]:
            require(shutil.which(tool),'Missing prerequisite: '+tool)
        m.exit_json(**inspect(g,snapshot(g,run),m.params['fingerprint'],m.params['created']))
    except (ValueError,KeyError,OSError,TypeError,ArithmeticError,IndexError) as exc:
        m.fail_json(msg=str(exc),changed=False)
if __name__=='__main__':
    main()
