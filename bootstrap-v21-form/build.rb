require 'psych'
require 'json'
root=File.dirname(__FILE__)
source='/private/tmp/server-bootstrap-forms/Server-Bootstrap-Forms-Only/forms/Server-Bootstrap-Stack-Driven-Editable-Review.yaml'
forms=Psych.safe_load(File.read(source), aliases:false)
get=->(n){Marshal.load(Marshal.dump(forms.find{|v|v['name']==n} || raise("missing #{n}")))}
groups=get.call('SRVB-REVIEW-Groups')
selected=groups['fields'].select{|f| %w[project_name lb_cardinality_valid server_groups bootstrap_request].include?(f['name'])}
selected.each{|f|f['output']=false}
base=selected.find{|f|f['name']=='bootstrap_request'}
e=base['expression']
e=e.sub("lb_type:stack==='haproxy'?'haproxy':'nginx'",'lb_type:stack')
e=e.sub("profile_type:stack==='haproxy'?'haproxy':(['nginx','openresty'].includes(stack)?'nginx':'shared')", "profile_type:stack==='haproxy'?'haproxy':(stack==='openresty'?'openresty':(stack==='nginx'?'nginx':'shared'))")
e=e.sub("if (group.stack_install!==false && stackOp[stack]) roles.push(stackOp[stack]);", "if (group.stack_install!==false && stackOp[stack]) roles.push(stackOp[stack]); if (stack==='other-stack' && group.do_app_server===true) roles.push('app_server');")
e=e.sub("target_servers.push({target_ip:ip,server_roles:perHost", "target_servers.push({target_ip:ip,stack:stack,server_roles:perHost")
e=e.sub("roles.push(stack==='haproxy'?'zabbix-config-for-haproxy':(['nginx','openresty'].includes(stack)?'zabbix-config-for-nginx':'zabbix-config-base'))", "roles.push(stack==='haproxy'?'zabbix-config-for-haproxy':(stack==='openresty'?'zabbix-config-for-openresty':(stack==='nginx'?'zabbix-config-for-nginx':'zabbix-config-base')))")
raise 'original generator pattern mismatch' unless e.include?('lb_type:stack,') && e.include?('stack:stack,server_roles:perHost')
base['expression']=e
array_form=get.call('SRVB-REVIEW-Arrays')
review_fields=array_form['fields'].select{|f|%w[review_valid target_servers ha_groups zabbix_profiles lvm_profiles].include?(f['name'])}
review_fields.each do |f|
 f['output']=false
 next if f['name']=='review_valid'
 f.delete('default')
 f['expression']="($(bootstrap_request)||{}).#{f['name']}||[]"
 f['runLocal']=true
