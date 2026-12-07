(() => {
const form=document.getElementById('steam-import-confirm');
if(!form)return;
const status=document.getElementById('steam-import-status');
const list=document.getElementById('steam-import-results');
form.addEventListener('submit',async event=>{
  event.preventDefault();
  const button=form.querySelector('button');
  if(button.disabled)return;
  button.disabled=true;
  status.textContent='正在写入 Radar…';
  try{
    const result=await fetch(form.action,{method:'POST',body:new FormData(form),headers:{Accept:'application/json'}});
    const body=await result.json();
    status.textContent=body.message||'导入未完成，请稍后重试。';
    if(result.ok&&body.ok){
      list.replaceChildren();
      for(const game of body.games){
        const li=document.createElement('li'), link=document.createElement('a');
        link.href=game.href;
        link.textContent=game.name;
        li.append(link,game.added?' · 已新增':game.updated?' · 已补齐资料':' · 库中已有');
        list.append(li);
      }
      form.hidden=true;
    }
  }catch{
    status.textContent='未收到入库结果。请检查连接后重试，已有游戏会自动跳过。';
  }finally{button.disabled=false;}
});
})();

