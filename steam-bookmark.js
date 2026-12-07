(async()=>{
if(location.origin!=='https://store.steampowered.com'||!/^\/search\/?$/.test(location.pathname)){alert('请先打开 Steam 的开发商或发行商搜索页。');return;}
const filters=new URLSearchParams(location.search);
const options=['developer','publisher'].filter(k=>filters.get(k));
if(options.length!==1){alert('搜索链接需指定一家开发商或发行商。');return;}
const kind=options[0],company=filters.get(kind).trim(),ids=new Set(),games=[],failed=[];
const panel=document.createElement('div');
panel.setAttribute('role','status');
Object.assign(panel.style,{position:'fixed',top:'15px',right:'15px',padding:'14px',background:'#17304a',color:'white',zIndex:'2147483647'});
document.body.append(panel);
const pause=()=>new Promise(r=>setTimeout(r,650));
async function json(path,params){
const response=await fetch(path+'?'+new URLSearchParams(params),{credentials:'omit',signal:AbortSignal.timeout(15000)});
if(!response.ok)throw Error('Steam HTTP '+response.status);
return response.json();
}
try{
let end=false;
for(let start=0;start<500;start+=50){
await pause();
const page=await json('/search/results/',{[kind]:company,start,count:50,infinite:1,category1:998,ignore_preferences:1,l:'english'});
if(typeof page.results_html!=='string'||!Number.isFinite(Number(page.total_count)))throw Error('搜索响应不完整');
const rows=[...new DOMParser().parseFromString(page.results_html,'text/html').querySelectorAll('a.search_result_row[data-ds-appid]')];
for(const row of rows){const id=row.getAttribute('data-ds-appid');if(/^\d+$/.test(id))ids.add(id);}
if(!rows.length||start+50>=Number(page.total_count)){end=true;break;}
}
if(!ids.size)throw Error('Steam 没有返回候选游戏');
for(const id of ids){
panel.textContent='正在核验 '+(games.length+failed.length+1)+' / '+ids.size;
try{
await pause();
const packet=await json('/api/appdetails',{appids:id,cc:'CN',l:'english'});
const g=packet[id]?.data;
if(!g||g.type!=='game'||!g[kind+'s']?.some(s=>s.toLowerCase()===company.toLowerCase())||typeof g.release_date?.coming_soon!=='boolean')throw Error('资料无法核实');
const {name,type,developers,publishers,release_date,supported_languages,header_image,is_free}=g;
let localized=null;
try{await pause();localized=(await json('/api/appdetails',{appids:id,cc:'CN',l:'schinese'}))[id]?.data;}catch{}
const metrics={};
const price=localized?.price_overview||g.price_overview;
if(is_free)metrics.price=0;
else if(price?.currency==='CNY'&&Number.isInteger(price.final)&&price.final>=0)metrics.price=price.final/100;
for(const lang of ['all','schinese']){
 try{await pause();const q=(await json('/appreviews/'+id,{json:1,language:lang,purchase_type:'steam',num_per_page:1})).query_summary;
 if(Number.isInteger(q?.total_reviews)&&Number.isInteger(q?.total_positive)&&q.total_positive>=0&&q.total_positive<=q.total_reviews)metrics[lang]=[q.total_reviews,q.total_positive];}catch{}
}
games.push({id:Number(id),name,localized_name:localized?.name,type,developers,publishers,release_date,supported_languages,header_image:localized?.header_image||header_image,is_free,metrics,sampled_at:new Date().toISOString()});
}catch{failed.push(id);}
}
if(!games.length)throw Error('没有成功核实的游戏');
const url=URL.createObjectURL(new Blob([JSON.stringify({version:1,kind,company,games,failed,truncated:!end})],{type:'application/json'}));
const a=document.createElement('a');a.href=url;a.download='radar-steam-games.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),10000);
panel.textContent='已导出 '+games.length+' 款，未核验 '+failed.length+' 款。请回 Radar 导入。';
}catch(e){panel.textContent='采集未完成：'+e.message;}
setTimeout(()=>panel.remove(),18000);
})();
