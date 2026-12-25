from copy import deepcopy

class FilterModule(object):
    def filters(self):
        return {'v21_build': build, 'v21_report': report}

    def normalize_web(self, request):
        """Canonicalize previous V2 forms per IP, including mixed legacy profiles."""
        r = deepcopy(request)
        targets = r['targets']
        by_ip = {t['target_ip']: t for t in targets}
        profiles = {p['id']: p for p in r.get('profiles', {}).get('monitoring', [])}
        for t in targets:
            ops = t['operations']
            stack = str(t.get('stack', '')).strip().lower()
            if stack in ('nginx', 'openresty'):
                t['stack'] = stack
            old, new = 'zabbix-config-for-nginx', 'zabbix-config-for-openresty'
            if old in ops and new in ops:
                raise ValueError('Select one web monitoring operation for ' + t['target_ip'])
            if stack == 'openresty' and old in ops:
                ops[ops.index(old)] = new
            if new in ops and stack != 'openresty':
                raise ValueError('OpenResty monitoring requires stack=openresty for ' + t['target_ip'])
            if stack in ('nginx', 'openresty') and any(
                op in ops for op in ('install-nginx', 'install-openresty', 'install-haproxy',
                                     'zabbix-config-for-haproxy') if not op.endswith('-' + stack)
            ):
                raise ValueError('Stack conflicts with web operations for ' + t['target_ip'])
            profile = profiles.get((t.get('profiles') or {}).get('monitoring'), {})
            if profile.get('type') == 'openresty' and new not in ops:
                raise ValueError('OpenResty profile requires OpenResty monitoring for ' + t['target_ip'])
            if new in ops:
                fields = profile.get('openresty', profile.get('nginx', {}))
                if not isinstance(fields, dict) or not isinstance(fields.get('uri_checks', []), list):
                    raise ValueError('Expected openresty.uri_checks list for ' + t['target_ip'])
                for check in fields.get('uri_checks', []):
                    if not isinstance(check, dict) or not all(isinstance(check.get(k), str) and check[k].strip()
                            for k in ('uri_name', 'nginx_log_file_path', 'log_format')):
                        raise ValueError('Invalid OpenResty URI check for ' + t['target_ip'])
        for g in r.get('topology', {}).get('ha_groups', []):
            members = g.get('members', {})
            stacks = [by_ip.get(members.get(role, g.get(role + '_ip')), {}).get('stack')
                      for role in ('master', 'backup')]
            service = g.get('service', g.get('lb_type'))
            if service == 'nginx' and stacks == ['openresty', 'openresty']:
                g['service'] = service = 'openresty'
            if ('openresty' in stacks and service != 'openresty') or (
                    service == 'openresty' and any(x and x != 'openresty' for x in stacks)):
                raise ValueError('OpenResty HA service and member stacks must match')
        return r

    def ha_settings(self, group):
        g = deepcopy(group)
        members = g.get('members') or {}
        keep = g.get('keepalived') or {}
        sync = g.get('synchronization') or {}
        return {
            'group_name': g.get('id', g.get('group_name', '')),
            'lb_type': g.get('service', g.get('lb_type', '')),
            'master_ip': members.get('master', g.get('master_ip', '')),
            'backup_ip': members.get('backup', g.get('backup_ip', '')),
            'keepalived_enabled': bool(keep.get('enabled', g.get('keepalived_enabled', False))),
            'keepalived_vip': keep.get('vip', g.get('keepalived_vip', '')),
            'keepalived_vrid': keep.get('vrid', g.get('keepalived_vrid', 0)),
            'keepalived_check_ports': keep.get('check_ports', g.get('keepalived_check_ports', [])),
            'lsyncd_enabled': bool(sync.get('enabled', g.get('lsyncd_enabled', False))),
            'lsyncd_custom_paths': sync.get('paths', g.get('lsyncd_custom_paths', [])),
        }

    def monitoring_settings(self, profile, targets):
        p = deepcopy(profile)
        p['profile_name'] = p.get('id', p.get('profile_name', ''))
        p['profile_type'] = p.get('type', p.get('profile_type', 'shared'))
        p['target_ips'] = [t.get('target_ip') for t in targets
                           if (t.get('profiles') or {}).get('monitoring') == p['profile_name']]
        agent = p.get('agent') or {}
        p['zabbix_port'] = agent.get('port', p.get('zabbix_port', 10052))
        p['socket_scripts'] = p.get('socket_checks', p.get('socket_scripts', []))
        nginx = p.get('nginx') or {}
        openresty = p.get('openresty') or {}
        p['openresty_uri_mon_raw'] = openresty.get('uri_checks', nginx.get('uri_checks', p.get('nginx_uri_mon_raw', [])))
        haproxy = p.get('haproxy') or {}
        p['nginx_uri_mon_raw'] = nginx.get('uri_checks', p.get('nginx_uri_mon_raw', []))
        p['haproxy_uri_mon_raw'] = haproxy.get('uri_checks', p.get('haproxy_uri_mon_raw', []))
        return p


