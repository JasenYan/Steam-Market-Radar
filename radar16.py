"""V1.6 extensions. SQLite migrations are additive; no external dependencies."""
import math, statistics, datetime as dt, re, json, time, io, threading, traceback
from urllib.parse import urlsplit, urljoin, parse_qs
from collections import defaultdict
import potential20 as model
from release_sort178 import release_order
import potential22 as watchmodel
import launch_awards
from radar_anomalies import daily_anomalies, watch_signals

PRESETS=[('today_new','今日新品发现','all',120,None,None,None,1),('future','未来7天新品发现','followers',1440,None,None,None,1),('due','到期未发售复核','details',360,None,None,None,1),('released','高热度在线更新','players',30,1000,None,None,0),('released','中热度在线更新','players',120,100,999,None,0),('released','低热度在线更新','players',360,0,99,None,0),('recent7','最近7天新品动态刷新','all',360,None,None,None,1),('recent30','最近8–30天新品动态刷新','all',1440,None,None,None,0),('upcoming','即将发售关注更新','followers',1440,None,None,None,1),('missing_followers','关注数缺失补采','followers',1440,None,None,None,0),('watch','竞品动态刷新','all',120,None,None,None,0),('potential_daily','每日潜力游戏评估','all',1440,None,None,'23:30',1),('potential_weekly','每周潜力游戏复核','all',10080,None,None,'09:00',1)]
EVAL_LOCK=threading.RLock()
WEIGHTS=model.WEIGHTS
LABELS={'reviews_growth':'评价增长','online':'即时及峰值在线','average':'24h平均在线','quality':'玩家口碑','scale':'评价规模','persistence':'同时段在线趋势','followers_growth':'关注增长（旧版）'}

def install(ns):
 globals().update({k:ns[k] for k in ('app','db','effective_snapshot','now','today','chosen_time','local_day','display_time','zone_label','status','start','rows','filtered','stop_event','auto_hold','lock','get','js','reason','details','check_stop','Stopped','BeautifulSoup','requests','request','redirect','url_for','render_template','jsonify','send_file','Workbook','release_time')})
 ns.update({k:globals()[k] for k in ('fetch_followers','remember_retry','clear_retry','company_ids','company_logo','refresh_company','potential_page')})
 with db() as c:
  c.executescript('''CREATE TABLE IF NOT EXISTS developer_registry(name TEXT PRIMARY KEY,link TEXT,aid INTEGER,verified TEXT); CREATE TABLE IF NOT EXISTS company_icons(kind TEXT,name TEXT,logo TEXT,homepage TEXT,PRIMARY KEY(kind,name)); CREATE TABLE IF NOT EXISTS retry16(id INTEGER,mode TEXT,metric TEXT,ts TEXT,PRIMARY KEY(id,metric)); CREATE TABLE IF NOT EXISTS potential_runs(period TEXT,day TEXT,zone TEXT,created TEXT,config TEXT,PRIMARY KEY(period,day,zone)); CREATE TABLE IF NOT EXISTS potential_revisions(day TEXT,zone TEXT,created TEXT,config TEXT,payload TEXT,revision INTEGER PRIMARY KEY AUTOINCREMENT); CREATE TABLE IF NOT EXISTS potential_records(period TEXT,day TEXT,zone TEXT,id INTEGER,payload TEXT,PRIMARY KEY(period,day,zone,id));''')
  c.executescript("""CREATE TABLE IF NOT EXISTS potential_input_revision (id INTEGER PRIMARY KEY CHECK(id=1), rev INTEGER NOT NULL);
  INSERT OR IGNORE INTO potential_input_revision VALUES (1,0);
  CREATE TRIGGER IF NOT EXISTS pot_rev_snap_insert AFTER INSERT ON snapshots WHEN EXISTS (SELECT 1 FROM games WHERE id=NEW.id AND upcoming=0) BEGIN UPDATE potential_input_revision SET rev=rev+1 WHERE id=1; END;
  CREATE TRIGGER IF NOT EXISTS pot_rev_snap_update AFTER UPDATE ON snapshots WHEN EXISTS (SELECT 1 FROM games WHERE id=NEW.id AND upcoming=0) AND (OLD.reviews IS NOT NEW.reviews OR OLD.positive IS NOT NEW.positive OR OLD.cnreviews IS NOT NEW.cnreviews OR OLD.cnpositive IS NOT NEW.cnpositive OR OLD.players IS NOT NEW.players OR OLD.followers IS NOT NEW.followers) BEGIN UPDATE potential_input_revision SET rev=rev+1 WHERE id=1; END;
  CREATE TRIGGER IF NOT EXISTS pot_rev_game_insert AFTER INSERT ON games WHEN NEW.upcoming=0 BEGIN UPDATE potential_input_revision SET rev=rev+1 WHERE id=1; END;
  CREATE TRIGGER IF NOT EXISTS pot_rev_game_update AFTER UPDATE ON games WHEN (OLD.upcoming=0 OR NEW.upcoming=0) AND (OLD.released IS NOT NEW.released OR OLD.upcoming IS NOT NEW.upcoming OR OLD.name IS NOT NEW.name OR OLD.cover IS NOT NEW.cover OR OLD.cn IS NOT NEW.cn OR OLD.free IS NOT NEW.free OR OLD.early IS NOT NEW.early OR OLD.genres IS NOT NEW.genres) BEGIN UPDATE potential_input_revision SET rev=rev+1 WHERE id=1; END;
  """)
  launch_awards.prepare(c, award_release_day)
  if not c.execute("SELECT 1 FROM settings WHERE key='presets16'").fetchone():
   for scope,name,metric,minutes,lo,hi,at,enabled in PRESETS:
    if not c.execute('SELECT 1 FROM rules WHERE name=?',(name,)).fetchone():c.execute('INSERT INTO rules(name,scope,metric,minutes,min_players,max_players,pages,workers,enabled,at_time,last_run) VALUES (?,?,?,?,?,?,?,6,?,?,?)',(name,scope,metric,minutes,lo,hi,15 if scope=='future' else 5,enabled,at,now() if not at else None))
   c.execute("INSERT INTO settings VALUES ('presets16','1')")
  if not c.execute("SELECT 1 FROM settings WHERE key='workers164'").fetchone():
   c.execute('UPDATE rules SET workers=6')
   c.execute("INSERT INTO settings VALUES ('workers164','1')")
  if not c.execute("SELECT 1 FROM settings WHERE key='discovery165'").fetchone():
   # Old last_run values cannot prove a discovery occurred. Run enabled discovery once after migration.
   c.execute("UPDATE rules SET last_run=NULL WHERE scope IN ('today_new','new','due') AND enabled=1")
   c.execute("INSERT INTO settings VALUES ('discovery165','1')")
  if not c.execute("SELECT 1 FROM settings WHERE key='focus166'").fetchone():
   retired=('今日新品发现','未来7天新品发现','到期未发售复核','最近7天新品动态刷新','即将发售关注更新')
   c.execute('UPDATE rules SET enabled=0 WHERE name IN ('+','.join('?'*len(retired))+')',retired)
   focused=[('今日｜新增游戏发现','today_new','all',60,10,None),('今日｜在线人数刷新','today_players','players',30,1,None),('今日｜评价及关注刷新','today_metrics','reviews_followers',180,1,None),('次日｜预计发售发现','tomorrow','followers',360,30,None),('未发售｜日期状态与关注复核','upcoming_daily','followers',1440,1,'04:00'),('近7日｜非今日在线追踪','recent7_players','players',180,1,None),('近7日｜非今日评价及关注','recent7_players','reviews_followers',720,1,None)]
   for name,scope,metric,minutes,pages,at in focused:
    if not c.execute('SELECT 1 FROM rules WHERE name=?',(name,)).fetchone():
     c.execute('INSERT INTO rules(name,scope,metric,minutes,pages,workers,enabled,at_time,last_run) VALUES (?,?,?,?,?,6,1,?,NULL)',(name,scope,metric,minutes,pages,at))
   c.execute("INSERT OR REPLACE INTO settings VALUES ('auto','0')")
   c.execute("INSERT INTO settings VALUES ('focus166','1')")
  if not c.execute("SELECT 1 FROM settings WHERE key='discovery168'").fetchone():
   c.execute("UPDATE rules SET last_run=NULL WHERE scope='today_new' AND enabled=1")
   c.execute("INSERT INTO settings VALUES ('discovery168','1')")
  if not c.execute("SELECT 1 FROM settings WHERE key='discovery167'").fetchone():
   c.execute("UPDATE rules SET last_run=NULL WHERE scope='today_new' AND enabled=1")
   c.execute("INSERT INTO settings VALUES ('discovery167','1')")
 app.jinja_env.globals['launch_awards']=game_launch_awards
 app.jinja_env.globals['launch_award_timeline']=game_launch_timeline
 app.add_url_rule('/retry16',view_func=retry_run,methods=['POST']); app.add_url_rule('/followers16',view_func=followers_run,methods=['POST']);app.add_url_rule('/developers/add',view_func=add_developer,methods=['POST']);app.add_url_rule('/developer/refresh',view_func=lambda:refresh_company('developer'),methods=['POST']);app.add_url_rule('/developer/collect',view_func=developer_collect,methods=['POST']);app.add_url_rule('/potential/run',view_func=potential_run,methods=['POST']);app.add_url_rule('/potential/status',view_func=potential_status);app.add_url_rule('/potential/config',view_func=potential_config,methods=['POST']);app.add_url_rule('/potential/export',view_func=potential_export);app.add_url_rule('/rules16/<int:rid>',view_func=rule_run,methods=['POST']);app.add_url_rule('/rules16/<int:rid>/edit',view_func=rule_edit,methods=['POST'])