end
original=[get.call('SRVB-SD-V3-Group-Item-ReviewCopy'),get.call('SRVB-SD-V3-Socket-Item-ReviewCopy'),get.call('SRVB-SD-V3-Nginx-URI-ReviewCopy'),get.call('SRVB-SD-V3-HAProxy-URI-ReviewCopy'),get.call('SRVB-SD-V3-Extend-Node-ReviewCopy'),get.call('SRVB-SD-V3-Lsyncd-Path-ReviewCopy'),get.call('SRVB-REVIEW-Target-Server'),get.call('SRVB-REVIEW-HA-Group'),get.call('SRVB-REVIEW-Zabbix-Profile'),get.call('SRVB-REVIEW-LVM-Profile')]
group=original[0]
group['fields'].reject!{|f|%w[do_ntp_update do_patch_management_agent do_splunk_universal_forwarder do_tenable_agent do_kasper_agent].include?(f['name'])}
group['fields'].find{|f|f['name']=='stack'}['values']=%w[haproxy nginx openresty minio kafka redis other-stack]
group['fields'].find{|f|f['name']=='lvm_profile_override'}['values']=%w[auto app-data haproxy-log]
%w[do_ad_realm_join do_update_sshconfig monitoring_enabled zabbix_register ha_pair keepalived_enabled lsyncd_enabled].each{|n|f=group['fields'].find{|v|v['name']==n}; f['default']=false; f.delete('evalDefault') if f}
group['fields'].find{|f|f['name']=='do_generate_hostname'}['dependencies']=[{'name'=>'group_operation','values'=>['extend']}]
group['fields'].insert(group['fields'].index{|f|f['name']=='do_generate_hostname'}, {'name'=>'do_app_server','type'=>'checkbox','label'=>'Install App Server','default'=>false,'dependencies'=>[{'name'=>'stack','values'=>['other-stack']}]})
group['fields'].find{|f|f['name']=='lvm_device'}['help']='Use a dedicated laboratory disk. Offline Plan does not inspect or change the disk.'
original.find{|f|f['name']=='SRVB-REVIEW-Target-Server'}['fields'].insert(1,{'name'=>'stack','type'=>'enum','label'=>'Stack','values'=>%w[nginx openresty haproxy redis minio kafka other-stack],'required'=>false})
original.find{|f|f['name']=='SRVB-REVIEW-HA-Group'}['fields'].find{|f|f['name']=='lb_type'}['values']=%w[nginx haproxy openresty]
original.find{|f|f['name']=='SRVB-REVIEW-Zabbix-Profile'}['fields'].find{|f|f['name']=='profile_type'}['values']=%w[nginx haproxy openresty shared]
converter=File.read(File.join(root,'convert.js')).split("\nif (typeof module").first
expr="(#{converter})($(project_name), $(target_servers), $(ha_groups), $(zabbix_profiles), $(lvm_profiles), $(ansible_user), $(privilege_mode), $(preflight), $(change_ticket), $(execution_mode), $(apply_ack), $(ssh_ack))"
fields=[{'name'=>'intro','type'=>'html','expression'=>%q{'<p>Build and review the four editable tables. Review all tables. Apply requires live preflight and explicit acknowledgement.</p>'},'output'=>false}]+selected
fields += [{'name'=>'ansible_user','type'=>'text','label'=>'SSH User','default'=>'root','required'=>true,'output'=>false},{'name'=>'privilege_mode','type'=>'enum','label'=>'Privilege Mode','values'=>%w[direct_root sudo],'default'=>'direct_root','required'=>true,'output'=>false},{'name'=>'preflight','type'=>'enum','label'=>'Preflight','values'=>%w[offline live],'default'=>'offline','required'=>true,'output'=>false},{'name'=>'change_ticket','type'=>'text','label'=>'Change Ticket','required'=>false,'output'=>false}]
fields += [{'name'=>'execution_mode','type'=>'enum','label'=>'Execution Mode','values'=>%w[plan apply],'default'=>'plan','required'=>true,'output'=>false},{'name'=>'apply_ack','type'=>'checkbox','label'=>'I explicitly acknowledge Apply','default'=>false,'output'=>false},{'name'=>'ssh_ack','type'=>'checkbox','label'=>'I acknowledge SSH configuration changes','default'=>false,'output'=>false}]
fields += review_fields
fields << {'name'=>'request_v2','type'=>'local_out','label'=>'Request V2','expression'=>expr,'output'=>true,'runLocal'=>true,'hide'=>true,'ignoreIncomplete'=>true}
fields << {'name'=>'request_ready','type'=>'expression','label'=>'Request Ready','expression'=>'!!$(request_v2)','runLocal'=>true,'hide'=>true,'output'=>false}
fields << {'name'=>'confirm_review','type'=>'checkbox','label'=>'I reviewed the generated request','default'=>false,'output'=>false,'validIf'=>{'field'=>'request_ready','description'=>'The final request must be valid. Check the table values and required assignments.'}}
form={'name'=>'Server Bootstrap V2.1 - Editable Lab Plan','type'=>'awx','template'=>'Server Bootstrap V2.1 Offline Plan Lab','runner'=>'AWX Local Lab','description'=>'Stack-driven form with editable review tables and Request V2 output.','roles'=>['admin'],'fields'=>fields}
# Rename all subforms so this file cannot conflict with the original package.
renames=original.to_h{|f|[f['name'],f['name']+'-V21Lab']}
([form]+original).each do |f|
 f['name']=renames.fetch(f['name'],f['name'])
 (f['fields']||[]).each{|field| field['subform']=renames.fetch(field['subform'],field['subform']) if field['subform']}
end
out=File.join(root,'Server-Bootstrap-V2.1-Editable-Lab.yaml')
File.write(out,Psych.dump([form]+original, line_width:-1))
puts out