from pathlib import Path
import json, os, ipaddress, runpy
ROOT=Path(__file__).resolve().parents[2]
validate_storage=runpy.run_path(str(ROOT/'library/bootstrap_storage.py'))['validate']
CONTROL=['generate-hostname','update-sshconfig']
ORDER=CONTROL+['set-hostname','ad-realm-join','lvm','install-nginx','install-openresty','install-haproxy','install-redis','app_server','keepalived','lsyncd','zabbix-config-base','zabbix-config-for-nginx','zabbix-config-for-openresty','zabbix-config-for-haproxy']
def check(ok,message):
    if not ok: raise ValueError(message)

def index(items,k='id'):
    result={x[k]:x for x in items}
    check(len(result)==len(items) and all(result),'Duplicate or empty '+k)
    return result

def resolve_storage(plan,profiles):
    if 'profile' in plan:
        check(plan['profile'] in profiles,'Unknown storage profile')
        groups=deepcopy(profiles[plan['profile']]['volume_groups'])
        byname=index(groups,'vg_name')
        for name,override in plan.get('overrides',{}).get('volume_groups',{}).items():
            check(name in byname,'Unknown VG override')
            byname[name].update(override)
    else:
        groups=plan['volume_groups']
    validate_storage(groups)
    return {'volume_groups':groups}