def follower_count(html):
 soup=BeautifulSoup(html,'html.parser');text=soup.get_text(' ',strip=True)
 # Public game group membership, not general online/in-game statistics.
 for pat in (r'(?<![\d,])([\d,]+)\s+(?:GROUP\s+)?(?:MEMBERS|FOLLOWERS)\b',r'\b(?:GROUP MEMBERS|FOLLOWERS)\s*[:：]\s*([\d,]+)'):
  m=re.search(pat,text,re.I)
  if m:return int(m.group(1).replace(',',''))
 return None

def fetch_followers(aid):
 r=get(f'https://steamcommunity.com/games/{aid}/members',l='english')
 if urlsplit(r.url).netloc!='steamcommunity.com':return None
 return follower_count(r.text)

def remember_retry(aid,mode,metric):
 with db() as c:c.execute('INSERT OR REPLACE INTO retry16 VALUES (?,?,?,?)',(aid,mode,metric,now()))
def clear_retry(aid,metric):
 with db() as c:c.execute('DELETE FROM retry16 WHERE id=? AND (metric=? OR ?="all")',(aid,metric,metric))
def retry_run():
 with db() as c:r=c.execute('SELECT * FROM retry16 ORDER BY ts').fetchall()
 if not r:return '暂无失败补采记录',400
 # Full mode ensures unknown games can be recovered; use original scope-neutral IDs.
 if not start(1,'full',6,selected=sorted({x['id'] for x in r}),metric='all'):return '任务运行中',409
 return redirect('/?view=settings')
def followers_run():
 ids=[g['id'] for g in rows() if not request.form.get('missing') or g['followers'] is None]
 if not start(1,'dynamic',6,selected=ids,metric='followers'):return '任务运行中',409
 return redirect('/?view=settings')

def company_ids(name,kind):
 ids=[]; seen=set();offset=0;pages=set()
 while offset<50000:
  check_stop(); status['message']=f'扫描{kind} {name} · {len(ids)}款'
  j=js('https://store.steampowered.com/search/results/',**{kind:name},start=offset,count=50,infinite=1,category1=998,cc='CN',l='english',ignore_preferences=1)
  if 'results_html' not in j:raise ValueError('搜索缺少结果字段')
  links=BeautifulSoup(j['results_html'],'html.parser').select('a.search_result_row')
  if not links:return ids
  sig=tuple(x.get('data-ds-appid','') for x in links)
  if sig in pages:raise ValueError('分页重复，无法确认全量')
  pages.add(sig)
  for a in sig:
   if a.isdigit() and int(a) not in seen:seen.add(int(a));ids.append(int(a))
  offset+=len(links)
  if j.get('total_count') is not None and offset>=int(j['total_count']):return ids
 raise ValueError('达到扫描安全上限')

def company_logo(kind,name):
 with db() as c:r=c.execute('SELECT * FROM company_icons WHERE kind=? AND name=?',(kind,name)).fetchone()
 return dict(r) if r else None

def capture_icon(kind,name,aid):
 page=BeautifulSoup(get(f'https://store.steampowered.com/app/{aid}/',l='english').text,'html.parser')
 for a in page.select('#developers a, #publishers a, .dev_row a'):
  if a.get_text(strip=True).casefold()!=name.casefold():continue
  link=urljoin('https://store.steampowered.com',a.get('href',''));u=urlsplit(link)
  if u.scheme!='https' or u.netloc!='store.steampowered.com' or not u.path.startswith(('/developer/','/publisher/','/curator/','/dev/','/pub/')):continue
  r=get(link,l='english'); soup=BeautifulSoup(r.text,'html.parser')
  for img in soup.select('.curator_avatar img, .curator_avatar_image img, img.curator_avatar, .creator_homepage_avatar img, .pageheader .avatar img, .group_avatar img'):
   src=img.get('src') or img.get('data-src') or '';src=urljoin(r.url,src); host=urlsplit(src).hostname or ''
   if urlsplit(src).scheme=='https' and (host.endswith('.steamstatic.com') or host.endswith('.akamaihd.net') or host.endswith('.steamusercontent.com') or host.endswith('.steamcdn-a.akamaihd.net')):
    with db() as c:c.execute('INSERT OR REPLACE INTO company_icons VALUES (?,?,?,?)',(kind,name,src,link))
    return
  with db() as c:c.execute('INSERT OR IGNORE INTO company_icons VALUES (?,?,?,?)',(kind,name,None,link))
  return

def refresh_company(kind):
 name=request.form.get('name','');field=kind+'s';table=kind+'_registry'
 if status['running']:return '请先停止采集',409
 stop_event.clear()
 with db() as c:reg=c.execute(f'SELECT * FROM {table} WHERE name=?',(name,)).fetchone()
 games=[g for g in rows() if name in (g[field] or '').split(' | ')];aid=reg['aid'] if reg else (games[0]['id'] if games else None)
 if not aid:return '没有可验证的关联游戏',400
 try:
  data=js('https://store.steampowered.com/api/appdetails',appids=aid,cc='CN',l='english').get(str(aid),{}).get('data',{});names=data.get(field,[]);new=name if name in names else names[0] if len(names)==1 else None
  if not new:raise ValueError('无法唯一确认名称')
  details(aid)
  with db() as c:c.execute(f'INSERT OR REPLACE INTO {table} VALUES (?,?,?,?)',(new,f'https://store.steampowered.com/app/{aid}/',aid,now()))
  try:capture_icon(kind,new,aid)
  except Exception as ex:print('头像获取失败:',reason(ex))
  return redirect(url_for(kind+'_page',name=new))
 except Exception as ex:return render_template('publisher_error.html',error=reason(ex)),400

