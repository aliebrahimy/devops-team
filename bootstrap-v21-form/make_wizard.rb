require 'psych'
path='ansibleforms-lab/bootstrap-v21-form/Server-Bootstrap-V2.1-Editable-Lab.yaml'
a=Psych.safe_load(File.read(path), aliases:false)
main=a[0]
fields=main.delete('fields')
# topological input and hidden computed request
names=%w[intro project_name lb_cardinality_valid server_groups bootstrap_request ansible_user privilege_mode preflight change_ticket]
top=fields.select{|f|names.include?(f['name'])}
review=fields.reject{|f|names.include?(f['name'])}
# expressions in review read current topology namespace
review.each do |f|
  %w[expression default].each do |k|
    v=f[k]
    next unless v.is_a?(String)
    v=v.gsub('$(project_name)','$(__parent__.topology.project_name)')
      .gsub('$(ansible_user)','$(__parent__.topology.ansible_user)')
      .gsub('$(privilege_mode)','$(__parent__.topology.privilege_mode)')
      .gsub('$(preflight)','$(__parent__.topology.preflight)')
      .gsub('$(change_ticket)','$(__parent__.topology.change_ticket)')
      .gsub('$(bootstrap_request)','$(__parent__.topology.bootstrap_request)')
    f[k]=v
  end
end
groups={'name'=>'SRVB-V21-Topology','type'=>'subform','description'=>'Project, server groups and connection policy.','fields'=>top}
rev={'name'=>'SRVB-V21-Review','type'=>'subform','description'=>'Review and edit generated AWX arrays. Return to topology to change the source groups.','fields'=>review}
main['type']='awx'; main['description']='Server Bootstrap V2.1 wizard. Topology is recalculated when revisited; review edits are preserved while generated arrays are unchanged.'
main['wizard']=[{'subform'=>groups['name'],'name'=>'topology','title'=>'Topology and policy'},{'subform'=>rev['name'],'name'=>'review','title'=>'Review and edit AWX request'}]
main.delete('fields')
a=[main]+a[1..]+[groups,rev]
File.write(path,Psych.dump(a,line_width:-1))