def build(raw,blocked=(),authenticated_user=""):
    try:
        import jsonschema
        check(not blocked,'Reserved input, job tags or check mode')
        validator=jsonschema.Draft202012Validator(json.loads((ROOT/'schemas/request-v2.json').read_text()),format_checker=jsonschema.FormatChecker())
        err=next(validator.iter_errors(raw),None)
        if err:
            return dict(valid=False,error='Schema '+str(err.validator)+' failed at '+err.json_path)
        f=FilterModule()
        r=f.normalize_web(raw)
        req=r['request']
        requester = str(authenticated_user or req.get('requested_by','')).strip()
        apply=req['execution_mode']=='apply'
        live=req.get('preflight','live')=='live'
        sec=r.get('security',{})
        check(not apply or (live and sec.get('apply_acknowledgement') is True),'Apply requires acknowledgement and live preflight')
        check(req['project_name'].strip(),'Missing project name')
        policy=dict(fail_on_unassigned_operation=True,fail_on_partial_execution=True)
        policy.update(r.get('operations_policy',{}))
        targets=index(r['targets'],'target_ip')
        groups=index(r.get('topology',{}).get('ha_groups',[]))
        monitoring=index(r.get('profiles',{}).get('monitoring',[]))
        profiles=index(r.get('storage_profiles',[]))
        plans=index(r.get('storage_plans',[]),'target_ip')
        for pr in profiles.values():
            sample=deepcopy(pr['volume_groups'])
            for i,g in enumerate(sample):
                g.setdefault('physical_volumes',['/dev/placeholder'+str(i)])
            validate_storage(sample)
        check(set(plans)<=set(targets),'Storage assigned to unknown target')
        resolved={ip:resolve_storage(p,profiles) for ip,p in plans.items()}
        members={};vips=set();vrids=set()
        for name,g in groups.items():
            for role,ip in g['members'].items():
                check(ip in targets and ip not in members,'Unknown or repeated HA member')
                t=targets[ip]
                check(t.get('topology')==dict(ha_group=name,ha_role=role),'HA membership mismatch')
                check(not t.get('stack') or t['stack']==g['service'],'HA stack mismatch')
                members[ip]=f.ha_settings(g)
            k=g.get('keepalived',{})
            if k.get('enabled'):
                vip=k.get('vip')
                check(vip and k.get('vrid') and vip not in targets and vip not in vips and k['vrid'] not in vrids,'Missing or conflicting VIP/VRID')
                check(not ipaddress.ip_address(vip).is_multicast and not ipaddress.ip_address(vip).is_unspecified,'Invalid VIP')
                vips.add(vip);vrids.add(k['vrid'])
            sync=g.get('synchronization',{})
            if sync.get('enabled'):
                paths=sync.get('paths',[])
                check(paths and all('..' not in p.split('/') and p.strip('/') and os.path.normpath(p)==p.rstrip('/') for p in paths),'Invalid synchronization paths')
        rows=[];selected=set();warnings=[]
        for ip,t in targets.items():
            ops=set(t['operations'])
            ha=members.get(ip,{})
            check(bool(ha)==('topology' in t),'Unresolved HA membership')
            check(not ipaddress.ip_address(ip).is_unspecified and not ipaddress.ip_address(ip).is_multicast and not ipaddress.ip_address(ip).is_loopback,'Invalid remote IP')
            if ha.get('keepalived_enabled'):ops.add('keepalived')
            if ha.get('lsyncd_enabled') and ha['master_ip']==ip:ops.add('lsyncd')
            check('lvm' not in ops or ip in plans,'Missing Storage Plan for '+ip)
            if ip in plans and 'lvm' not in ops:warnings.append('Storage without operation for '+ip)
            z=[x for x in ops if x.startswith('zabbix-')]
            check(len(z)<=1,'Multiple monitoring operations')
            ref=t.get('profiles',{}).get('monitoring')
            check(ref is None or ref in monitoring,'Unknown monitoring profile')
            if ref and not z:warnings.append('Monitoring without operation for '+ip)
            m=monitoring.get(ref,{})
            stack=t.get('stack','')
            web={o.split('-')[-1] for o in ops if o in ('install-openresty','install-nginx','install-haproxy') or o.startswith('zabbix-config-for-')}
            check(len(web)<=1 and (not web or not (ha or stack) or (ha.get('lb_type') or stack) in web),'Incompatible service selection')
            if z and m:
                typ=m['type']
                check(typ=='shared' or z[0]=='zabbix-config-for-'+typ or (typ=='nginx' and z[0]=='zabbix-config-for-openresty'),'Monitoring type mismatch')
                index(m.get('socket_checks',[]),'name')
                if z[0]=='zabbix-config-for-haproxy':
                    for c in m.get('haproxy',{}).get('uri_checks',[]):
                        check(c['uri_name'].strip() and c['log_format'].strip() and c['haproxy_log_file_path'].startswith('/'),
                              'HAProxy URI requires nonempty name, absolute log file path and format for '+ip)
            host=t['hostname']
            generated='generate-hostname' in ops
            check(generated==(host['mode']=='generated'),'Hostname generation mismatch')
            if host['mode']=='existing':
                check('set-hostname' not in ops, 'Existing hostname mode cannot use set-hostname for '+ip)
                check(not host.get('value'), 'Existing hostname mode cannot specify a hostname value for '+ip)
            elif host['mode']=='manual':
                check(bool(host.get('value')), 'Missing manual hostname for '+ip)
            if ops.intersection(CONTROL):check(t.get('server_description','').strip(),'Controller actions require description')
            if 'update-sshconfig' in ops:check(sec.get('sshconfig_acknowledgement') is True,'SSH configuration acknowledgement required')
            check(ops<=set(ORDER),'Unknown operation')
            selected.update(ops)
            rows.append(dict(ip=ip,needs_target=bool(ops.difference(CONTROL) or ha.get('lsyncd_enabled')),alias='srvb_'+ip.replace('.','_'),hostname=host.get('value',''),hostname_mode=host['mode'],description=t.get('server_description',''),
                             ops=[x for x in ORDER if x in ops],stack=stack,ha=ha,storage=resolved.get(ip,{}),
                             monitoring=f.monitoring_settings(m,[t]) if m else {}))
        for ip,h in members.items():
            if h.get('lsyncd_enabled') or h.get('keepalived_enabled'):
                check(targets[ip].get('stack')==h['lb_type'] or 'install-'+h['lb_type'] in targets[ip]['operations'],'HA service must match target stack or installation')
        check(not warnings or not policy['fail_on_unassigned_operation'],'Unassigned operations: '+', '.join(warnings))
        check(selected,'No assigned operations')
        creds=[]
        if selected.intersection(CONTROL):creds+=['CONTROLLER_HOST','CONTROLLER_OAUTH_TOKEN','GITLAB_SSH_KEY_FILE']
        if 'ad-realm-join' in selected:creds+=['AD_JOIN_USER','AD_JOIN_PASS']
        if any(o.startswith('zabbix-') for o in selected):creds+=['ZABBIX_URL','ZABBIX_USER','ZABBIX_PASSWORD','ZABBIX_PROXY_MAP_JSON','ZABBIX_PROXY_MONITORING_HOSTS_JSON']
        if live:
            if 'generate-hostname' in selected: check(requester and not any(c in requester for c in '\r\n|'), 'Generate hostname requires requested_by or ansibleforms_user.username')
            check(all(os.getenv(k,'').strip() for k in creds),'Required AWX credential missing')
            if 'GITLAB_SSH_KEY_FILE' in creds: check(os.path.isfile(os.getenv('GITLAB_SSH_KEY_FILE')),'Missing GitLab key file')
        return dict(valid=True,connection=r['connection'],apply=apply,live=live,rows=rows,ops=sorted(selected),policy=policy,warnings=warnings,
                    audit=dict(project=req['project_name'],requested_by=requester,change_ticket=req.get('change_ticket',''),
                               execution_mode=req['execution_mode'],live=live,security=sec))
    except ImportError:
        return dict(valid=False,error='Install jsonschema in the execution environment')
    except (ValueError,TypeError,KeyError,AttributeError) as e:
        return dict(valid=False,error=str(e) if isinstance(e,ValueError) else 'Invalid request')

