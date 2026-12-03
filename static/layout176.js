/* The existing table cells remain interactive; no copied header or polling reload. */
(()=>{
 'use strict';
 const main=document.querySelector('main'),nav=document.getElementById('radar-navigation'),toggle=document.getElementById('radar-nav-toggle'),backdrop=document.getElementById('radar-nav-backdrop');
 if(!main)return;
 const narrow=matchMedia('(max-width:1000px)');
 function navOpen(open,restore=false){
  open=Boolean(open&&narrow.matches);document.body.classList.toggle('radar-nav-open',open);
  if(toggle){toggle.setAttribute('aria-expanded',String(open));toggle.setAttribute('aria-label',open?'关闭导航':'打开导航');}
  if(backdrop)backdrop.hidden=!open;
  if(nav)nav.inert=narrow.matches&&!open;
  if(open)nav?.querySelector('a.active, a')?.focus({preventScroll:true});else if(restore&&narrow.matches)toggle?.focus({preventScroll:true});
 }
 toggle?.addEventListener('click',()=>navOpen(!document.body.classList.contains('radar-nav-open'),true));
 backdrop?.addEventListener('click',()=>navOpen(false,true));
 document.addEventListener('keydown',e=>{if(e.key==='Escape'&&document.body.classList.contains('radar-nav-open'))navOpen(false,true);});
 nav?.addEventListener('click',e=>{if(e.target.closest('a'))navOpen(false);});
 narrow.addEventListener('change',()=>{navOpen(false);schedule();});navOpen(false);
 let entries=[],dirty=true,frame=0;
 const offsets=new WeakMap();
 function setY(row,y,type){y=Math.max(0,y);if(Math.abs((offsets.get(row)||0)-y)<.25)return;offsets.set(row,y);row.style.setProperty(type==='head'?'--radar-head-y':'--radar-group-y',`${y}px`);}
 function naturalTop(row){return row.getBoundingClientRect().top-(offsets.get(row)||0);}
 function scan(){
  entries=[];
  for(const table of main.querySelectorAll('table')){
   const head=table.tHead?.rows[0]||table.rows[0];
   if(!head||!Array.from(head.cells).some(c=>c.tagName==='TH'))continue;
   let wrap=table.parentElement;
   if(!wrap.classList.contains('scroll')&&!wrap.classList.contains('radar-table-wrap')){
    wrap=document.createElement('div');wrap.className='radar-table-wrap';table.before(wrap);wrap.append(table);
   }else wrap.classList.add('radar-table-wrap');
   head.classList.add('radar-sticky-head');if(!offsets.has(head))head.style.removeProperty('--radar-head-y');
   const groups=Array.from(table.querySelectorAll('tr.pot-age-divider'));groups.forEach(r=>{r.classList.add('radar-sticky-group');if(!offsets.has(r))r.style.removeProperty('--radar-group-y');});
   entries.push({table,head,groups,wrap});
  }
  dirty=false;
 }
 function update(){
  frame=0;if(dirty)scan();
  const pageHead=main.querySelector(':scope > header');
  const mobile=document.querySelector('.radar-mobile-bar');
  const top=Math.max(0,pageHead?.getBoundingClientRect().bottom||0,narrow.matches?(mobile?.getBoundingClientRect().bottom||0):0);
  document.documentElement.style.scrollPaddingTop=`${Math.ceil(top)+8}px`;
  for(const {table,head,groups,wrap} of entries){
   if(!table.isConnected||!table.getClientRects().length)continue;
   const bounds=table.getBoundingClientRect(),clip=wrap.getBoundingClientRect(),h=head.getBoundingClientRect().height,base=naturalTop(head);
   const line=Math.max(top,clip.top),bottom=Math.min(bounds.bottom,clip.bottom);
   const dy=Math.max(0,Math.min(line-base,bottom-base-h));
   setY(head,dy,'head');
   const groupLine=Math.max(line,base+dy+h);
   const positions=groups.map(r=>({r,top:naturalTop(r),height:r.getBoundingClientRect().height}));
   for(let i=0;i<positions.length;i++){
    const g=positions[i],end=positions[i+1]?.top??bottom;
    setY(g.r,Math.min(groupLine-g.top,end-g.top-g.height),'group');
   }
  }
 }
 function schedule(){if(!frame)frame=requestAnimationFrame(update);}
 // Re-scan after the radar's existing partial DOM replacement and new tables.
 new MutationObserver(records=>{if(records.some(r=>r.type==='childList'&&[...r.addedNodes,...r.removedNodes].some(n=>n.nodeType===1&&(n.matches?.('table,thead,tbody,tr,.scroll')||n.querySelector?.('table,thead,tbody,tr'))))){dirty=true;}schedule();}).observe(main,{childList:true,subtree:true});
 window.addEventListener('scroll',schedule,{passive:true,capture:true});window.addEventListener('resize',schedule,{passive:true});
 if(window.ResizeObserver)new ResizeObserver(schedule).observe(main);
 document.addEventListener('toggle',schedule,true);document.addEventListener('load',schedule,true);
 schedule();
})();
