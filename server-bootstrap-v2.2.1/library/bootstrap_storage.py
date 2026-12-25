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
            if l.get('existing_data_policy','fail')=='migrate':
                require(not any(below(x,mount) or below(mount,x) for x in ('/run/server-bootstrap-storage','/etc/server-bootstrap-storage')), 'Migration path conflicts with state directories')
            require(l['filesystem'] in ('xfs','ext4') and type(l.get('allow_extend',False)) is bool,'Invalid filesystem or allow_extend')
            require(l.get('existing_data_policy','fail') in ('fail','migrate'),'Invalid existing data policy')
            if l['size']=='100%FREE':
                require(i==len(g['logical_volumes'])-1,'100%FREE must occur once and last')
            else:
                size_bytes(l['size'])

    for g in groups:
        for l in g['logical_volumes']:
            if l.get('existing_data_policy','fail')=='migrate':
                backup=l['mount_point']+'.bootstrap-backup'
                require(not any(below(m,backup) or below(backup,m) for m in mounts),'Migration backup overlaps a requested mount: '+backup)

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
            source=mp.get('migration')
            if source:
                require(l.get('existing_data_policy','fail')=='migrate','Non-empty mount directory: '+mount)
                require(not mp['mounted'] and not mp['persisted'],'Existing mount or fstab conflicts with migration: '+mount)
                require(not lv or key in created,'Existing LV with source data requires manual review: '+key)
            now=lv['bytes']//pe if lv else 0
            auto=l['size']=='100%FREE'
            grow=l.get('allow_extend',False)
            desired=now+(free if not lv or grow else 0) if auto else ceil(size_bytes(l['size']),pe)
            need=desired-now
            require(need>=0, 'Shrink refused: '+key)
            require(need<=free, 'Insufficient free extents: '+key)
            require(desired>0, 'No free space for '+key)
            if source:
                require(desired*pe>=source['bytes']+max(64*M,source['bytes']//10),'Insufficient planned migration capacity: '+mount)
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
                actions.append(dict(kind='migration',dev='/dev/'+key,path=mount,fs=fs,source=source,lv_uuid=lv.get('uuid','') if lv else '') if source else dict(kind='mount',dev='/dev/'+key,path=mount,fs=fs,persisted=mp['persisted'],mounted=mp['mounted']))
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
            conflicts=[]
            if rows and lv['lv_attr'][5]=='o' and not any(same(x[0],path) for x in mounts):
                conflicts.append('LV '+path+' is open but has no matching mount in this namespace (possible other consumer or namespace)')
            flags=[]
            for origin,entries in [('active mount',mounts),('fstab',fstab)]:
                selected=[e for e in entries if len(e)==3 and (e[1]==mp or matches(e[0]))]
                if len(selected)>1:
                    conflicts.append(origin+': multiple entries for destination or requested LV')
                for src,dst,typ in selected:
                    reason=[]
                    if not matches(src):reason.append('different source (expected '+path+')')
                    if dst!=mp:reason.append('requested LV assigned elsewhere')
                    if typ!=l['filesystem']:reason.append('filesystem mismatch (expected '+l['filesystem']+')')
                    if reason:
                        conflicts.append(origin+': '+src+' -> '+dst+' ('+typ+'): '+', '.join(reason))
                flags.append(bool(selected))
                for entry in entries:
                    if len(entry)>1 and entry[1].startswith(mp+'/'):
                        conflicts.append(origin+': nested mount '+entry[1]+' (source '+entry[0]+')')
            conflict=bool(conflicts)
            migration=None
            backup,temporary,journal_path=migration_paths(mp)
            journal=read_journal(journal_path)
            if not journal and l.get('existing_data_policy','fail')=='migrate':
                require(not os.path.lexists(backup) and not os.path.lexists(temporary),'Unexpected existing migration backup or staging path: '+mp)
            if journal:
                require(journal.get('stage')=='committed' and journal.get('source')==mp and journal.get('device')==path and journal.get('uuid')==uuid and all(flags) and not conflict,
                        'Migration journal requires manual review: '+migration_paths(mp)[2])
            require(not conflict,'Mount or fstab conflicts with '+mp+': '+'; '.join(conflicts))
            if not flags[0] and os.path.isdir(mp) and os.listdir(mp):
                require(l.get('existing_data_policy','fail')=='migrate','Non-empty mount directory (migration not enabled): '+mp)
                require(not flags[1],'Existing fstab entry prevents migration: '+mp)
                migration=migration_source(mp)
            s['mounts'][mp]=dict(mounted=flags[0],persisted=flags[1],conflict=conflict)
            if migration:s['mounts'][mp]['migration']=migration
    return s

def digest(state):
    return hashlib.sha256(json.dumps(state,sort_keys=True).encode()).hexdigest()

def inspect(groups, state, expected=None, created=()):
    token=digest(state)
    require(not expected or expected==token,'Storage drift after preflight. Run a fresh plan.')
    actions=plan(groups,state,created)
    return dict(actions=actions,fingerprint=token,changed=False)

# Migration is opt-in. The original source is never deleted by this module.
def below(path, root):
    return path == root or path.startswith(root.rstrip('/')+'/')

def migration_paths(path):
    tag=hashlib.sha256(path.encode()).hexdigest()[:20]
    return (path+'.bootstrap-backup', '/run/server-bootstrap-storage/'+tag,
            '/etc/server-bootstrap-storage/'+tag+'.json')

def unescape_mount(value):
    return re.sub(r'\\([0-7]{3})',lambda m:chr(int(m[1],8)),value)

def mount_records(path='/proc/self/mountinfo'):
    with open(path) as f:
        return [(p[2],unescape_mount(p[3]),unescape_mount(p[4])) for p in (l.split() for l in f) if len(p)>5]

def tree_info(path):
    root=os.lstat(path)
    require(stat.S_ISDIR(root.st_mode) and not stat.S_ISLNK(root.st_mode),'Migration source must be a real directory: '+path)
    digestor=hashlib.sha256()
    inodes=set(); links={}; total=0
    stack=[path]
    while stack:
        p=stack.pop()
        s=os.lstat(p)
        require(s.st_dev==root.st_dev,'Nested filesystem in migration source: '+p)
        i=(s.st_dev,s.st_ino)
        if i not in inodes:
            inodes.add(i)
            total+=s.st_size if stat.S_ISREG(s.st_mode) else 4096
        if not stat.S_ISDIR(s.st_mode) and s.st_nlink>1:
            count,expected=links.get(i,(0,s.st_nlink));links[i]=(count+1,expected)
        digestor.update(json.dumps([os.path.relpath(p,path),s.st_ino,s.st_mode,s.st_uid,s.st_gid,s.st_size,s.st_mtime_ns,s.st_ctime_ns,s.st_nlink]).encode())
        if stat.S_ISDIR(s.st_mode):
            stack.extend(sorted((os.path.join(p,n) for n in os.listdir(p)),reverse=True))
    require(all(a==b for a,b in links.values()),'Hardlink outside migration tree: '+path)
    return dict(bytes=total,inodes=len(inodes),tree=digestor.hexdigest()),inodes

def check_quiescent(path, inodes):
    """Conservative scan of visible Linux processes; maintenance window is still mandatory."""
    host_mounts=mount_records()
    require(not any(below(target,path) for _,_,target in host_mounts),'Source has active mount or nested mount: '+path)
    dev,root,target=max((x for x in host_mounts if below(path,x[2])),key=lambda x:len(x[2]))
    source_root=os.path.normpath(os.path.join(root,os.path.relpath(path,target)))
    namespaces=set()
    for pid in os.listdir('/proc'):
        if not pid.isdigit():continue
        proc='/proc/'+pid
        try:
            ns=os.stat(proc+'/ns/mnt').st_ino
            if ns not in namespaces:
                for d,r,t in mount_records(proc+'/mountinfo'):
                    require(not below(t,path) and not (d==dev and below(r,source_root)),
                            'Source exposed through active mount namespace: '+t)
                with open(proc+'/mountinfo') as mi:
                    for line in mi:
                        tail=line.partition(' - ')[2].split()
                        if len(tail)>=3 and tail[0]=='overlay':
                            for opt in tail[2].split(','):
                                key,sep,value=opt.partition('=')
                                if sep and key in ('lowerdir','upperdir','workdir'):
                                    require(not any(below(unescape_mount(v),path) for v in value.split(':')),
                                            'Source is used by active overlay mount: '+path)
                namespaces.add(ns)
            for ref in ['cwd','root','exe']+['fd/'+n for n in os.listdir(proc+'/fd')]:
                try:
                    s=os.stat(proc+'/'+ref)
                    dest=os.readlink(proc+'/'+ref)
                    require((s.st_dev,s.st_ino) not in inodes and not below(re.sub(r' \(deleted\)$','',dest),path),
                            'Storage migration blocked: PID '+pid+' uses '+path)
                except (FileNotFoundError,ProcessLookupError):continue
            with open(proc+'/maps') as maps:
                for line in maps:
                    fields=line.split(None,5)
                    if len(fields)<5:continue
                    major,minor=(int(v,16) for v in fields[3].split(':'))
                    ident=(os.makedev(major,minor),int(fields[4]))
                    name=re.sub(r' \(deleted\)$','',fields[5].strip()) if len(fields)==6 else ''
                    require(ident not in inodes and not below(name,path),'Storage migration blocked: PID '+pid+' maps '+path)
        except (FileNotFoundError,ProcessLookupError):continue
        except PermissionError:
            require(not os.path.exists(proc),'Cannot inspect process '+pid+'; stop services and check process visibility')

def migration_source(path,tools=True):
    backup,temporary,journal=migration_paths(path)
    require(not os.path.lexists(backup),'Migration backup already exists; manual review required: '+backup)
    require(not os.path.lexists(temporary),'Migration staging path already exists; manual review required: '+temporary)
    require(not os.path.lexists(journal),'Migration journal already exists; manual review required: '+journal)
    if tools:
        for tool in ('rsync','mount','umount','blkid','sync'):
            require(shutil.which(tool),'Missing migration prerequisite: '+tool)
    info,inodes=tree_info(path)
    check_quiescent(path,inodes)
    return info

def read_journal(path):
    if not os.path.lexists(path):return None
    require(not os.path.islink(path),'Unsafe migration journal')
    with open(path) as f:return json.load(f)

def atomic_bytes(path,data,template=None):
    import tempfile
    parent=os.path.dirname(path)
    fd,tmp=tempfile.mkstemp(prefix='.bootstrap-',dir=parent)
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(data);f.flush();os.fsync(f.fileno())
        if template:
            st=os.stat(template);os.chown(tmp,st.st_uid,st.st_gid);shutil.copystat(template,tmp)
            with open(tmp,'rb') as f:os.fsync(f.fileno())
        os.replace(tmp,path)
        dirfd=os.open(parent,os.O_DIRECTORY)
        try:os.fsync(dirfd)
        finally:os.close(dirfd)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)

def secure_dir(path):
    os.makedirs(path,mode=0o700,exist_ok=True)
    s=os.lstat(path)
    require(stat.S_ISDIR(s.st_mode) and s.st_uid==0 and not s.st_mode&0o077 and os.path.realpath(path)==path,'Unsafe migration state directory: '+path)

def migrate(action,groups,created,run,fstab_path="/etc/fstab"):
    """Transactional cutover for a single newly created LV; do not remove original data."""
    import fcntl
    path,dev,fs=action['path'],action['dev'],action['fs']
    require(dev.startswith('/dev/') and dev[5:] in created and bool(action.get('lv_uuid')),'Migration destination must be a newly created LV with verified LV UUID')
    backup,tmp,journal=migration_paths(path)
    secure_dir(os.path.dirname(journal));secure_dir(os.path.dirname(tmp))
    lockpath=os.path.dirname(journal)+'/migration.lock'
    fd=os.open(lockpath,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        current=plan(groups,snapshot(groups,run),created)
        require(any(a==action for a in current),'Migration plan changed; run a fresh Plan')
        before=action['source']
        require(migration_source(path)==before,'Source changed since migration inspection')
        uuid=run(['blkid','-s','UUID','-o','value',dev]).strip()
        require(re.fullmatch(r'[A-Za-z0-9-]+',uuid),'Invalid filesystem UUID')
        require(not os.path.islink(fstab_path),'Symlinked fstab requires manual review')
        with open(fstab_path,'rb') as f:original=f.read()
        # A controlled, private, persistent journal and original fstab copy enable manual crash recovery.
        fstab_backup=journal+'.fstab'
        require(not os.path.lexists(fstab_backup),'Existing fstab recovery file: '+fstab_backup)
        atomic_bytes(fstab_backup,original)
        changed_fstab=False;renamed=False;final_mounted=False;temp_mounted=False;made_target=False
        state=dict(stage='prepared',source=path,backup=backup,temporary=tmp,device=dev,uuid=uuid,fstab_backup=fstab_backup)
        def record(stage):
            state['stage']=stage;atomic_bytes(journal,json.dumps(state,indent=2).encode())
        def exact_mount(mount):
            entries=[x for x in mount_records() if x[2]==mount]
            st=os.stat(dev)
            return len(entries)==1 and entries[0][0]==str(os.major(st.st_rdev))+':'+str(os.minor(st.st_rdev))
        def no_mount(mount):
            return not any(below(x[2],mount) for x in mount_records())
        record('prepared')
        try:
            os.mkdir(tmp,0o700)
            run(['mount','-t',fs,dev,tmp]);temp_mounted=True
            require(exact_mount(tmp),'Staging mount is not the expected LV')
            require(set(os.listdir(tmp))<=({'lost+found'} if fs=='ext4' else set()),'Migration destination is not empty')
            space=os.statvfs(tmp)
            require(space.f_bavail*space.f_frsize>=before['bytes'] and space.f_favail>=before['inodes'],'Insufficient destination capacity or inodes')
            require(not (fs=='ext4' and os.path.isdir(tmp+'/lost+found') and os.listdir(tmp+'/lost+found')),'Destination lost+found is not empty')
            require(not (fs=='ext4' and os.path.lexists(path+'/lost+found')),'Source contains lost+found; manual migration required')
            opts=['rsync','-aHAXSx','--numeric-ids']+(['--exclude=/lost+found'] if fs=='ext4' else [])
            record('copying')
            run(opts+['--',path+'/',tmp+'/'])
            require(exact_mount(tmp),'Staging mount changed during migration')
            differences=run(opts+['--dry-run','--checksum','--itemize-changes','--delete','--',path+'/',tmp+'/'])
            require(not differences.strip(),'Migration verification differs; original data retained')
            now,inodes=tree_info(path);require(now==before,'Source changed during migration')
            check_quiescent(path,inodes)
            run(['sync','-f',tmp])
            run(['umount',tmp]);temp_mounted=False
            os.rmdir(tmp)
            require(no_mount(path) and not os.path.lexists(backup),'Source or backup changed before cutover')
            now,inodes=tree_info(path);require(now==before,'Source changed before cutover');check_quiescent(path,inodes)
            with open(fstab_path,'rb') as f:require(f.read()==original,'fstab changed during migration')
            record('cutover')
            os.rename(path,backup);renamed=True
            os.mkdir(path,0o700);made_target=True
            check_quiescent(backup,inodes)
            empty,empty_inodes=tree_info(path);require(not os.listdir(path),'New mount directory is already in use');check_quiescent(path,empty_inodes)
            run(['mount','-t',fs,dev,path]);final_mounted=True
            require(exact_mount(path),'Final mount is not the expected LV')
            require(not run(opts+['--dry-run','--checksum','--itemize-changes','--delete','--',backup+'/',path+'/']).strip(),'Final mount content verification differs')
            with open(fstab_path,'rb') as f:require(f.read()==original,'fstab changed during cutover')
            new=original+(b'' if not original or original.endswith(b'\n') else b'\n')+('UUID='+uuid+' '+path+' '+fs+' defaults 0 '+('2' if fs=='ext4' else '0')+'\n').encode()
            # Record intention before editing fstab. Never overwrite unrelated edits on rollback.
            record('persisting')
            changed_fstab=True;atomic_bytes(fstab_path,new,fstab_path)
            require(exact_mount(path),'Final mount disappeared')
            with open(fstab_path,'rb') as f:require(f.read()==new,'Final fstab verification failed')
            record('committed')
            return dict(changed=True,source=path,backup=backup,device=dev,uuid=uuid,journal=journal,status='MIGRATED')
        except Exception as exc:
            errors=[]
            try:
                if final_mounted:
                    require(exact_mount(path),'Unexpected final mount; manual recovery required')
                    require(not run(opts+['--dry-run','--checksum','--itemize-changes','--delete','--',backup+'/',path+'/']).strip(),'Destination changed after cutover; manual recovery required')
                    run(['umount',path]);final_mounted=False
                if changed_fstab:
                    with open(fstab_path,'rb') as f:actual=f.read()
                    require(actual in (new,original),'fstab changed; refusing rollback overwrite')
                    if actual==new:atomic_bytes(fstab_path,original,fstab_path)
                if renamed:
                    require(no_mount(path),'Destination still mounted; manual recovery required')
                    if made_target:os.rmdir(path)  # refuses to remove newly written files
                    require(not os.path.lexists(path),'Destination no longer empty; manual recovery required')
                    os.rename(backup,path)
                if temp_mounted:
                    require(exact_mount(tmp),'Unexpected staging mount; manual recovery required')
                    run(['umount',tmp])
                if os.path.isdir(tmp):os.rmdir(tmp)
            except Exception as rollback:errors.append(str(rollback))
            record('manual_recovery' if errors else 'rolled_back')
            raise ValueError('Migration failed: '+str(exc)+'; '+('manual recovery: '+', '.join(errors) if errors else 'source retained/restored')+'; journal: '+journal)
    finally:os.close(fd)

def main():
    from ansible.module_utils.basic import AnsibleModule
    m=AnsibleModule(argument_spec=dict(groups=dict(type='list',elements='dict',required=True),
        fingerprint=dict(type='str'),created=dict(type='list',elements='str',default=[]),migration=dict(type='dict')),supports_check_mode=True)
    def run(args):
        rc,out,err=m.run_command(args,environ_update={'LC_ALL':'C'},expand_user_and_vars=False)
        require(rc==0,args[0]+' probe failed (rc '+str(rc)+')')
        return out
    try:
        g=m.params['groups']
        validate(g)
        for tool in ['lvm','lvchange','lsblk','blkid','wipefs','findmnt','pvs','vgs','lvs','pvcreate','vgcreate','vgextend','lvcreate','lvextend','mount']+['mkfs.'+l['filesystem'] for v in g for l in v['logical_volumes']]:
            require(shutil.which(tool),'Missing prerequisite: '+tool)
        if m.params['migration']:
            require(not m.check_mode,'Migration is not permitted in check mode')
            m.exit_json(**migrate(m.params['migration'],g,m.params['created'],run))
        m.exit_json(**inspect(g,snapshot(g,run),m.params['fingerprint'],m.params['created']))
    except (ValueError,KeyError,OSError,TypeError,ArithmeticError,IndexError) as exc:
        m.fail_json(msg=str(exc),changed=bool(m.params.get('migration') and 'journal:' in str(exc)))
if __name__=='__main__':
    main()
