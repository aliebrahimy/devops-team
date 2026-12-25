"""Non-destructive V2.2 regression tests: real Bash, local Git, Jinja render and Python collector."""
from pathlib import Path
from unittest import TestCase, main
import copy, concurrent.futures, json, os, runpy, subprocess, tempfile, yaml
from jinja2 import Environment, StrictUndefined
from jinja2.nativetypes import NativeEnvironment
ROOT=Path(__file__).resolve().parents[1]
def read(path):return (ROOT/path).read_text()
def y(path):return yaml.safe_load(read(path))
script=ROOT/'roles/generate-hostname/update_server_list.sh'
build=runpy.run_path(str(ROOT/'plugins/filter/request_v2.py'))['build']
def git(cwd,*args,ok=True):
    r=subprocess.run(['git','-C',str(cwd),*args],capture_output=True,text=True)
    if ok: assert r.returncode==0,(args,r.stderr)
    return r
def allocate(file,ip,owner='alice',desc='Example',ok=True):
    r=subprocess.run(['bash',str(script),ip,owner,desc],env=dict(os.environ,SERVER_PREPARATION_FILE=str(file)),capture_output=True,text=True)
    if ok: assert r.returncode==0,r.stderr
    return r
def render(src,**kw):
    e=Environment(undefined=StrictUndefined)
    e.filters['bool']=bool
    e.filters['to_json']=json.dumps
    return e.from_string(read(src)).render(**kw)