def report(raw,model,hosts,problem,controller):
    results=[]
    if not model.get('valid'):
        targets=raw.get('targets') if isinstance(raw,dict) else []
        for t in (targets if isinstance(targets,list) else []) or [{}]:
            addr=t.get('target_ip','unknown') if isinstance(t,dict) else 'unknown'
            try: addr=str(ipaddress.IPv4Address(str(addr)))
            except ValueError: addr='unknown'
            results.append(dict(target_ip=addr,
                                status='VALIDATION_FAILED',operations=[],errors=[model.get('error','Invalid request')]))
        return results
    for row in model['rows']:
        h=hosts.get(row['alias'],{})
        data=dict(controller.get(row['ip'],{}))
        data.update(h.get('operation_log',{}))
        error=h.get('preflight_error','') or problem
        if hosts.get('localhost',{}).get('controller_failed',False):
            for op in CONTROL:
                if op in row['ops'] and op not in data:
                    data[op]=dict(status='FAILED',error='Controller preparation failed')
        ops=[]
        for op in row['ops']:
            status='SKIPPED' if error or model['apply'] else 'PLANNED'
            result=data.get(op,dict(status=status))
            ops.append(dict(result,name=op))
        states={o['status'] for o in ops}
        if error:status='VALIDATION_FAILED'
        elif not ops:status='SKIPPED'
        elif not model['apply']:status='PLANNED'
        elif states=={'SUCCESS'}:status='SUCCESS'
        elif 'SUCCESS' in states:status='PARTIAL_FAILURE'
        elif 'FAILED' in states or 'RUNNING' in states:status='FAILED'
        else:status='SKIPPED'
        for op in ops:
            if op['status']=='RUNNING':op.update(status='FAILED',error='Host disconnected or execution interrupted')
        results.append(dict(target_ip=row['ip'],status=status,operations=ops,errors=([error] if error else [])+
            [o['error'] for o in ops if o.get('error')],resolved_storage=row['storage'],storage_actions=h.get('storage_probe',{}).get('actions',[]),
            storage_migrations=h.get('storage_migrations',[]),
            monitoring_plan=hosts.get('localhost',{}).get('monitoring_preview',{}).get(row['ip'],{}),
            zabbix_sync_status=h.get('srvb_zabbix_sync_status','NOT_RUN')))
    return results
