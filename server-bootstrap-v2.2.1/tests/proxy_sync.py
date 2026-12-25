"""Run real selector, host/sockets scripts and agent template against a local fake JSON-RPC endpoint."""
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import json, os, subprocess, tempfile, threading, time
import yaml

root=Path(__file__).resolve().parents[1]
calls=[]
hosts={}
proxies=[dict(name='busy',proxyid='10',state=2,compatibility=1,hosts=100),
         dict(name='light',proxyid='20',state=2,compatibility=1,hosts=5)]
class API(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def do_POST(self):
        q=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        m,p=q['method'],q['params']
        calls.append((m,p))
        msg={'id':q['id'],'jsonrpc':'2.0'}
        try:
            if m!='user.login':
                assert self.headers.get('Authorization')=='Bearer local-test'
                assert 'auth' not in q
            if m=='user.login': result='local-test'
            elif m=='proxy.get': result=[x for x in proxies if x['name'] in p['filter']['name']]
            elif m=='host.get':
                names=p['filter']['host']
                if names==['lookup-error']: raise ValueError('lookup denied')
                result=[hosts[n] for n in names if n in hosts]
            elif m=='item.get':
                result=[dict(hostid=h,key_=k,status=0,state=0,lastclock=int(time.time()),lastvalue=v)
                        for h,v in [('91',85),('92',12)] for k in p['filter']['key_']]
            elif m=='host.update':
                h=next(x for x in hosts.values() if x['hostid']==p['hostid'])
                assert p==dict(hostid=h['hostid'],monitored_by=1,proxyid='20')
                if h['host']=='update-error': raise ValueError('update denied')
                if h['host']!='stale':h.update(proxyid='20',monitored_by='1')
                result={'hostids':[h['hostid']]}
            elif m=='hostgroup.get':result=[{'groupid':'1'}]
            elif m=='template.get':result=[{'templateid':'2'}]
            elif m=='host.create':
                assert p['proxyid']=='20' and p['monitored_by']==1
                hosts[p['host']]=dict(host=p['host'],hostid='80',proxyid='20',monitored_by='1')
                result={'hostids':['80']}
            elif m=='hostinterface.get':result=[{'interfaceid':'2'}]
            elif m=='item.create': result={'itemids':['7']}
            elif m=='trigger.create':result={'triggerids':['8']}
            else: raise ValueError(m)
            msg['result']=result
        except Exception as e:
            msg['error']={'code':-32602,'message':str(e)}
        self.send_response(200)
        self.send_header('Content-Type','application/json')
        self.end_headers()
        self.wfile.write(json.dumps(msg).encode())

# Name, creation permission, initial proxy, expected result.
cases=[('move-no','no','10','PROXY_UPDATED'),('move-yes','yes','10','PROXY_UPDATED'),
       ('unchanged','no','20','PROXY_UNCHANGED'),('missing-no','no',None,'MISSING_SKIPPED'),
       ('missing-yes','yes',None,'HOST_CREATED'),('move-no','no','20','PROXY_UNCHANGED'),
       ('from-server',False,'0','PROXY_UPDATED'),('lookup-error','yes',None,'ERROR'),
       ('update-error','no','10','ERROR'),('stale','no','10','ERROR')]
def main():
    for idx,(name,flag,initial,status) in enumerate(cases):
        if initial and name not in hosts:
            hosts[name]=dict(host=name,hostid=str(100+idx),proxyid=initial,monitored_by='0' if initial=='0' else '1')
    for i,name in enumerate(['mon-busy','mon-light']):
        hosts[name]=dict(host=name,hostid=str(91+i),status=0)
    with HTTPServer(('127.0.0.1',0),API) as server,tempfile.TemporaryDirectory() as tmp:
        threading.Thread(target=server.serve_forever,daemon=True).start()
        env=dict(os.environ,ZABBIX_URL='http://127.0.0.1:%s/api_jsonrpc.php'%server.server_port,
                 ZABBIX_USER='test',ZABBIX_PASSWORD='test',NO_PROXY='127.0.0.1',no_proxy='127.0.0.1',
                 ZABBIX_PROXY_MONITORING_HOSTS_JSON=json.dumps({'busy':'mon-busy','light':'mon-light'}),
                 ANSIBLE_CONFIG=str(root/'ansible.cfg'),ANSIBLE_ROLES_PATH=str(root/'roles'))
        tasks=[{'ansible.builtin.import_role':{'name':'zabbix','tasks_from':'selector','defaults_from':'selector'}},
               {'assert':{'that':"zabbix_proxy_name == 'light'"}},
               {'set_fact':{'zabbix_server':"{{ proxy_map[zabbix_proxy_name] }}"}}]
        for i,(name,flag,initial,status) in enumerate(cases):
            sync={'ansible.builtin.include_role':{'name':'zabbix','tasks_from':'sync-host'}}
            tasks.append({'set_fact':{'user_defined_hostname':name,'srvb_profile_zabbix_add':flag}})
            if status=='ERROR':
                tasks.append({'block':[sync],'rescue':[{'set_fact':{'error_case':name}}]})
                tasks.append({'assert':{'that':"error_case | default('') == '"+name+"'"}})
            else:
                tasks.extend([sync,{'assert':{'that':"srvb_zabbix_sync_status == '"+status+"'"}}])
        tasks.append({'template':{'src':str(root/'roles/zabbix/templates/zabbix_agent2.conf.j2'),'dest':tmp+'/agent.conf'}})
        play=[dict(hosts='localhost',connection='local',become=False,gather_facts=False,
                   vars=dict(proxy_map={'light':'192.0.2.20','busy':'192.0.2.10'},target_ip='192.0.2.11',
                             zabbix_listen_port=10053,server_description='Lab',template_names=['Linux'],
                             socket_scripts=[dict(host='localhost',name='check1',port=443)]),tasks=tasks)]
        path=Path(tmp)/'lab.yml'
        path.write_text(yaml.safe_dump(play,sort_keys=False))
        proc=subprocess.run(['ansible-playbook','-i','localhost,',str(path)],env=env,cwd=root,
                            stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=140)
        server.shutdown()
        if proc.returncode:
            print(proc.stdout[-1800:])
            print([m for m,p in calls])
            raise SystemExit(proc.returncode)
        lines=(Path(tmp)/'agent.conf').read_text().splitlines()
        assert 'Server=192.0.2.20' in lines and 'ServerActive=192.0.2.20' in lines
        assert [p['host'] for m,p in calls if m=='host.create']==['missing-yes']
        assert 'missing-no' not in hosts
        assert [p['hostid'] for m,p in calls if m=='host.update']==[hosts[n]['hostid'] for n in
                ('move-no','move-yes','from-server','update-error','stale')]
        assert all(hosts[n]['proxyid']=='20' for n in ('move-no','move-yes','from-server','missing-yes'))
        assert [p['hostid'] for m,p in calls if m=='item.create']==['80']
        assert sum(m=='trigger.create' for m,p in calls)==1
        print('PASS: selected light, verified agent settings and 10 host cases including 3 expected errors')
        for name,flag,initial,status in cases: print(name,flag,initial,status)
if __name__=='__main__':main()