def add_developer():
 if status['running']:return '请先停止采集',409
 stop_event.clear();link=request.form.get('link','');choice=request.form.get('name','').strip();u=urlsplit(link);m=re.match(r'/app/(\d+)(?:/|$)',u.path)
 if u.scheme!='https' or u.netloc!='store.steampowered.com' or not m:return '请输入开发商旗下 Steam 游戏官方链接',400
 aid=int(m.group(1))
 try:
  names=js('https://store.steampowered.com/api/appdetails',appids=aid,cc='CN',l='english').get(str(aid),{}).get('data',{}).get('developers',[])
  if choice not in names and (choice or len(names)!=1):raise ValueError('请选择准确开发商名称：'+' / '.join(names))
  name=choice or names[0]
  with db() as c:c.execute('INSERT OR REPLACE INTO developer_registry VALUES (?,?,?,?)',(name,link,aid,now()))
  try:capture_icon('developer',name,aid)
  except Exception:pass
  return redirect(url_for('developer_page',name=name))
 except Exception as e:return render_template('publisher_error.html',error=reason(e)),400

def developer_collect():
 name=request.form.get('name','')
 with db() as c:reg=c.execute('SELECT 1 FROM developer_registry WHERE name=?',(name,)).fetchone()
 if not reg and not any(name in (g['developers'] or '').split(' | ') for g in rows()):return '未知开发商',404
 if not start(1,'full',6,developer=name,scope='developer',metric='details' if request.form.get('metric')=='details' else 'all'):return '任务运行中',409
 return redirect(url_for('developer_page',name=name))

MAX_RELEASE_DAYS=7
MIN_WEIGHT=50
ALGORITHM='2.3'

def config():
 with db() as c:r=c.execute("SELECT value FROM settings WHERE key='potential_config'").fetchone()
 cfg=dict(threshold=75,min_reviews=10,min_days=2,max_age=MAX_RELEASE_DAYS)
 if r:cfg.update(json.loads(r[0]))
 cfg['max_age']=MAX_RELEASE_DAYS;cfg['threshold']=max(70,cfg['threshold'])
 return cfg
def potential_config():
 f=request.form;cfg={k:max(lo,min(hi,f.get(k,default,type=int))) for k,default,lo,hi in [('threshold',75,70,95),('min_reviews',10,1,1000),('min_days',2,1,7),('max_age',7,7,7)]}
 with db() as c:c.execute("INSERT OR REPLACE INTO settings VALUES ('potential_config',?)",(json.dumps(cfg),))
 return redirect('/?view=potential')
def wilson(p,n):
 if not n or p is None or not 0<=p<=n:return None
 z=1.96;v=p/n;return 100*(v+z*z/(2*n)-z*math.sqrt(v*(1-v)/n+z*z/(4*n*n)))/(1+z*z/n)
def percentile(x,values):
 if x is None or len(values)<5:return None
 return 100*(sum(y<x for y in values)+0.5*sum(y==x for y in values))/len(values)
def age_bin(n):return 1 if n<=1 else 6
def award_release_day(released, utc, zone):
 if utc is None:return released
 return chosen_time(dt.datetime.fromtimestamp(utc,dt.timezone.utc).isoformat(),zone).date().isoformat()

def game_launch_timeline(game):
 zone=zone_key()
 released=award_release_day(game.get('released'),game.get('release_utc'),zone)
 with db() as c:return launch_awards.timeline(c,game['id'],zone,released,today())

def game_launch_awards(appid):
 with db() as c:return launch_awards.for_game(c,appid,zone_key())

def within_window(age):return isinstance(age,int) and 0<=age<MAX_RELEASE_DAYS
def zone_key():return 'America/New_York' if '东部' in zone_label() else 'Asia/Shanghai'
def day_boundary(day):
 # Stored naive timestamps in Beijing time, compare in chosen local calendar using local_day.
 return dt.date.fromisoformat(day)
def evaluate_daily(day,force=False):
 with EVAL_LOCK:return _evaluate_daily(day,force)
