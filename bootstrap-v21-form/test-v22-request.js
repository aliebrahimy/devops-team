const fs=require('fs'); const p=JSON.parse(fs.readFileSync('ansibleforms-lab/bootstrap-v21-form/real-multivg-request.json'));
if(p.api_version!=='2.0') throw Error('api');
if(!p.targets?.length || !p.storage_profiles?.length || !p.storage_plans?.length) throw Error('missing');
console.log('request-v22-shape-ok');