class Regression(TestCase):
    def test_owner_override(self):
        r=y('awx-extra-vars-v2-example.yml')['request_v2']
        r['request']['requested_by']='from-request'
        m=build(r,False,'real-user')
        self.assertTrue(m['valid'],m)
        self.assertEqual(m['audit']['requested_by'],'real-user')
        self.assertEqual(build(r)['audit']['requested_by'],'from-request')
    def test_ssh_root_policy(self):
        r=y('awx-extra-vars-v2-example.yml')['request_v2']
        self.assertTrue(build(r)['valid'])
        r['connection']['ansible_user']='ansible'
        self.assertFalse(build(r)['valid'])
        r['connection']['privilege_mode']='sudo'
        self.assertTrue(build(r)['valid'])
        r['connection']['ansible_user']='root'
        self.assertFalse(build(r)['valid'])
        plan=read('playbooks/plan.yml')
        self.assertIn('ansible_ssh_user: "{{ sb.connection.ansible_user }}"',plan)
        self.assertIn('Validate effective SSH login and escalation policy',plan)
    def test_same_ip_concurrent(self):
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/'Server-Preparation.txt'
            f.write_text('0001 | plva100 | 192.0.2.1 | first | old\n')
            def run(_):return allocate(f,'192.0.2.2').stdout
            with concurrent.futures.ThreadPoolExecutor(5) as pool:
                results=list(pool.map(run,range(5)))
            self.assertEqual(sum('CREATED' in s for s in results),1)
            self.assertEqual(sum('REUSED' in s for s in results),4)
            self.assertTrue(all('inventory_hostname=plva101' in s for s in results))
            original=f.read_text()
            self.assertIn('192.0.2.2 | alice | Example',original)
            self.assertIn('REUSED',allocate(f,'192.0.2.2','bob','changed').stdout)
            self.assertEqual(f.read_text(),original)
            self.assertEqual(len(original.splitlines()),2)
    def test_invalid_or_conflicting_registry(self):
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/'servers'
            for data in [
                '0001 | plva100 | 192.0.2.1 | a | d\n0002 | plva101 | 192.0.2.1 | a | d\n',
                '0001 | plva100 | 192.0.2.1 | a | d\n0002 | plva100 | 192.0.2.2 | a | d\n',
                '0001 | invalid | 192.0.2.1 | a | d\n',
            ]:
                f.write_text(data)
                self.assertNotEqual(allocate(f,'192.0.2.1',ok=False).returncode,0)
                self.assertEqual(f.read_text(),data)
            self.assertNotEqual(allocate(f,'192.0.2.3',desc='bad|record',ok=False).returncode,0)
    def test_two_git_clones_do_not_merge_conflicting_allocations(self):
        with tempfile.TemporaryDirectory() as d:
            d=Path(d);bare=d/'origin.git';bare.mkdir()
            git(bare,'init','--bare','--initial-branch=master')
            def clone(name):
                c=d/name
                git(d,'clone',str(bare),str(c))
                git(c,'config','user.name','Local test')
                git(c,'config','user.email','test@example.invalid')
                return c
            a=clone('a');f=a/'Server-Preparation.txt'
            f.write_text('0001 | plva100 | 192.0.2.1 | a | lab\n')
            git(a,'add',f.name);git(a,'commit','-m','seed');git(a,'push','origin','master')
            b=clone('b')
            self.assertIn('plva101',allocate(f,'192.0.2.2').stdout)
            self.assertIn('plva101',allocate(b/f.name,'192.0.2.3').stdout)
            for c in (a,b):
                self.assertNotIn('.lock',git(c,'status','--porcelain').stdout)
                git(c,'add',f.name);git(c,'commit','-m','allocate')
            git(a,'push','origin','master')
            self.assertNotEqual(git(b,'push','origin','master',ok=False).returncode,0)
            c=clone('fresh')
            self.assertIn('REUSED',allocate(c/f.name,'192.0.2.2').stdout)
            self.assertIn('plva102',allocate(c/f.name,'192.0.2.3').stdout)
    def test_haproxy_uri_input_types(self):
        tasks=y('roles/zabbix/tasks/main.yml')
        n=next(t for t in tasks if t.get('name')=='Normalize HAProxy URI monitoring input')
        e=NativeEnvironment(undefined=StrictUndefined)
        e.filters['from_yaml']=lambda s:yaml.safe_load(s) if isinstance(s,str) else (_ for _ in ()).throw(TypeError('not text'))
        template=e.from_string(n['ansible.builtin.set_fact']['haproxy_uri_mon_parsed'])
        rows=[dict(uri_name='test',haproxy_log_file_path='/var/log/haproxy/haproxy.log',log_format='custom')]
        for v in rows,yaml.safe_dump(rows),[],'[]':
            self.assertEqual(template.render(haproxy_uri_mon_input=v),yaml.safe_load(v) if isinstance(v,str) else v)
        self.assertLess(tasks.index(n),next(i for i,t in enumerate(tasks) if t.get('name')=='Install Zabbix Agent'))
    def test_project_source_and_paths(self):
        disp=read('playbooks/bootstrap-profile.yml')
        self.assertNotIn('v2_project_name',disp)
        self.assertIn("hostvars['localhost'].sb.audit.project",disp)
        paths=y('vars/bootstrap-paths.yml')['srvb_paths']
        hp=paths['haproxy']['log_dir']
        self.assertEqual(hp,'/var/log/haproxy')
        self.assertEqual(paths['haproxy']['default_lvm_mount'],hp)
        rsyslog=render('roles/haproxy/templates/49-haproxy.conf.j2',haproxy_manage_chroot_socket=False,haproxy_log_dir=hp,haproxy_syslog_host='127.0.0.1',haproxy_syslog_port=514,haproxy_syslog_protocol='udp')
        for log in ('haproxy.log','access.log','error.log'):
            self.assertIn(hp+'/'+log,rsyslog)
        self.assertIn(hp+'/*.log',render('roles/haproxy/templates/haproxy-logrotate.j2',haproxy_log_dir=hp,haproxy_logrotate_days=30))
        nginx=render('roles/nginx/templates/nginx_default.conf.j2',nginx_log_dir=paths['nginx']['log_dir'])
        self.assertIn('/opt/nginx/logs/access.log bootstrap_monitor;',nginx)
        op=render('roles/openresty/templates/nginx.conf.j2',openresty_log_dir=paths['openresty']['log_dir'],openresty_listen_port=8080)
        self.assertIn('/opt/openresty/logs/access.log bootstrap_monitor;',op)
        self.assertIn('$request_time',op)
    def test_real_haproxy_collector_render_and_survey(self):
        rows=[dict(uri_name='app',haproxy_log_file_path='/var/log/haproxy/haproxy.log',log_format='custom')]
        config=render('roles/zabbix/monitoring/haproxy/templates/haproxy_uris-mon.yml.j2',haproxy_uri_mon_parsed=rows)
        self.assertEqual(yaml.safe_load(config),rows)
        collector=render('roles/zabbix/monitoring/haproxy/templates/zbx_haproxy_uri_stats.py.j2',zabbix_server='127.0.0.1',zabbix_sender_port=10053,user_defined_hostname='unit-test')
        ns={'__name__':'test'}
        exec(compile(collector,'collector.py','exec'),ns)
        self.assertEqual(ns['DEFAULT_LOG'],'/var/log/haproxy/haproxy.log')
        self.assertEqual(ns['ZABBIX_PORT'],10053)
        self.assertEqual(ns['parse_line']('status=503 request_time=150 client=1 request="GET /api?x=1 HTTP/1.1" upstream_addr=1:2'),('503',150,'/api'))
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/'haproxy_uris.yml';f.write_text(config)
            ns['CONFIG_FILE']=str(f)
            survey=ns['load_survey']()
            self.assertEqual(survey[0]['log_file'],ns['DEFAULT_LOG'])
            ns['pipeline_request_log_files']=lambda:[ns['DEFAULT_LOG'],'/opt/custom.log']
            owned,auto,all_=ns['monitored_log_plan'](survey)
            self.assertEqual(owned,[ns['DEFAULT_LOG']]);self.assertEqual(auto,['/opt/custom.log'])
            self.assertEqual(len(all_),2)
    def test_lsyncd_string_and_object_normalization(self):
        tasks=y('roles/lsyncd/tasks/main.yml')[0]['block']
        n=next(t for t in tasks if t.get('name')=='Collect custom path input')
        e=NativeEnvironment(undefined=StrictUndefined)
        t=e.from_string(n['ansible.builtin.set_fact']['lsyncd_normalized_custom_paths'])
        paths=[]
        for item in ['/opt/app',{'path':'/opt/data'}]:
            paths=t.render(lsyncd_normalized_custom_paths=paths,item=item)
        self.assertEqual(paths,['/opt/app','/opt/data'])
        create=next(t for t in tasks if t.get('name')=='Ensure missing custom Lsyncd source directories exist')
        self.assertEqual(create['loop'],'{{ lsyncd_custom_source_stats.results }}')
        self.assertEqual(create['when'],'not item.stat.exists')
if __name__=='__main__':main(verbosity=2)