def matched_online(current, previous, anchor):
 # Compare four-hour buckets relative to the same rolling 24-hour cutoff.
 # At least two distinct matched buckets; isolated snapshots cannot prove a decline.
 def buckets(data, shift):
  out=defaultdict(list)
  for x in data:
   if x['players'] is not None:
    hours=(anchor-x['_time']).total_seconds()/3600-shift
    if 0<=hours<24:out[int(hours//4)].append(x['players'])
  return {k:statistics.median(v) for k,v in out.items()}
 a,b=buckets(current,0),buckets(previous,24)
 shared=[k for k in a.keys()&b.keys() if b[k]>=10]
 if len(shared)<2:return None,len(shared)
 return statistics.median(a[k]/b[k] for k in shared),len(shared)

def promotion_note(m):
 if m['state'] not in ('潜力','观察','未入选'):return None
 peak=m.get('launch_peak') or 0
 reviews=m.get('launch_reviews') or 0
 rank=m.get('launch_rank')
 stable=m.get('stable_days') or 0
 signals=[f"{LABELS[key]} {score:.0f} 分" for key,score in m['parts'].items()
          if score is not None and score>=70]
 if reviews>=100:signals.insert(0,f'首发评价 {reviews} 条')
 if m.get('avg_players') is not None and m['avg_players']>=80:
  signals.insert(0,f"24 小时均在线 {m['avg_players']:g} 人")
 if m.get('players') is not None and m['players']>=200:
  signals.insert(0,f"最近在线 {m['players']} 人")
 if not signals and (m.get('score') or 0)<60:return None
 if not signals:signals.append(f"市场参考分 {m['score']:g}")
 blockers=[]
 if ('异常' in m['stage'] or '回落' in m['stage']) and '待在线验证' not in m['stage']:
  blockers.append(m['stage'])
 if not m.get('fresh_online'):blockers.append('缺少近期有效在线采样')
 if m.get('release_hours',999)<72:
  routes=[]
  if peak<500:routes.append(f'首发采样峰值 {peak} / 500 人' if m.get('launch_peak') is not None else '缺少首发峰值采样')
  elif not m.get('launch_online_confirmed') and reviews<20:routes.append('首发峰值尚缺重复采样或至少 20 条评价佐证')
  if peak<200:routes.append('同组晋级还需要首发峰值至少 200 人')
  if reviews<20:routes.append(f'同组晋级所需首发评价 {reviews} / 20 条')
  if rank is None:routes.append('同组百分位暂不可用')
  elif rank<90:routes.append(f'首发同组百分位 {rank:.0f} / 90')
  if routes:blockers.append('首发通道：'+'；'.join(routes))
 else:blockers.append('首发晋级观察窗已结束')
 if stable<3:blockers.append(f'持续通道：有效达标周期 {stable} / 3，每周期 24 小时')
 if m.get('avg_players') is None and (m.get('coverage') or 0)<75:
  blockers.append(f"24 小时在线采样覆盖 {m.get('coverage') or 0:g}%，低于 75%")
 return dict(signals=signals[:3],blockers=blockers)

def transition(m,prev,cfg):
 return watchmodel.classify(m,prev,cfg)

def _evaluate_daily(day,force=False):
 cfg=config();zone=zone_key();target=day_boundary(day);metrics=[];live=day==today()
 # Stored timestamps are Beijing wall time, converted to aware selected-zone instants.
 anchor=chosen_time(now()).astimezone(dt.timezone.utc)
 if not live:
  # Find the exact UTC instant at the selected-zone end of the historical date.
  naive=dt.datetime.combine(target,dt.time(23,59,59)); guess=naive.replace(tzinfo=dt.timezone.utc)
  for _ in range(3):
   wall=chosen_time(guess.isoformat()).replace(tzinfo=None);guess+=naive-wall
  anchor=guess
 with db() as c:
  existing=c.execute('SELECT * FROM potential_runs WHERE period=? AND day=? AND zone=?',('daily',day,zone)).fetchone()
  input_rev=c.execute('SELECT rev FROM potential_input_revision WHERE id=1').fetchone()[0]
  stored_cfg=dict(cfg,_algorithm=ALGORITHM,_effective_revision=1786,_input_rev=input_rev,_hour=anchor.strftime('%Y-%m-%dT%H') if live else None)
  if existing:
   if not live:return False
   if not force and json.loads(existing['config'])==stored_cfg:return False
  begin=(target-dt.timedelta(days=6)).isoformat()
  games=[dict(g) for g in c.execute('SELECT * FROM games WHERE upcoming=0 AND released BETWEEN ? AND ?',(begin,day))]
  hist=defaultdict(list)
  # Only read candidate games and the snapshots needed for 7-day comparison.
  cutoff=(anchor-dt.timedelta(days=9)).astimezone(dt.timezone(dt.timedelta(hours=8))).replace(tzinfo=None).isoformat(timespec='seconds')
  for r in c.execute('SELECT s.* FROM snapshots s JOIN games g ON g.id=s.id WHERE g.upcoming=0 AND g.released BETWEEN ? AND ? AND s.ts>=? AND local_day(s.ts)<=? ORDER BY s.ts',(begin,day,cutoff,day)):
   x=dict(r);x['_time']=chosen_time(x['ts']).astimezone(dt.timezone.utc)
   if x['_time']<=anchor:hist[x['id']].append(x)
  previous_day=(target-dt.timedelta(days=1)).isoformat()
  prev={r['id']:decorate_potential(json.loads(r['payload'])) for r in c.execute("SELECT id,payload FROM potential_records WHERE period='daily' AND zone=? AND day=?",(zone,previous_day))}
 for g in games:
  try:age=(target-dt.date.fromisoformat(g['released'])).days
  except (TypeError,ValueError):continue
  if not within_window(age):continue
  h=hist[g['id']]
  if not live and not h:continue
  def valid_field(x,field):return x[field] is not None and (field!='reviews' or x['positive'] is not None)
  def last(field,data):return next((x for x in reversed(data) if valid_field(x,field)),None)
  recent=[x for x in h if x['_time']>anchor-dt.timedelta(hours=48)]
  curr=[x for x in recent if x['_time']>anchor-dt.timedelta(hours=24)]
  prior=[x for x in recent if x['_time']<=anchor-dt.timedelta(hours=24)]
  def growth(field,days,offset=0):
   a=last(field,[x for x in h if x['_time']<=anchor-dt.timedelta(days=offset)])
   if not a:return None
   # Compare endpoints roughly 24h (or 7 days) apart, not midnight vs evening.
   target_time=a['_time']-dt.timedelta(days=days)
   candidates=[x for x in h if valid_field(x,field) and abs((x['_time']-target_time).total_seconds())<=4*3600 and x['_time']<a['_time']]
   if not candidates or (anchor-dt.timedelta(days=offset)-a['_time']).total_seconds()>24*3600:return None
   b=min(candidates,key=lambda x:abs((x['_time']-target_time).total_seconds()))
   if field=='reviews' and days==1:
    v=model.rate_growth(a[field],b[field],(a['_time']-b['_time']).total_seconds()/3600);return round(v,1) if v is not None else None
   return a[field]-b[field]
  # Use latest valid observations per metric, not the last (possibly sparse) row.
  # Keep 48h scoring freshness; older review/follower values remain visible, not scored.
  effective=effective_snapshot(h);r=effective['reviews'];cn=effective['cnreviews'];f=effective['followers'];p=effective_snapshot(recent)['players']
  valid48=lambda x:bool(x and x['_time']>anchor-dt.timedelta(hours=48))
  r_fresh=valid48(r);f_fresh=valid48(f);cn_fresh=valid48(cn)
  latest_ts=h[-1]['ts'] if h else None
  online=[x['players'] for x in curr if x['players'] is not None];rv=r['reviews'] if r else None
  ratio,matched=model.match_daily(h,anchor)
  fresh=bool(p and (anchor-p['_time']).total_seconds()<=12*3600)
  m={'id':g['id'],'name':g['name'],'cover':g['cover'],'cn':g['cn'],'genre':(g['genres'] or '').split(' | ')[0],'age':age,'released':g['released'],'release_utc':g.get('release_utc'),'free':g['free'],'early':g['early'],'reviews':rv,'positive':r['positive'] if r else None,'cnreviews':cn['cnreviews'] if cn else None,'players':p['players'] if p else None,'followers':f['followers'] if f else None,'peak_players':max(online) if online else None,'online_samples':len(online),'players_ts':p['ts'] if p else None,'reviews_ts':r['ts'] if r else None,'followers_ts':f['ts'] if f else None,'growth':growth('reviews',1),'growth7':growth('reviews',7),'followers24':growth('followers',1),'followers7':growth('followers',7),'sampled':latest_ts,'cnreviews_ts':cn['ts'] if cn else None,'reviews_stale':bool(r and not r_fresh),'cnreviews_stale':bool(cn and not cn_fresh),'followers_stale':bool(f and not f_fresh),'reused_metrics':[k for k,v in [('reviews',r),('cnreviews',cn),('followers',f),('players',p)] if v and v['ts']!=latest_ts],'samples':len(curr),'online_ratio':ratio,'matched_buckets':matched,'fresh_online':fresh,'new_online_today':bool(p and local_day(p['ts'])==day),'carryover':not any(local_day(x['ts'])==day for x in recent),'raw':{'reviews_growth':growth('reviews',1),'online':p['players'] if fresh else None,'online_peak':max(online) if online else None,'quality':wilson(r['positive'],rv) if r_fresh else None,'scale':rv if r_fresh else None,'persistence':ratio,'followers_growth':growth('followers',1)}}
  avg,cov=model.timed_average(h,anchor-dt.timedelta(hours=24),anchor)
  prev_avg,prev_cov=model.timed_average(h,anchor-dt.timedelta(hours=48),anchor-dt.timedelta(hours=24))
  comparable_coverage=cov>=.75 and prev_cov>=.75 and abs(cov-prev_cov)<=.15
  prior_online=[x['players'] for x in prior if x['players'] is not None]
  prior_peak=max(prior_online) if prior_online else None
  peak_span=(max(x['_time'] for x in curr if x['players'] is not None)-min(x['_time'] for x in curr if x['players'] is not None)).total_seconds() if len(online)>=2 else 0
  m.update(avg_players=round(avg,1) if avg is not None else None,coverage=round(100*cov,1),prior_coverage=round(100*prev_cov,1),average_ratio=avg/prev_avg if comparable_coverage and avg is not None and prev_avg is not None and prev_avg>=10 else None,peak_ratio=max(online)/prior_peak if comparable_coverage and online and prior_peak and prior_peak>=10 else None)
  m['raw']['average']=avg if fresh else None
  m['raw']['online_peak']=max(online) if fresh and online and peak_span>=3600 else None
  previous_growth=growth('reviews',1,1);m['previous_growth']=previous_growth
  m['review_growth_ratio']=m['growth']/previous_growth if previous_growth is not None and previous_growth>=10 and m['growth'] is not None else None
  if g.get('release_utc'):
   release=dt.datetime.fromtimestamp(g['release_utc'],dt.timezone.utc)
  else:
   wall=dt.datetime.combine(dt.date.fromisoformat(g['released']),dt.time());release=wall.replace(tzinfo=dt.timezone.utc)
   for _ in range(3):release+=wall-chosen_time(release.isoformat()).replace(tzinfo=None)
  m.update(release_hours=max(0,(anchor-release).total_seconds()/3600),**watchmodel.launch_evidence(h,release,anchor),**watchmodel.stable_evidence(h,release,anchor))
  m['data_anomalies']=daily_anomalies(h,release,anchor)
  m['review_watch']=watch_signals(h,release,anchor)
  metrics.append(m)
 if not metrics and not existing and not live:return False
 for m in metrics:
  base=[x for x in metrics if x['free']==m['free'] and x['early']==m['early']];broad=[x for x in base if abs(x['age']-m['age'])<=1];peer=[x for x in broad if x['genre']==m['genre']]
  groups=[peer,broad,[x for x in base if abs(x['age']-m['age'])<=2],base]
  def compare(k):
   for group in groups:
    vals=[x['raw'][k] for x in group if x['raw'][k] is not None]
    if len(vals)>=5:return percentile(m['raw'][k],vals)
   return None
  ratios=[]
  for group in (peer,broad):
   ratios=[x['online_ratio'] for x in group if x['id']!=m['id'] and x['fresh_online'] and x['online_ratio'] is not None]
   if len(ratios)>=5:break
  m['peer_ratio']=statistics.median(ratios) if len(ratios)>=5 else None
  raw=m['raw']; current=model.combined(raw['online'],3000,compare('online'));peak=model.combined(raw['online_peak'],6000,compare('online_peak'))
  avg_score=model.combined(raw['average'],3000,compare('average'))
  trend=model.trend_score(m['online_ratio'],m['peer_ratio']) if m['fresh_online'] else None
  subs={'current':current,'peak':peak,'average':avg_score,'trend':trend,'reviews_growth':model.combined(raw['reviews_growth'],300,compare('reviews_growth')),'scale':model.combined(raw['scale'],1000,compare('scale')),'quality':raw['quality']}
  score,heat,weight=model.score_parts(subs)
  online_weight=(5 if current is not None else 0)+(15 if peak is not None else 0)
  parts={'reviews_growth':subs['reviews_growth'],'online':((current or 0)*5+(peak or 0)*15)/online_weight if online_weight else None,'average':avg_score,'quality':subs['quality'],'scale':subs['scale'],'persistence':trend,'followers_growth':None}
  m.update(online_current_score=current,online_peak_score=peak,score=score,heat_score=heat,confidence=weight,parts=parts,subscores=subs,group='75%绝对规模 + 25%同组百分位（≥5样本）；不足时使用绝对规模。趋势为自身同时段及同组校正。',peers=len(broad),algorithm=ALGORITHM)
  m['launch_rank']=watchmodel.launch_rank(m,metrics)
  m.update(transition(m,prev.get(m['id']),cfg))
  m['promotion_note']=promotion_note(m)
  if m['review_watch']:m['stage']+=' · '+'；'.join(m['review_watch'])
  reasons='；'.join(LABELS[k]+'表现突出' for k,v in parts.items() if v is not None and v>=75) or '暂无突出分项'
  m['reason']=reasons+'；'+m['stage']
 with db() as c:
  launch_awards.save(c,zone,day,metrics)
  if existing:
   old=[json.loads(x[0]) for x in c.execute('SELECT payload FROM potential_records WHERE period=? AND day=? AND zone=?',('daily',day,zone))]
   c.execute('INSERT INTO potential_revisions(day,zone,created,config,payload) VALUES (?,?,?,?,?)',(day,zone,existing['created'],existing['config'],json.dumps(old,ensure_ascii=False)))
   c.execute('DELETE FROM potential_records WHERE period=? AND day=? AND zone=?',('daily',day,zone))
   c.execute('DELETE FROM potential_runs WHERE period=? AND day=? AND zone=?',('daily',day,zone))
  c.execute('INSERT INTO potential_runs VALUES (?,?,?,?,?)',('daily',day,zone,now(),json.dumps(stored_cfg)))
  c.executemany('INSERT INTO potential_records VALUES (?,?,?,?,?)',[('daily',day,zone,m['id'],json.dumps({k:v for k,v in m.items() if k!='raw'},ensure_ascii=False)) for m in metrics])
 return True

def week_start(day):
 d=dt.date.fromisoformat(day);return (d-dt.timedelta(days=d.weekday())).isoformat()
def evaluate_week(day):
 import weekly171
 with EVAL_LOCK:
  cfg=config();zone=zone_key();begin=week_start(day);next_week=(dt.date.fromisoformat(begin)+dt.timedelta(days=7)).isoformat();end=(dt.date.fromisoformat(next_week)-dt.timedelta(days=1)).isoformat()
  if next_week>today():return False
  def boundary(d):
   wall=dt.datetime.combine(dt.date.fromisoformat(d),dt.time());guess=wall.replace(tzinfo=dt.timezone.utc)
   for _ in range(3):guess+=wall-chosen_time(guess.isoformat()).replace(tzinfo=None)
   return guess
  start=boundary(begin);finish=boundary(next_week);hist=defaultdict(list)
  with db() as c:
   if c.execute("SELECT 1 FROM potential_runs WHERE period='weekly' AND day=? AND zone=?",(begin,zone)).fetchone():return False
   games=[dict(g) for g in c.execute('SELECT * FROM games WHERE upcoming=0 AND released BETWEEN ? AND ?',(begin,end))]
   for r in c.execute('SELECT s.* FROM snapshots s JOIN games g ON s.id=g.id WHERE g.upcoming=0 AND g.released BETWEEN ? AND ? AND local_day(s.ts) BETWEEN ? AND ? ORDER BY s.ts',(begin,end,begin,end)):
    x=dict(r);x['_time']=chosen_time(x['ts']).astimezone(dt.timezone.utc);hist[x['id']].append(x)
  output=[]
  for g in games:
   release=dt.datetime.fromtimestamp(g['release_utc'],dt.timezone.utc) if g.get('release_utc') else boundary(g['released'])
   m=weekly171.summarize(g,hist[g['id']],start,finish,release,local_day,boundary)
   if m:output.append(m)
  weekly171.score_all(output,cfg,wilson,percentile)
  for m in output:watchmodel.classify_week(m)
  with db() as c:
   c.execute('INSERT INTO potential_runs VALUES (?,?,?,?,?)',('weekly',begin,zone,now(),json.dumps(dict(cfg,_algorithm=ALGORITHM,_weekly_method='weekly171',_week_end=end,_sampled_games=len(output),_released_games=len(games)))))
   c.executemany('INSERT INTO potential_records VALUES (?,?,?,?,?)',[('weekly',begin,zone,m['id'],json.dumps(m,ensure_ascii=False)) for m in output])
  return True

# Presentation-only classification; archived scores and original admission decisions are unchanged.
HIGH_SCORE=90
REASON_SCORE=75
CONFIRMED_STATES=('潜力','周度潜力')

def decorate_potential(g):
 g=dict(g);g.setdefault('stage','旧版评估');g['display_weights']=WEIGHTS if g.get('algorithm') in ('2.0','2.1','2.2','2.3') else {'reviews_growth':25,'online':50,'quality':8,'scale':10,'persistence':5,'followers_growth':2} if g.get('algorithm')=='1.3' else {'reviews_growth':30,'online':20,'quality':20,'scale':15,'persistence':10,'followers_growth':5}; [g.setdefault(k,None) for k in ('peak_players','online_samples','players_ts','reviews_ts','followers_ts','online_current_score','online_peak_score')]; score=g.get('score');parts=g.get('parts') or {};g['parts']=parts;[parts.setdefault(k,None) for k in LABELS]
 confirmed=g.get('state') in CONFIRMED_STATES
 if g.get('algorithm') in ('2.2','2.3'):
  g['tier']=g.get('state','未入选')
 elif g.get('algorithm') in ('2.0','2.1'):
  g['tier']='高潜力' if confirmed and g.get('high_confirmed') and score is not None and score>=90 else '重点候选' if g.get('candidate') else '潜力' if confirmed else g.get('state','未入选')
 else:
  g['tier']='高潜力' if confirmed and (g.get('high_confirmed',False) if g.get('algorithm')=='1.3' else score is not None and score>=85) else '潜力' if confirmed else '高分待验证' if g.get('state') in ('观察','复核观察') and score is not None and score>=85 else g.get('state','未入选')
 for k in ('avg_players','coverage','prior_coverage','average_ratio','peak_ratio','heat_score','grade','trend','initial_score','full_score','score_mode'):g.setdefault(k,None)
 for k in ('online_ratio','peer_ratio','matched_buckets','good_streak','decline_streak','fresh_online','carryover','new_online_today','previous_growth','review_growth_ratio'):g.setdefault(k,None)
 g.setdefault('reused_metrics',[]);g.setdefault('reviews_stale',False);g.setdefault('followers_stale',False);g.setdefault('cnreviews_ts',None)
 g['signals']=[k for k in LABELS if parts.get(k) is not None and parts[k]>=REASON_SCORE]
 return g

def select_potential(data,args):
 state=args.get('state','');lang=args.get('lang','');signal=args.get('signal','');tier=args.get('tier','')
 age_filter=args.get('age_filter','');grade_filter=args.get('grade_filter','');trend_filter=args.get('trend_filter',''); items=[g for g in data if (not grade_filter or g.get('grade')==grade_filter) and (not trend_filter or g.get('trend')==trend_filter) and (not age_filter or str(g.get('age'))==age_filter) and (not state or g['state']==state) and (lang!='cn' or g['cn']) and (lang!='no' or not g['cn']) and (not tier or g['tier']==tier) and (not signal or (not g['signals'] if signal=='none' else signal in g['signals']))]
 k=args.get('sort','age_priority');valid=('age_priority','age','released','priority','score','reviews','growth','players','peak_players','online_current_score','online_peak_score','confidence','followers','days','week_growth','online_ratio','good_streak','decline_streak','avg_players','coverage','heat_score','average_ratio','peak_ratio','observed_days','weekly_typical_players')+tuple(LABELS)
 k=k if k in valid else 'age_priority';asc=args.get('dir')=='asc' or (k=='age' and not args.get('dir'))
 def value(g):return (g.get('parts') or {}).get(k) if k in LABELS else g.get(k)
 if k=='released':return release_order(items,asc)
 # Default: confirmed high potential, other confirmed, observation, non-selected; within each group score desc.
 if k in ('priority','age_priority'):
  rank={'高潜力':0,'潜力':1,'重点候选':2,'高分待验证':2,'观察':3,'复核观察':3,'未入选':4}
  items.sort(key=lambda g:((g.get('age') if isinstance(g.get('age'),int) else 999) if k=='age_priority' else 0,rank.get(g['tier'],5) if k=='priority' or g.get('algorithm') in ('2.2','2.3') else 0,g.get('score') is None,-(g.get('score') or 0),-g.get('confidence',0),g['id']))
 else:
  present=[g for g in items if value(g) is not None];missing=[g for g in items if value(g) is None]
  present.sort(key=lambda g:(-(g.get('score') or 0),g['id']));present.sort(key=value,reverse=not asc);items=present+missing
 return items

def potential_data():
 period=request.args.get('period','daily');period=period if period in ('daily','weekly') else 'daily';zone=request.args.get('zone',zone_key());zone=zone if zone in ('Asia/Shanghai','America/New_York') else zone_key()
 with db() as c:
  c.execute('BEGIN')
  dates=[r[0] for r in c.execute('SELECT day FROM potential_runs WHERE period=? AND zone=? ORDER BY day DESC',(period,zone))];day=request.args.get('day') or (today() if period=='daily' and zone==zone_key() else dates[0] if dates else (dt.date.fromisoformat(week_start(today()))-dt.timedelta(days=7)).isoformat() if period=='weekly' else today());data=[decorate_potential(json.loads(r[0])) for r in c.execute('SELECT payload FROM potential_records WHERE period=? AND zone=? AND day=?',(period,zone,day))];run=c.execute('SELECT * FROM potential_runs WHERE period=? AND day=? AND zone=?',(period,day,zone)).fetchone()
  revision=c.execute('SELECT max(revision) FROM potential_revisions WHERE day=? AND zone=?',(day,zone)).fetchone()[0]
  archive_token=(run['created']+':'+str(revision or 0)) if run else ''
 data=[g for g in data if within_window(g.get('age'))]
 report_algorithm=next((g.get('algorithm') for g in data if g.get('algorithm')),None) or (ALGORITHM if not run else json.loads(run['config']).get('_algorithm','旧版'))
 counts={x:sum(g['state']==x for g in data) for x in ('高潜力','潜力','观察','未入选','周度潜力','复核观察')}
 tiers={x:sum(g['tier']==x for g in data) for x in ('高潜力','潜力','重点候选','高分待验证','观察','未入选')}
 signal_counts={k:sum(k in g['signals'] for g in data) for k in LABELS}
 weekly_method=bool(period=='weekly' and run and json.loads(run['config']).get('_weekly_method')=='weekly171')
 args=request.args.to_dict()
 if report_algorithm=='2.3':
  args.pop('grade_filter',None)
  if args.get('tier') in ('重点候选','高分待验证'):args['tier']='观察'
  if not args.get('state') and not args.get('tier'):data=[g for g in data if g['state'] in ('高潜力','潜力','观察')]
 elif report_algorithm=='2.2':
  args.pop('grade_filter',None)
  if args.get('state')=='潜力':args['state']='高潜力'
  if args.get('tier') in ('潜力','重点候选','高分待验证'):args['tier']='观察'
  if not args.get('state') and not args.get('tier'):data=[g for g in data if g['state'] in ('高潜力','观察')]
 if weekly_method and not args.get('sort'):args['sort']='score'
 items=select_potential(data,args)
 return dict(weekly_method=weekly_method,weekly_meta=json.loads(run['config']) if weekly_method else {},report_algorithm=report_algorithm,period=period,dates=dates,day=day,zone=zone,items=items,counts=counts,tiers=tiers,signal_counts=signal_counts,run=run,cfg=config(),labels=LABELS,weights=WEIGHTS,v='potential',today=today(),high_score=HIGH_SCORE,reason_score=REASON_SCORE,archive_token=archive_token,live_report=(period=='daily' and day==today() and zone==zone_key()))
def potential_status_data(day=None,zone=None):
 day=day or today();zone=zone or zone_key()
 with db() as c:
  c.execute('BEGIN')
  run=c.execute("SELECT created FROM potential_runs WHERE period='daily' AND day=? AND zone=?",(day,zone)).fetchone()
  rev=c.execute('SELECT max(revision) FROM potential_revisions WHERE day=? AND zone=?',(day,zone)).fetchone()[0]
  entry=c.execute('SELECT value FROM settings WHERE key=?',('potential_after_collect:'+zone,)).fetchone()
 last=json.loads(entry[0]) if entry else None
 if last and last.get('day')!=day:last=None
 return dict(day=day,zone=zone,today=today(),active_zone=zone_key(),created=display_time(run[0]) if run else None,token=(run[0]+':'+str(rev or 0)) if run else '',last=last,refreshing=bool(status.get('potential_refreshing')))

def potential_status():
 day=request.args.get('day') or today();zone=request.args.get('zone') or zone_key()
 if zone not in ('Asia/Shanghai','America/New_York'):return jsonify(error='时区无效'),400
 try:dt.date.fromisoformat(day)
 except ValueError:return jsonify(error='日期无效'),400
 response=jsonify(potential_status_data(day,zone));response.headers['Cache-Control']='no-store';return response

def refresh_after_collection(task_name,task_ts,stopped=False):
 day=today();zone=zone_key();state='unchanged';message='暂无需要重新计算的有效变化'
 status['potential_refreshing']=True
 try:
  changed=evaluate_daily(day)
  if changed:state='updated';message='当天潜力日报已重新评估'
 except Exception as ex:
  state='failed';message=reason(ex)
 finally:
  status['potential_refreshing']=False
 record=dict(day=day,zone=zone,task=task_name,task_started=task_ts,finished=now(),display_finished=display_time(now()),state=state,message=message,stopped=stopped)
 with db() as c:c.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',('potential_after_collect:'+zone,json.dumps(record,ensure_ascii=False)))
 return record

def potential_page():
 if request.headers.get('X-Radar-Partial')!='1' and request.args.get('period','daily')=='daily' and request.args.get('zone',zone_key())==zone_key() and request.args.get('day',today())==today() and not status['running']:
  evaluate_daily(today())
  # Default to today's archive instead of a previously selected date if available.
 response=app.make_response(render_template('potential.html',**potential_data()))
 response.headers['Cache-Control']='no-store'
 return response
def potential_run():
 if status['running']:return '请先等待采集结束',409
 period=request.form.get('period','daily');day=request.form.get('day') or today()
 if request.form.get('zone',zone_key())!=zone_key():return '请先在采集与设置切换全局时区，再生成对应时区的报告',400
 try:day=dt.date.fromisoformat(day).isoformat()
 except ValueError:return '日期无效',400
 if period=='weekly':
  if (dt.date.fromisoformat(week_start(day))+dt.timedelta(days=6)).isoformat()>=today():return '仅能复核已结束的周',400
  changed=evaluate_week(day);day=week_start(day)
  if not changed:
   with db() as c:exists=c.execute("SELECT 1 FROM potential_runs WHERE period='weekly' AND day=? AND zone=?",(day,zone_key())).fetchone()
   if not exists:return '该周没有有效历史采样，无法生成周报',400
 else:
  if day>today():return '无法评估未来日期',400
  # Backfills require actual snapshots, never current data substituted for history.
  evaluate_daily(day,force=True)
 return redirect('/?view=potential&period='+period+'&day='+day)
def potential_export():
 data=potential_data();wb=Workbook();ws=wb.active
 if data['weekly_method']:
  fields=[('id','AppID'),('name','游戏'),('released','发售日'),('release_utc','发售时间（报告时区）'),('state','周度状态'),('tier','潜力标记'),('score','周综合评分'),('grade','等级'),('confidence','有效权重%'),('observed_days','有效在线日'),('eligible_days','应观察日'),('coverage','周在线覆盖率%'),('avg_players','周估算平均在线'),('peak_players','周采样峰值'),('weekly_typical_players','每日中位在线的中位数'),('online_ratio','同时段在线比例'),('matched_buckets','有效对比日'),('reviews','最后有效累计评价'),('week_growth','周内实测评价净增'),('growth','评价日均净增'),('review_span_hours','评价观测时长h'),('heat_score','已知指标表现分'),('trend','周趋势'),('reason','依据'),('stage','入选理由'),('algorithm','算法版本')]
  ws.append([v for _,v in fields]);[ws.append([release_time(x.get(k),data['zone']) if k=='release_utc' else x.get(k) for k,_ in fields]) for x in data['items']]
  ws.freeze_panes='C2';ws.auto_filter.ref=ws.dimensions;buf=io.BytesIO();wb.save(buf);buf.seek(0);return send_file(buf,as_attachment=True,download_name='weekly-'+data['day']+'.xlsx')
 ws.append(['AppID','名称','状态','潜力标记','突出分项','评分','有效权重%','评价','评价日增量','最新有效在线','采样峰值在线','在线采样次数','最新在线采样时间（所选时区）','实时在线分项','峰值在线分项','关注','入选天数','周增量','依据','算法','采样时间（所选时区）','对照组','对照样本','发售日龄','验证阶段','在线相对前24小时比例','同组比例','同时间段对比数','连续达标天数','连续异常下降天数','沿用历史采样','前一窗口评价增量','评价增速比','评价来源时间','简中评价来源时间','关注来源时间','沿用指标','评价超过48小时','关注超过48小时']+list(LABELS.values())+['评分等级','趋势','首发表现分','24h估算平均在线','24h覆盖率%','前24h覆盖率%','平均在线变化比例','峰值变化比例','候选标记','周平均评分','周内最大采样峰值','评分阶段','新品初筛分','固定权重综合分','首24h采样峰值','首24h累计评价','首发在线百分位','稳定达标周期','三个24h平均在线','同时段比例','发售日期','发售时间（报告时区）'])
 for x in data['items']:ws.append([x.get(k) for k in ('id','name','state','tier')]+['；'.join(LABELS[k] for k in x['signals'])]+[display_time(x.get(k)) if k=='players_ts' else x.get(k) for k in ('score','confidence','reviews','growth','players','peak_players','online_samples','players_ts','online_current_score','online_peak_score','followers','days','week_growth','reason','algorithm')]+[display_time(x['sampled']),x['group'],x['peers'],x.get('age'),x.get('stage')]+[x.get(k) for k in ('online_ratio','peer_ratio','matched_buckets','good_streak','decline_streak','carryover','previous_growth','review_growth_ratio')]+[display_time(x.get(k)) for k in ('reviews_ts','cnreviews_ts','followers_ts')]+[','.join(x.get('reused_metrics',[])),bool(x.get('reviews_stale')),bool(x.get('followers_stale'))]+[x['parts'].get(k) for k in LABELS]+[x.get(k) for k in ('grade','trend','heat_score','avg_players','coverage','prior_coverage','average_ratio','peak_ratio','candidate','weekly_mean_score','weekly_peak_players','score_mode','initial_score','full_score')]+[x.get(k) for k in ('launch_peak','launch_reviews','launch_rank','stable_days')]+[json.dumps(x.get(k),ensure_ascii=False) if x.get(k) is not None else None for k in ('stable_averages','stable_ratios')]+[x.get('released'),release_time(x.get('release_utc'),data['zone'])])
 ws.freeze_panes='C2';ws.auto_filter.ref=ws.dimensions;buf=io.BytesIO();wb.save(buf);buf.seek(0);return send_file(buf,as_attachment=True,download_name='potential-'+data['day']+'.xlsx')

def dispatch(r,trigger='manual_rule'):
 scope=r['scope'];m=r['metric'];rid=r['id'];day=today();d=dt.date.fromisoformat(day)
 if scope in ('potential_daily','potential_weekly'):
  if status['running'] or not lock.acquire(False):return False
  ts=now();status.update(running=True,task_name=r['name'],task_scope=scope,trigger=trigger,workers=0,started=ts,finished=None,message='本地潜力评估',done=0,total=0,day=day,errors=[])
  try:
   with db() as c:
    while c.execute('SELECT 1 FROM runs WHERE ts=?',(ts,)).fetchone():time.sleep(.2);ts=now()
    c.execute('INSERT INTO runs(ts,summary,task_name,task_scope,trigger,rule_id,metric,workers,target_begin,target_end,result,task_zone) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',(ts,'运行中',r['name'],scope,trigger,rid,m,0,day,day,'running',zone_key()))
   changed=evaluate_daily(day) if scope=='potential_daily' else evaluate_week((d-dt.timedelta(days=d.weekday()+1)).isoformat())
   message='评估完成' if changed else '无需更新或无可评估数据';result='complete'
  except Exception as ex:message=reason(ex);result='failed'
  finally:
   with db() as c:
    c.execute('UPDATE runs SET finished=?,summary=?,result=? WHERE ts=?',(now(),message,result,ts))
    c.execute('UPDATE rules SET last_run=? WHERE id=?',(now(),rid))
   status.update(running=False,finished=now(),message=message);lock.release()
  return True
 if scope in ('today_new','tomorrow'):
  target=(d+dt.timedelta(days=1)).isoformat() if scope=='tomorrow' else day
  return start(r['pages'],'discover',r['workers'],begin=target,end=target,scope='date',metric='followers' if scope=='tomorrow' else 'all',rule_id=rid,trigger=trigger,task_name=r['name'],task_scope=scope)
 if scope=='upcoming_daily':
  with db() as c:ids=[x[0] for x in c.execute('SELECT id FROM games WHERE upcoming=1 ORDER BY released,id')]
  return start(1,'upcoming_daily',r['workers'],selected=ids,metric='followers',rule_id=rid,trigger=trigger,task_name=r['name'],task_scope=scope)
 if scope in ('future','new'):
  begin=(d+dt.timedelta(days=1)).isoformat() if scope=='future' else day;end=(d+dt.timedelta(days=7)).isoformat() if scope!='today_new' else day
  return start(r['pages'],'refresh',r['workers'],begin=begin,end=end,scope='date',metric=m,rule_id=rid,trigger=trigger,task_name=r['name'],task_scope=scope)
 ids=[]
 for g in rows():
  try:age=(d-dt.date.fromisoformat(g['released'])).days
  except (ValueError,TypeError):age=None
  if scope in ('today_players','today_metrics') and (g['upcoming'] or age!=0):continue
  if scope=='recent7_players' and (g['upcoming'] or age is None or not 1<=age<7):continue
  if scope=='due' and not (g['upcoming'] and age is not None and age>=0):continue
  if scope=='released' and g['upcoming']:continue
  if scope=='watch' and g['grp'] is None:continue
  if scope=='upcoming' and not g['upcoming']:continue
  if scope=='missing_followers' and g['followers'] is not None:continue
  if scope=='recent7' and (g['upcoming'] or not within_window(age)):continue
  if scope=='recent30' and (g['upcoming'] or age is None or not 7<=age<=30):continue
  if r['min_players'] is not None and (g['players'] is None or g['players']<r['min_players']):continue
  if r['max_players'] is not None and (g['players'] is None or g['players']>r['max_players']):continue
  ids.append(g['id'])
 bounds={'begin':day,'end':day} if scope in ('today_players','today_metrics') else {'begin':(d-dt.timedelta(days=6)).isoformat(),'end':(d-dt.timedelta(days=1)).isoformat()} if scope=='recent7_players' else {}
 return start(r['pages'],'dynamic',r['workers'],selected=ids,metric=m,rule_id=rid,trigger=trigger,task_name=r['name'],task_scope=scope,**bounds)
def rule_run(rid):
 with db() as c:r=c.execute('SELECT * FROM rules WHERE id=?',(rid,)).fetchone()
 if not r:return '规则不存在',404
 if not dispatch(dict(r)):return '已有任务运行',409
 return redirect('/?view=settings')
def rule_edit(rid):
 minutes=max(5,min(43200,request.form.get('minutes',60,type=int)));at=request.form.get('at_time','');workers=max(1,min(6,request.form.get('workers',6,type=int)))
 if at and not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',at):return '时间无效',400
 with db() as c:c.execute('UPDATE rules SET minutes=?,at_time=?,workers=? WHERE id=?',(minutes,at or None,workers,rid))
 return redirect('/?view=settings')
def rule_due(r,current):
 last=r['last_run']
 if r['scope']=='potential_weekly' and last and week_start(local_day(last))==week_start(today()):return False
 if r['at_time']:
  return current.strftime('%H:%M')>=r['at_time'] and (not last or local_day(last)!=today())
 # Discovery should run after the calendar rolls over even if the interval has not elapsed.
 if r['scope'] in ('today_new','new','tomorrow','today_players','today_metrics') and (not last or local_day(last)!=today()):return True
 return not last or (dt.datetime.fromisoformat(now())-dt.datetime.fromisoformat(last)).total_seconds()>=r['minutes']*60

def scheduler_tick():
 import taskqueue171
 if auto_hold.is_set() or taskqueue171.pending_auto():return False
 with db() as c:
  rules=[dict(r) for r in c.execute('SELECT * FROM rules WHERE enabled=1')];settings=dict(c.execute('SELECT key,value FROM settings'))
  last=c.execute("SELECT max(ts) FROM runs WHERE task_scope='legacy_discovery' AND trigger='auto' AND target_begin=?",(today(),)).fetchone()[0]
 current=chosen_time(now())
 # First discovery of the day runs before metrics; after that, use bounded priority.
 due=[r for r in rules if rule_due(r,current)]
 if due:
  def priority(r):
   scope=r['scope'];last=r['last_run']
   if scope=='today_new' and (not last or local_day(last)!=today()):return (-2,'',r['id'])
   # Keep daily tasks and long-running backlogs from starving indefinitely.
   overdue=(dt.datetime.fromisoformat(now())-dt.datetime.fromisoformat(last)).total_seconds()/60 if last else 0
   if r['at_time'] and current.strftime('%H:%M')>=r['at_time'] and (not last or local_day(last)!=today()):
    hh,mm=map(int,r['at_time'].split(':'));late=current.hour*60+current.minute-hh*60-mm
    if late>=120:return (-1,last or '',r['id'])
   if last and overdue>=max(120,2*r['minutes']) and not r['at_time']:return (-1,last,r['id'])
   rank={'today_new':0,'today_players':1,'today_metrics':2,'tomorrow':3,'due':3,'upcoming_daily':4,'recent7_players':5}.get(scope,6)
   return (rank,last or '',r['id'])
  for r in sorted(due,key=priority):
   if taskqueue171.submit_rule(r):return True
  return False
 if not taskqueue171.busy() and not status['running'] and any(r['scope']=='potential_daily' for r in rules):evaluate_daily(today())
 return False

def run_scheduler():
 while True:
  try:scheduler_tick()
  except Exception:traceback.print_exc()
  time.sleep(30)

