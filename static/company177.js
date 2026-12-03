/* Refresh company catalog fragments only after a new successful/partial queue result. */
(()=>{
 if(!document.querySelector('[data-company-sync]'))return;
 let seen=null, pending=false, busy=false, timer=null;
 const previous=new WeakMap();
 for(const e of document.querySelectorAll('[data-company-sync]'))previous.set(e,e.innerHTML);
 const status=()=>document.getElementById('company-sync177');
 function schedule(){if(timer!==null)return;timer=setTimeout(()=>{timer=null;update()},150)}
 async function update(){
  if(!pending||busy||document.hidden)return;
  if(document.activeElement?.closest('[data-company-sync]')){scheduleLater();return}
  pending=false;busy=true;
  try{
   const r=await fetch(location.href,{cache:'no-store'});if(!r.ok)throw Error('目录读取失败');
   const doc=new DOMParser().parseFromString(await r.text(),'text/html');
   const pairs=[...document.querySelectorAll('[data-company-sync]')].map(old=>[old,doc.getElementById(old.id)]);
   if(pairs.some(([,fresh])=>!fresh))throw Error('目录结构不匹配');
   if(document.activeElement?.closest('[data-company-sync]')){pending=true;scheduleLater();return}
   for(const [old,fresh] of pairs){
    // The sticky-table code adds transient classes/wrappers, so compare server fragments via a stored signature.
    const html=fresh.innerHTML;if(previous.get(old)===html)continue;
    const offsets=[...old.querySelectorAll('.scroll,.radar-table-wrap')].map(e=>e.scrollLeft);
    old.replaceChildren(...fresh.childNodes);previous.set(old,html);
    [...old.querySelectorAll('.scroll,.radar-table-wrap')].forEach((e,i)=>e.scrollLeft=offsets[i]||0);
   }
   if(status())status().textContent='已同步最新采集结果（当前筛选保持不变）。';
  }catch(e){if(status())status().textContent='自动同步暂未成功，可手动刷新页面。';pending=true;scheduleLater()}
  finally{busy=false;if(pending&&!timer)schedule()}
 }
 function scheduleLater(){if(timer===null)timer=setTimeout(()=>{timer=null;update()},2500)}
 document.addEventListener('radar:queue-status',e=>{
  const recent=e.detail.recent||[];
  const key=JSON.stringify(recent.filter(j=>['complete','partial','stopped','failed'].includes(j.state)).map(j=>[j.id,j.state,j.finished]));
  if(key!==seen){seen=key;pending=true;schedule()}
 });
 document.addEventListener('visibilitychange',()=>{if(!document.hidden&&pending)schedule()});
})();
