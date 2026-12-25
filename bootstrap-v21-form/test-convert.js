const assert = require('node:assert/strict');
const convert = require('./convert.js');
const servers = [
 {target_ip:'192.0.2.11',server_roles:['lvm'],server_description:'lab1',user_defined_hostname:'lab1'},
 {target_ip:'192.0.2.12',server_roles:['lvm'],server_description:'lab2',user_defined_hostname:'lab2'}];
const volumes=[{profile_name:'lab-storage',target_ips:['192.0.2.11','192.0.2.12'],disk:'/dev/sdf',vg_name:'vg_lab',lv_name:'lv_data',lv_size:'100%FREE',fs_type:'ext4',mount_point:'/data'}];
const result=convert('storage-lab',servers,[],[],volumes,'root','direct_root','offline','');
assert.equal(result.targets.length,2);
assert.equal(result.storage_plans.length,2);
assert.equal(result.request.execution_mode,'plan');
assert.equal(result.security.apply_acknowledgement,false);
assert.throws(()=>convert('lab',[servers[0],servers[0]],[],[],[], 'root','direct_root','offline',''), /Duplicate/);
assert.throws(()=>convert('lab',servers,[],[],[], 'root','direct_root','offline',''), /Missing storage/);
require('fs').writeFileSync(__dirname+'/test-request.json',JSON.stringify(result));
console.log('mapping checks passed');
const haServers=['192.0.2.21','192.0.2.22'].map((ip,i)=>({target_ip:ip,stack:'openresty',server_roles:['install-openresty','zabbix-config-for-openresty'],server_description:'web'+i,user_defined_hostname:'web0'+(i+1)}));
const ha=[{group_name:'web-ha',lb_type:'openresty',master_ip:'192.0.2.21',backup_ip:'192.0.2.22',keepalived_enabled:true,keepalived_vip:'192.0.2.100',keepalived_vrid:51,keepalived_check_ports:[443],lsyncd_enabled:true,lsyncd_custom_paths:['/etc/nginx/']}];
const mon=[{profile_name:'web-monitor',profile_type:'openresty',target_ips:['192.0.2.21','192.0.2.22'],zabbix_add:'no',zabbix_port:10053,socket_scripts:[],nginx_uri_mon_raw:'[]'}];
const web=convert('web-lab',haServers,ha,mon,[],'root','direct_root','offline','');
assert.equal(web.topology.ha_groups[0].service,'openresty');
assert.equal(web.targets[1].topology.ha_role,'backup');
assert.equal(web.profiles.monitoring[0].type,'openresty');
assert.throws(()=>convert('lab',servers,[],[],volumes,'root','direct_root','offline','','apply',true,false), /live preflight/);
require('fs').writeFileSync(__dirname+'/test-web-request.json',JSON.stringify(web));
console.log('HA and monitoring mapping checks passed');
