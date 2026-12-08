from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlsplit, parse_qs
import os, sqlite3, json, time, threading, re, datetime as dt, io, traceback
from pathlib import Path
from hot_tags import rank_hot_tags
from tag_names_zh import chinese_tag_name
from release_sort178 import release_order
import requests
from bs4 import BeautifulSoup
from flask import Flask, render_template, request, redirect, url_for, jsonify, send_file
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
BASE=Path(__file__).resolve().parent; DATA=BASE/'data'; DATA.mkdir(exist_ok=True)
app=Flask(__name__); DB=DATA/'radar.sqlite3'; lock=threading.Lock(); status={'running':False,'message':'尚未采集','done':0,'total':0}; session=requests.Session(); session.headers['User-Agent']='LocalSteamMarketRadar/1.0 (personal research)'
def db():
 c=sqlite3.connect(DB,timeout=30); c.row_factory=sqlite3.Row; c.create_function("local_day",1,local_day); return c
def init():
 with db() as c:
  c.executescript('''PRAGMA journal_mode=WAL; CREATE TABLE IF NOT EXISTS games(id INTEGER PRIMARY KEY,name TEXT,english TEXT,cover TEXT,released TEXT,upcoming INTEGER,cn INTEGER,tw INTEGER,languages TEXT,price REAL,us REAL,discount INTEGER,free INTEGER,developers TEXT,publishers TEXT,genres TEXT,tags TEXT,features TEXT,description TEXT,early INTEGER,demo INTEGER,updated TEXT); CREATE TABLE IF NOT EXISTS snapshots(id INTEGER,ts TEXT,reviews INTEGER,positive INTEGER,cnreviews INTEGER,cnpositive INTEGER,players INTEGER,followers INTEGER,price REAL,PRIMARY KEY(id,ts)); CREATE TABLE IF NOT EXISTS ranks(id INTEGER,ts TEXT,kind TEXT,rank INTEGER,PRIMARY KEY(id,ts,kind)); CREATE TABLE IF NOT EXISTS watch(id INTEGER PRIMARY KEY,grp TEXT,note TEXT); CREATE TABLE IF NOT EXISTS runs(ts TEXT PRIMARY KEY,finished TEXT,summary TEXT); CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT);''')
BJ=dt.timezone(dt.timedelta(hours=8))
def now(): return dt.datetime.now(BJ).replace(tzinfo=None).isoformat(timespec='seconds')
ZONE='Asia/Shanghai'
def eastern_at(utc):
 # Windows without IANA tzdata: current US DST rules, effective since 2007.
 y=utc.year
 def sunday(month,n):
  d=dt.date(y,month,1); return d+dt.timedelta(days=(6-d.weekday())%7+7*(n-1))
 start=dt.datetime.combine(sunday(3,2),dt.time(7),dt.timezone.utc)
 end=dt.datetime.combine(sunday(11,1),dt.time(6),dt.timezone.utc)
 return dt.timezone(dt.timedelta(hours=-4 if start<=utc<end else -5),'EDT' if start<=utc<end else 'EST')
def chosen_time(value, zone_key=None):
 if not value:return None
 t=dt.datetime.fromisoformat(value)
 if t.tzinfo is None:t=t.replace(tzinfo=BJ)
 if (zone_key or ZONE)=='America/New_York':
  try:
   from zoneinfo import ZoneInfo
   zone=ZoneInfo('America/New_York')
  except Exception:zone=eastern_at(t.astimezone(dt.timezone.utc))
 else:zone=BJ
 return t.astimezone(zone)
def display_time(value):
 if not value:return None
 try:return chosen_time(value).strftime('%Y-%m-%d %H:%M:%S %z')
 except (ValueError,TypeError):return value
def local_day(value):
 try:return chosen_time(value).date().isoformat() if value else None
 except (ValueError,TypeError):return None
def today(): return local_day(now())
def zone_label():return '美国东部时间 ET' if ZONE=='America/New_York' else '北京时间 UTC+8'
app.jinja_env.filters['localtime']=display_time
app.jinja_env.globals['zone_label']=zone_label
app.jinja_env.globals['zone_value']=lambda:ZONE
app.jinja_env.globals['bj_today']=today
stop_event=threading.Event(); auto_hold=threading.Event()
class Stopped(Exception): pass
def check_stop():
 if stop_event.is_set(): raise Stopped("用户停止采集")
def reason(e):
 if isinstance(e, requests.HTTPError): return f"HTTP {e.response.status_code} · {e.response.url.split('?')[0]}"
 if isinstance(e, requests.Timeout): return "网络请求超时"
 if isinstance(e, requests.ConnectionError): return "网络连接失败 · "+str(e)[:250]
 return f"{type(e).__name__}: {e}"
local=threading.local(); rate_lock=threading.Lock(); next_request={}; cooldown={}
def get(url,**params):
 host=urlsplit(url).netloc
 if not hasattr(local,'session'):
  local.session=requests.Session(); local.session.headers.update(session.headers)
 for attempt in range(2):
  while True:
   check_stop()
   with rate_lock:
    t=time.monotonic(); wait=max(next_request.get(host,0),cooldown.get(host,0))-t
    if wait<=0:
     next_request[host]=t+0.65; break
   time.sleep(min(wait,1))
  try:
   check_stop()
   r=local.session.get(url,params=params,timeout=(5,10))
   if r.status_code==429:
    try: delay=max(30,int(r.headers.get('Retry-After','30')))
    except ValueError:
     try:
      from email.utils import parsedate_to_datetime
      delay=max(30,(parsedate_to_datetime(r.headers['Retry-After'])-dt.datetime.now(dt.timezone.utc)).total_seconds())
     except Exception:delay=60
    with rate_lock: cooldown[host]=max(cooldown.get(host,0),time.monotonic()+delay)
    if not attempt:
     status["auto_retries"]=status.get("auto_retries",0)+1; continue
   r.raise_for_status(); return r
  except (requests.ConnectionError,requests.Timeout,requests.HTTPError) as ex:
   if attempt or isinstance(ex,requests.HTTPError) and ex.response.status_code not in (500,502,503,504): raise
   status["auto_retries"]=status.get("auto_retries",0)+1
   stop_event.wait(3)
 raise RuntimeError('request failed')
def js(url,**params): return get(url,**params).json()
def search_ids(kind, pages, begin=None, end=None):
 p={'new':{'sort_by':'Released_DESC'},'upcoming':{'filter':'comingsoon','sort_by':'Released_ASC'},'hot':{'filter':'popularnew'},'topsellers':{'filter':'topsellers'}}[kind]; out=[]; seen=set(); offset=0; seen_pages=set()
 lo=(dt.date.fromisoformat(begin)-dt.timedelta(days=1)).isoformat() if begin else None
 hi=(dt.date.fromisoformat(end)+dt.timedelta(days=1)).isoformat() if end else None
 for i in range(pages):
  check_stop(); status['message']=f'正在扫描 {kind} 第 {i+1}/{pages} 页 · 已发现 {len(out)} 款'
  try:
   j=js('https://store.steampowered.com/search/results/',**p,start=offset,count=50,infinite=1,category1=998,ndl=1,cc='CN',l='english',ignore_preferences=1)
   if 'results_html' not in j:raise ValueError('搜索响应缺少 results_html')
   soup=BeautifulSoup(j['results_html'],'html.parser'); rr=soup.select('a.search_result_row')
   if not rr:break
   signature=tuple(a.get('data-ds-appid','') for a in rr)
   if signature in seen_pages:raise ValueError('搜索分页重复，结果可能不完整')
   seen_pages.add(signature);offset+=len(rr)
   for a in rr:
    aid=a.get('data-ds-appid','');
    if not aid.isdigit():
     m=re.search(r'/app/(\d+)(?:/|$)',urlsplit(a.get('href','')).path);aid=m.group(1) if m else ''
    if not aid.isdigit():continue
    date_el=a.select_one('.search_released'); rd=release_date(date_el.get_text(strip=True)) if date_el else ''
    if lo and hi and re.fullmatch(r'\d{4}-\d{2}-\d{2}',rd) and not lo<=rd<=hi:continue
    if int(aid) not in seen:out.append(int(aid));seen.add(int(aid))
   if j.get('total_count') is not None and offset>=int(j['total_count']):break
   if i+1==pages:
    known_days=[release_date(el.get_text(strip=True)) for el in soup.select('.search_released')]
    known_days=[d for d in known_days if re.fullmatch(r'\d{4}-\d{2}-\d{2}',d)]
    # Page limits are not proof of complete coverage. Only warn when target range may not yet be passed.
    if begin and (not known_days or (kind=='new' and max(known_days)>=lo) or (kind=='upcoming' and min(known_days)<=hi)):
     status['discovery_errors']=status.get('discovery_errors',0)+1
     status.setdefault('search_warnings',[]).append(f'{kind} 已达最大搜索页数 {pages}，目标日期可能仍有未覆盖结果；请扩大页数复查')
  except Stopped:raise
  except Exception as e:
   status['discovery_errors']=status.get('discovery_errors',0)+1
   status.setdefault('search_warnings',[]).append(f'{kind} 第{i+1}页: '+reason(e));break
 return out
def release_date(s):
 s=(s or '').strip(); m=re.fullmatch(r'(\d{4})年\s*(\d{1,2})月\s*(\d{1,2})日',s)
 if m:
  try:return dt.date(*map(int,m.groups())).isoformat()
  except ValueError:pass
 for fmt in ('%d %b, %Y','%b %d, %Y','%d %b %Y','%b %d %Y','%Y-%m-%d'):
  try:return dt.datetime.strptime(s,fmt).date().isoformat()
  except ValueError: pass
 return s or ''
def release_local_day(stamp, raw):
 if stamp:
  try:return local_day(dt.datetime.fromtimestamp(int(stamp),dt.timezone.utc).isoformat())
  except (ValueError,TypeError,OverflowError,OSError):pass
 return raw or ''
def release_fact(aid, facts=None):
 if facts is None:facts=fetch_release_facts([aid])
 return facts.get(aid,{})
def fetch_release_facts(ids):
 out={}; ids=list(dict.fromkeys(ids))
 for i in range(0,len(ids),50):
  check_stop()
  try:
   payload={'ids':[{'appid':a} for a in ids[i:i+50]],'context':{'language':'english','country_code':'CN','steam_realm':1},'data_request':{'include_release':True}}
   raw=js('https://api.steampowered.com/IStoreBrowseService/GetItems/v1/',input_json=json.dumps(payload))
   items=raw.get('response',{}).get('store_items')
   if not isinstance(items,list):raise ValueError('GetItems 缺少 store_items')
   for item in items:
    if item.get('appid') and isinstance(item.get('release'),dict):out[int(item['appid'])]=item['release']
  except Stopped:raise
  except Exception as e:
   status.setdefault('release_warnings',[]).append('发售时间批量查询：'+reason(e));status['release_warnings']=status['release_warnings'][-20:]
 return out
def release_values(rd,fact):
 raw=release_date(rd.get('date','')); stamp=None
 # Do not convert TBA/month/quarter placeholders into precise dates.
 if re.fullmatch(r'\d{4}-\d{2}-\d{2}',raw or '') and fact and not fact.get('custom_release_date_message'):
  try:
   t=int(fact.get('steam_release_date') or 0)
   if 0<t<4102444800:stamp=t
  except (ValueError,TypeError):pass
 return release_local_day(stamp,raw),raw,stamp,'timestamp' if stamp else 'date_only',now() if fact else None
def rezone_games(c):
 for row in c.execute('SELECT id,release_utc,release_raw FROM games').fetchall():
  c.execute('UPDATE games SET released=? WHERE id=?',(release_local_day(row['release_utc'],row['release_raw']),row['id']))
def reconcile_release_facts(facts):
 # Backfill timestamps without overwriting status or historical snapshots.
 with db() as c:
  for aid,fact in facts.items():
   g=c.execute('SELECT * FROM games WHERE id=?',(aid,)).fetchone()
   if not g:continue
   if bool(fact.get('is_coming_soon',False))!=bool(g['upcoming']):continue
   vals=release_values({'date':g['release_raw'] or g['released']},fact)
   if vals[2] or not g['release_utc']:
    c.execute('UPDATE games SET released=?,release_raw=?,release_utc=?,release_precision=?,release_checked=? WHERE id=?',(*vals,aid))
def details(aid, begin=None, end=None, en=None, facts=None):
 def fetch(cc,l):
  d=js('https://store.steampowered.com/api/appdetails',appids=aid,cc=cc,l=l).get(str(aid),{}); return d.get('data') if d.get('success') else None
 en=en if en is not None else fetch('CN','english');
 if not en:raise ValueError('商店 appdetails 未返回有效游戏资料')
 if en.get('type')!='game':return False
 rd=en.get('release_date',{}); rv=release_values(rd,release_fact(aid,facts)); date=rv[0]
 if not isinstance(rd.get('coming_soon'),bool):raise ValueError('Steam 未明确提供发售状态，保留已有资料')
 if not rv[2] and not rv[4]:
  with db() as c:old=c.execute('SELECT * FROM games WHERE id=?',(aid,)).fetchone()
  if old and old['release_utc'] and old['release_raw']==rv[1] and old['upcoming']==int(rd['coming_soon']):
   rv=(release_local_day(old['release_utc'],rv[1]),rv[1],old['release_utc'],old['release_precision'],old['release_checked']);date=rv[0]
 if begin and (not re.fullmatch(r'\d{4}-\d{2}-\d{2}',date) or not begin<=date<=end):return False
 cn=fetch('CN','schinese') or en
 try: us=fetch('US','english') or {}
 except Stopped:raise
 except Exception: us={}
 lang=BeautifulSoup(en.get('supported_languages',''),'html.parser').get_text(' ',strip=True); price=en.get('price_overview',{}); rd=en.get('release_date',{}); feats=[x['description'] for x in en.get('categories',[])]; genres=[x['description'] for x in en.get('genres',[])]; tags=[]
 try:
  soup=BeautifulSoup(get(f'https://store.steampowered.com/app/{aid}/',l='english',cc='CN').text,'html.parser'); tags=[x.get_text(strip=True) for x in soup.select('.app_tag') if x.get_text(strip=True)!='+']
 except Stopped:raise
 except Exception: pass
 vals=(aid,cn.get('name',en['name']),en['name'],en.get('header_image',''),date,int(rd.get('coming_soon',False)),int('Simplified Chinese' in lang),int('Traditional Chinese' in lang),lang,0 if en.get('is_free') else price.get('final',0)/100 if 'final' in price else None,0 if en.get('is_free') else us['price_overview']['final']/100 if 'price_overview' in us else None,price.get('discount_percent'),int(en.get('is_free',False)), ' | '.join(en.get('developers',[])), ' | '.join(en.get('publishers',[])), ' | '.join(genres),' | '.join(tags),' | '.join(feats),BeautifulSoup(cn.get('short_description',''),'html.parser').get_text(),int('Early Access' in genres),int(bool(en.get('demos'))),now())
 with db() as c:
  old=c.execute('SELECT release_utc,release_raw,release_precision,release_checked,upcoming FROM games WHERE id=?',(aid,)).fetchone()
  if not rv[2] and not rv[4] and old and old['release_utc'] and old['release_raw']==rv[1] and old['upcoming']==int(rd['coming_soon']):
   rv=(release_local_day(old['release_utc'],rv[1]),rv[1],old['release_utc'],old['release_precision'],old['release_checked']); vals=vals[:4]+(rv[0],)+vals[5:]
  cols='id,name,english,cover,released,upcoming,cn,tw,languages,price,us,discount,free,developers,publishers,genres,tags,features,description,early,demo,updated,release_raw,release_utc,release_precision,release_checked'
  c.execute('INSERT OR REPLACE INTO games ('+cols+') VALUES ('+','.join('?'*(len(vals)+4))+')',vals+rv[1:])
 return True
# Effective metrics are views of real observations, never synthetic snapshots.
SAMPLE_FIELDS=('reviews','positive','cnreviews','cnpositive','players','followers','price')
METRIC_GROUPS={'reviews':('reviews','positive'),'cnreviews':('cnreviews','cnpositive'),'players':('players',),'followers':('followers',),'price':('price',)}
METRIC_LABELS={'reviews':'全球评价','cnreviews':'简中评价','players':'在线人数','followers':'关注人数','price':'记录价格（不代表新询价）'}
def effective_snapshot(history):
 # history must be sorted oldest to newest and contain only observations at/before cutoff.
 result={}
 for key,fields in METRIC_GROUPS.items():
  r=next((x for x in reversed(history) if all(x.get(f) is not None for f in fields)),None)
  result[key]=r
 return result

def sample_view(history):
 latest=history[0]['ts'] if history else None
 effective=effective_snapshot(list(reversed(history)));out=[]
 for key,fields in METRIC_GROUPS.items():
  r=effective[key];stamp=r['ts'] if r else None
  value='—' if r is None else str(r[key])
  if r and len(fields)==2:value+= '（好评 '+str(r[fields[1]])+'）'
  out.append(dict(key=key,label=METRIC_LABELS[key],value=value,ts=stamp,reused=bool(stamp and stamp!=latest)))
 return out

def snapshot(aid, metric='all'):
 issues=[]
 def issue(field,ex=None,missing=False):
  if missing: kind="unavailable"
  elif isinstance(ex,(requests.Timeout,requests.ConnectionError)) or isinstance(ex,requests.HTTPError) and (ex.response.status_code==429 or ex.response.status_code>=500):kind="retry"
  else:kind="error"
  issues.append((kind,field+": "+(str(ex) if missing else reason(ex))))
 def reviews(lang):
  try:
   payload=dict(appid=aid,languages=[lang],filter=0,day_range=0,purchase_type=1,review_type=0,num_per_page=1)
   raw=js('https://api.steampowered.com/IUserReviewsService/GetAppReviews/v1/',input_json=json.dumps(payload)); q=raw.get('response',raw).get('query_summary',{})
   if 'total_reviews' not in q or 'total_positive' not in q:
    issue('评价('+lang+')','响应缺少统计字段（未确认是否公开）',missing=True);return None,None
   return int(q['total_reviews']),int(q['total_positive'])
  except Stopped:raise
  except Exception as ex:issue('评价('+lang+')',ex);return None,None
 a=b=d=e=players=followers=None
 if metric in ('all','reviews','reviews_followers'):a,b=reviews('all');d,e=reviews('schinese')
 try:players=js('https://api.steampowered.com/ISteamUserStats/GetNumberOfCurrentPlayers/v1/',appid=aid).get('response',{}).get('player_count') if metric in ('all','players') else None
 except Stopped:raise
 except Exception as ex:issue("在线人数",ex)
 if metric in ("all","players") and players is None and not any(x[1].startswith("在线人数") for x in issues):issue("在线人数","响应未提供 player_count（未知）",missing=True)
 try:
  if metric not in ('all','followers','reviews_followers'):raise ValueError('skip followers')
  followers=fetch_followers(aid)
  if followers is None:issue('关注人数','公开官方游戏组未提供可核验成员数',missing=True)
 except Stopped:raise
 except Exception as ex:
  if metric in ('all','followers','reviews_followers'):issue('关注人数',ex)
 stamp=now()
 with db() as c:
  # Keep requested metrics and actual outcomes separately from observations.
  c.execute('INSERT INTO sample_attempts(id,ts,metric,issues) VALUES (?,?,?,?)',(aid,stamp,metric,json.dumps(issues,ensure_ascii=False)))
  if any(v is not None for v in (a,d,players,followers)):
   p=c.execute('SELECT price FROM games WHERE id=?',(aid,)).fetchone(); c.execute('INSERT INTO snapshots VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(id,ts) DO UPDATE SET reviews=coalesce(excluded.reviews,reviews),positive=coalesce(excluded.positive,positive),cnreviews=coalesce(excluded.cnreviews,cnreviews),cnpositive=coalesce(excluded.cnpositive,cnpositive),players=coalesce(excluded.players,players),followers=coalesce(excluded.followers,followers),price=coalesce(excluded.price,price)',(aid,stamp,a,b,d,e,players,followers,p[0] if p else None))
 return issues,any(v is not None for v in (a,d,players,followers))

def collect(pages=3, mode='full', workers=6, begin=None,end=None, selected=None,metric='all',scope='market',rule_id=None,publisher=None,developer=None,trigger="manual",task_name=None,task_scope=None):
 if not lock.acquire(False):return
 ts=now();
 with db() as c:
  while c.execute('SELECT 1 FROM runs WHERE ts=?',(ts,)).fetchone():time.sleep(0.2);ts=now()
 with db() as c:
  rule=c.execute('SELECT name,scope FROM rules WHERE id=?',(rule_id,)).fetchone() if rule_id is not None else None
 task_name=task_name or (rule['name'] if rule else ('发行商：'+publisher if publisher else '开发商：'+developer if developer else '指定日期完整采集' if scope=='date' and mode=='full' else '指定日期动态刷新' if scope=='date' and mode=='dynamic' else '指定日期新品发现' if scope=='date' else '手动指定游戏' if selected is not None else '市场采集'))
 task_scope=task_scope or (rule['scope'] if rule else 'manual_date_discovery' if scope=='date' and mode!='dynamic' else scope)
 scan_begin=(dt.date.fromisoformat(begin)-dt.timedelta(days=1)).isoformat() if mode=='discover' and scope=='date' and begin==today() else begin
 started=time.monotonic(); errors=[]; facts={}; status.update(task_zone=ZONE,release_warnings=[],search_warnings=[],task_name=task_name,task_scope=task_scope,trigger=trigger,workers=workers,rule_id=rule_id,target_begin=begin,target_end=end,running=True,message='正在发现游戏',done=0,total=0,success=0,partial=0,unavailable=0,retry=0,failed=0,skipped=0,issue_counts={'unavailable':0,'retry':0,'error':0},speed=0,eta=None,discovered=0,today_count=0,range_count=0,started=ts,finished=None,day=begin if scope=='date' else None,discovery_errors=0,auto_retries=0)
 def task(aid):
  check_stop()
  with db() as c: existing=c.execute('SELECT * FROM games WHERE id=?',(aid,)).fetchone(); last=c.execute('SELECT * FROM snapshots WHERE id=? ORDER BY ts DESC LIMIT 1',(aid,)).fetchone()
  company=publisher or developer; field='publishers' if publisher else 'developers'
  if company:
   raw=js('https://store.steampowered.com/api/appdetails',appids=aid,cc='CN',l='english').get(str(aid),{}).get('data',{})
   if not raw:raise ValueError('无法验证发行商归属：appdetails 缺失')
   if company.casefold() not in [x.casefold() for x in raw.get(field,[])]:return 'skipped',[]
  if mode in ('discover','upcoming_daily'):
   # Discovery: new AppIDs get a full record. Existing released games are never
   # re-scraped here. Known upcoming games get one lightweight status request.
   if existing and not existing['upcoming']:return 'skipped',[]
   actual_metric='followers'
   if existing:
    en=js('https://store.steampowered.com/api/appdetails',appids=aid,cc='CN',l='english').get(str(aid),{})
    en=en.get('data') if en.get('success') else None
    if not en or en.get('type')!='game':raise ValueError('无法核验游戏发售状态，保留原资料')
    rd=en.get('release_date',{}); rv=release_values(rd,release_fact(aid,facts)); planned=rv[0] or existing['released']
    if not isinstance(rd.get('coming_soon'),bool):raise ValueError('发售状态字段缺失，保留原资料')
    if not rd['coming_soon']:
     # Keep transition atomic with full metadata; retry the existing upcoming title on later scans if full request fails.
     if not details(aid,en=en,facts=facts):return 'skipped',[]
     actual_metric='all'
    else:
     with db() as c:
      if rv[2] or rv[4] or existing['release_raw']!=rv[1] or not existing['release_utc']:
       c.execute('UPDATE games SET released=?,release_raw=?,release_utc=?,release_precision=?,release_checked=? WHERE id=?',(planned,*rv[1:],aid))
     # Discovery of known planned titles is status-only; daily upcoming rule owns followers.
     if mode=='discover':return 'success',[]
   else:
    if mode=='upcoming_daily':return 'skipped',[]
    if not details(aid,scan_begin if mode=='discover' else begin,end,facts=facts):return 'skipped',[]
    with db() as c:g=c.execute('SELECT upcoming FROM games WHERE id=?',(aid,)).fetchone()
    actual_metric='followers' if g['upcoming'] else 'all'
   issues,valid=snapshot(aid,actual_metric)
   kinds={k for k,_ in issues}
   if not issues:return 'success',[]
   if valid:return ('success' if kinds=={'unavailable'} else 'partial'),issues
   if kinds=={'unavailable'}:return 'unavailable',issues
   return ('retry' if 'retry' in kinds else 'failed'),issues
  if mode=='dynamic' and not existing:return 'skipped',[]
  if metric=='details' or mode=='full' or not existing or (mode!='dynamic' and scope=='date' and existing['upcoming'] and (existing['released']<=today() or local_day(existing['updated'])!=today())):
   if not details(aid,begin if scope=='date' and not (existing and existing['upcoming']) else None,end,facts=facts):return 'skipped',[]
  elif mode=='incremental' and last and local_day(last['ts'])==today() and all(last[k] is not None for k in ('reviews','cnreviews','players')):return 'skipped',[]
  if begin and scope=='date':
   with db() as c: g=c.execute('SELECT released,upcoming FROM games WHERE id=?',(aid,)).fetchone()
   if not g or not begin<=g['released']<=end:return 'skipped',[]
  if company:
   with db() as c:g=c.execute('SELECT '+field+' FROM games WHERE id=?',(aid,)).fetchone()
   if not g or company.casefold() not in [x.casefold() for x in g[0].split(' | ')]:return 'skipped',[]
  with db() as c: release=c.execute('SELECT upcoming FROM games WHERE id=?',(aid,)).fetchone()
  if metric=='details':return 'success',[]
  if release and release[0] and metric not in ('all','followers','reviews_followers'):return 'skipped',[]
  issues,valid=snapshot(aid,'followers' if release and release[0] else metric)
  if not issues:return 'success',[]
  kinds={k for k,_ in issues}
  if valid:return ('success' if kinds=={'unavailable'} else 'partial'),issues
  if kinds=={'unavailable'}:return 'unavailable',issues
  if 'retry' in kinds:return 'retry',issues
  return 'failed',issues
 try:
  with db() as c:c.execute('INSERT INTO runs(ts,finished,summary,task_name,task_scope,trigger,rule_id,metric,workers,target_begin,target_end,result,task_zone) VALUES (?,NULL,?,?,?,?,?,?,?,?,?,?,?)',(ts,'运行中',task_name,task_scope,trigger,rule_id,metric,workers,begin,end,'running',ZONE))
  ids=set(); priority=[]
  if publisher or developer: selected=company_ids(publisher or developer,'publisher' if publisher else 'developer'); status['discovered']=len(selected)
  if mode=='dynamic' and selected is None and scope=='date':
   with db() as c:selected=[r[0] for r in c.execute('SELECT id FROM games WHERE released BETWEEN ? AND ?',(begin,end))]
  kinds=[] if selected is not None else ([('new',pages)] if end<today() else [('upcoming',pages)] if begin>today() else [('new',pages),('upcoming',pages)]) if scope=='date' else [('new',pages),('upcoming',pages),('hot',1),('topsellers',1)]
  if mode=='discover' and selected is None:
   kinds=[('new',pages),('upcoming',pages)] if begin==today() else [('new',pages)] if begin<today() else [('upcoming',pages)]
  if mode=='discover' and selected is None and begin==today():
   kinds.extend([('hot',1),('topsellers',1)])
  for kind,n in kinds:
   try:
    found=search_ids(kind,n,scan_begin,end) if scope=='date' and kind not in ('hot','topsellers') else search_ids(kind,n)
    if kind not in ('hot','topsellers') or scope!='date':
     status['discovered']+=sum(a not in ids for a in found); priority.extend(a for a in found if a not in ids); ids.update(found)
    if kind in ('hot','topsellers') and found:
     with db() as c:c.executemany('INSERT OR REPLACE INTO ranks VALUES (?,?,?,?)',[(a,ts,kind,i+1) for i,a in enumerate(found)])
   except Stopped:raise
   except Exception as e:
    status['discovery_errors']+=1;errors.append('[发现异常] '+kind+': '+reason(e))
  if selected is not None:ids.update(selected)
  # Batch backfill legacy releases on discovery, including previously misdated records.
  if mode!='dynamic' or metric=='details':
   with db() as c:
    legacy=[r[0] for r in c.execute('SELECT id FROM games WHERE release_checked IS NULL')] if scope=='date' and mode in ('full','discover') else []
   attempted=set(priority+sorted(ids)+legacy);facts.update(fetch_release_facts(list(dict.fromkeys(priority+sorted(ids)+legacy))))
   reconcile_release_facts(facts)
  if status.get('search_warnings'):errors.extend(status['search_warnings'])
  if scope=='date' and selected is None:
   with db() as c:ids.update(r[0] for r in c.execute('SELECT id FROM games WHERE released BETWEEN ? AND ?',(scan_begin,end)))
  elif selected is None:
   with db() as c:ids.update(r[0] for r in c.execute('SELECT id FROM games WHERE released>=? AND upcoming=0 UNION SELECT id FROM watch',((dt.date.fromisoformat(today())-dt.timedelta(days=90)).isoformat(),)))
  if mode=='discover':
   with db() as c:
    known={r['id']:dict(r) for r in c.execute('SELECT id,upcoming,released FROM games')}
   ids={a for a in ids if a not in known or (begin<=today() and known[a]['upcoming'])}
   priority=[a for a in priority if a in ids]
  if scope=='date' and mode in ('refresh','full','discover') and begin<=today()<=end:
   # Recheck already-known releases for this date before other candidates. A planned date alone never means released.
   with db() as c:due=[r[0] for r in c.execute("SELECT id FROM games WHERE upcoming=1 AND released BETWEEN ? AND ? ORDER BY released,id",(scan_begin,today()))]
   ids.update(due);priority=list(dict.fromkeys(due+priority))
  order=priority+sorted(ids-set(priority)); status['total']=len(order)
  if mode!='dynamic' or metric=='details':
   extra=[a for a in order if a not in attempted]
   facts.update(fetch_release_facts(extra));reconcile_release_facts(facts)
  if status.get('release_warnings'):errors.extend(status['release_warnings']);status['discovery_errors']+=len(status['release_warnings'])
  with ThreadPoolExecutor(max_workers=workers) as pool:
   futures={pool.submit(task,aid):aid for aid in order}
   for f in as_completed(futures):
    aid=futures[f]
    if stop_event.is_set():
     for pending in futures:pending.cancel()
    if f.cancelled():continue
    try:
     outcome,issues=f.result();status[outcome]+=1
     if outcome=='success' and not any(k!='unavailable' for k,_ in issues) and mode not in ('discover','upcoming_daily'):clear_retry(aid,metric)
     if outcome in ('retry','failed','partial') and any(k!='unavailable' for k,_ in issues):remember_retry(aid,mode,'all' if mode in ('discover','upcoming_daily') else metric)
     for kind,msg in issues:
      status['issue_counts'][kind]+=1;errors.append(f'{aid}: '+{'unavailable':'[数据未知/未识别] ','retry':'[待重试] ','error':'[接口异常] '}[kind]+msg)
     status['errors']=errors[-90:]
    except Stopped:continue
    except Exception as e:
     transient=isinstance(e,(requests.Timeout,requests.ConnectionError)) or isinstance(e,requests.HTTPError) and (e.response.status_code==429 or e.response.status_code>=500)
     kind='retry' if transient else 'error';status['issue_counts'][kind]+=1;status['retry' if transient else 'failed']+=1
     remember_retry(aid,mode,'all' if mode in ('discover','upcoming_daily') else metric)
     errors.append(f'{aid}: '+('[待重试] ' if transient else '[接口异常] ')+reason(e));status['errors']=errors[-90:]
    with db() as c:
     status['today_count']=c.execute('SELECT count(*) FROM games WHERE upcoming=0 AND released=?',(today(),)).fetchone()[0]
     status['range_count']=c.execute('SELECT count(*) FROM games WHERE upcoming=0 AND released BETWEEN ? AND ?',(begin or today(),end or today())).fetchone()[0]
    status['done']+=1; elapsed=max(1,time.monotonic()-started); speed=status['done']/elapsed
    status.update(message=f'已处理 AppID {aid} · {workers}线程',speed=round(speed*60,1),eta=round((len(order)-status['done'])/speed))
 except Stopped:pass
 except Exception as e:status['discovery_errors']+=1;errors.append('[任务异常] '+reason(e))
 finally:
  with db() as c:
   status['today_count']=c.execute('SELECT count(*) FROM games WHERE upcoming=0 AND released=?',(today(),)).fetchone()[0]
   status['range_count']=c.execute('SELECT count(*) FROM games WHERE upcoming=0 AND released BETWEEN ? AND ?',(begin or today(),end or today())).fetchone()[0]
  msg=f'{"已停止" if stop_event.is_set() else ("完成（新品发现有异常）" if status["discovery_errors"] else "完成")}：处理 {status["done"]}/{status["total"]}，成功 {status["success"]}，部分成功 {status["partial"]}，数据未知 {status["unavailable"]}，待重试 {status["retry"]}，失败 {status["failed"]}，跳过 {status["skipped"]}'
  potential_msg='';potential_failed=False
  # The evaluation reads only committed local snapshots; even a stopped task may have saved valid data.
  try:
   from radar16 import refresh_after_collection
   status.update(message='采集已结束，正在刷新潜力游戏雷达…',eta=0,stopping=False,errors=errors[-90:])
   report=refresh_after_collection(task_name,ts,stop_event.is_set())
   potential_failed=report['state']=='failed'
   potential_msg='；潜力雷达'+{'updated':'已刷新','unchanged':'无需刷新','failed':'刷新失败：'+report['message']}[report['state']]
   if potential_failed:errors.append('[潜力雷达刷新] '+report['message'])
  except Exception as e:
   potential_failed=True;potential_msg='；潜力雷达刷新失败：'+reason(e)
   errors.append('[潜力雷达刷新] '+reason(e))
  msg+=potential_msg
  status.update(message=msg,eta=0,finished=now(),stopping=False,errors=errors[-90:])
  try:
   result='stopped' if stop_event.is_set() else 'partial' if potential_failed or status['discovery_errors'] or status['retry'] or status['failed'] or status['partial'] else 'complete'
   with db() as c:c.execute('UPDATE runs SET finished=?,summary=?,result=?,counts=? WHERE ts=?',(now(),msg+'\n'+'\n'.join(errors),result,json.dumps({k:status.get(k,0) for k in ('done','total','success','partial','unavailable','retry','failed','skipped','discovered','discovery_errors','auto_retries')}),ts))
  finally:
   if rule_id is not None:
    with db() as c:c.execute('UPDATE rules SET last_run=? WHERE id=?',(now(),rule_id))
   status['running']=False;lock.release()
def start(pages=3,mode='incremental',workers=6,**kwargs):
 with rate_lock:
  if status['running']:return False
  if not taskqueue171.in_worker():stop_event.clear()
  status.update(running=True,message='正在启动任务',errors=[],stopping=False)
 if taskqueue171.in_worker():
  collect(pages,mode,workers,**kwargs);return True
 threading.Thread(target=collect,args=(pages,mode,workers),kwargs=kwargs,daemon=True).start();return True
def scheduler():
 from radar16 import run_scheduler
 run_scheduler()
SQL='''SELECT g.*,(SELECT reviews FROM snapshots z WHERE z.id=g.id AND z.reviews IS NOT NULL AND z.reviews IS NOT NULL AND z.positive IS NOT NULL ORDER BY z.ts DESC LIMIT 1) AS reviews,(SELECT positive FROM snapshots z WHERE z.id=g.id AND z.reviews IS NOT NULL AND z.positive IS NOT NULL ORDER BY z.ts DESC LIMIT 1) AS positive,(SELECT cnreviews FROM snapshots z WHERE z.id=g.id AND z.cnreviews IS NOT NULL AND z.cnreviews IS NOT NULL AND z.cnpositive IS NOT NULL ORDER BY z.ts DESC LIMIT 1) AS cnreviews,(SELECT cnpositive FROM snapshots z WHERE z.id=g.id AND z.cnreviews IS NOT NULL AND z.cnpositive IS NOT NULL ORDER BY z.ts DESC LIMIT 1) AS cnpositive,(SELECT players FROM snapshots z WHERE z.id=g.id AND z.players IS NOT NULL ORDER BY z.ts DESC LIMIT 1) AS players,(SELECT followers FROM snapshots z WHERE z.id=g.id AND z.followers IS NOT NULL ORDER BY z.ts DESC LIMIT 1) AS followers,(SELECT ts FROM snapshots z WHERE z.id=g.id AND z.reviews IS NOT NULL AND z.reviews IS NOT NULL AND z.positive IS NOT NULL ORDER BY z.ts DESC LIMIT 1) AS reviews_ts,(SELECT ts FROM snapshots z WHERE z.id=g.id AND z.cnreviews IS NOT NULL AND z.cnreviews IS NOT NULL AND z.cnpositive IS NOT NULL ORDER BY z.ts DESC LIMIT 1) AS cnreviews_ts,(SELECT ts FROM snapshots z WHERE z.id=g.id AND z.players IS NOT NULL ORDER BY z.ts DESC LIMIT 1) AS players_ts,(SELECT ts FROM snapshots z WHERE z.id=g.id AND z.followers IS NOT NULL ORDER BY z.ts DESC LIMIT 1) AS followers_ts,s.ts AS sampled, w.grp, w.note, (SELECT reviews FROM snapshots z WHERE z.id=g.id AND z.reviews IS NOT NULL AND local_day(z.ts)<local_day((SELECT max(ts) FROM snapshots y WHERE y.id=g.id AND y.reviews IS NOT NULL)) ORDER BY z.ts DESC LIMIT 1) AS prev, (SELECT rank FROM ranks r WHERE r.id=g.id AND r.kind='hot' AND r.ts=(SELECT max(ts) FROM ranks WHERE kind='hot')) AS hotrank,(SELECT rank FROM ranks r WHERE r.id=g.id AND r.kind='topsellers' AND r.ts=(SELECT max(ts) FROM ranks WHERE kind='topsellers')) AS sellrank FROM games g LEFT JOIN snapshots s ON s.id=g.id AND s.ts=(SELECT max(ts) FROM snapshots WHERE id=g.id) LEFT JOIN watch w ON w.id=g.id'''
TAG_MAP={'Indie': '独立', 'Action': '动作', 'Adventure': '冒险', 'Casual': '休闲', 'Simulation': '模拟', 'Strategy': '策略', 'RPG': '角色扮演', 'Early Access': '抢先体验', 'Free to Play': '免费游玩', 'Singleplayer': '单人', 'Multiplayer': '多人', 'Co-op': '合作', 'Online Co-Op': '在线合作', 'Local Co-Op': '本地合作', '2D': '2D', '3D': '3D', 'Pixel Graphics': '像素画风', 'Visual Novel': '视觉小说', 'Story Rich': '剧情丰富', 'Horror': '恐怖', 'Psychological Horror': '心理恐怖', 'Puzzle': '解谜', 'Platformer': '平台跳跃', 'Roguelike': '类 Rogue', 'Roguelite': '轻度 Rogue', 'Action Roguelike': '动作肉鸽', 'Deckbuilding': '牌组构建', 'Card Game': '卡牌游戏', 'Turn-Based': '回合制', 'Turn-Based Strategy': '回合制策略', 'Management': '管理', 'City Builder': '城市建造', 'Building': '建造', 'Survival': '生存', 'Open World': '开放世界', 'Sandbox': '沙盒', 'Exploration': '探索', 'Relaxing': '放松', 'Cute': '可爱', 'Anime': '动漫', 'Female Protagonist': '女性主角', 'Male Protagonist': '男性主角', 'First-Person': '第一人称', 'Third Person': '第三人称', 'FPS': '第一人称射击', 'Shooter': '射击', 'Bullet Hell': '弹幕射击', 'Metroidvania': '类银河战士恶魔城', 'Souls-like': '类魂', 'Dating Sim': '恋爱模拟', 'LGBTQ+': 'LGBTQ+', 'Choices Matter': '选择取向', 'Multiple Endings': '多结局', 'Atmospheric': '氛围感', 'Mystery': '悬疑', 'Detective': '侦探', 'Comedy': '喜剧', 'Dark Fantasy': '黑暗奇幻', 'Fantasy': '奇幻', 'Sci-fi': '科幻', 'Science Fiction': '科幻', 'Crafting': '制作', 'Farming Sim': '农场模拟', 'Life Sim': '生活模拟', 'Sports': '体育', 'Racing': '竞速', 'Education': '教育', 'Massively Multiplayer': '大型多人在线', 'Tower Defense': '塔防', 'Auto Battler': '自走棋', 'Rhythm': '节奏', 'Music': '音乐', 'Point & Click': '点击式冒险', 'Hidden Object': '隐藏物体', 'Precision Platformer': '精准平台跳跃', 'Action-Adventure': '动作冒险', 'Hack and Slash': '砍杀', "Beat 'em up": '清版动作', 'Party Game': '派对游戏', 'Board Game': '桌游', 'Tabletop': '桌面游戏', 'Controller': '手柄', 'Family Friendly': '适合家庭', 'Funny': '搞笑', 'Difficult': '困难', 'Great Soundtrack': '优秀原声', 'Retro': '复古', 'Minimalist': '极简主义', 'Physics': '物理', 'Colorful': '色彩丰富', 'Hand-drawn': '手绘', 'Stylized': '风格化', 'Realistic': '写实', 'PvP': '玩家对战', 'PvE': '玩家对环境', 'Online PvP': '在线对战', 'Local Multiplayer': '本地多人', 'Split Screen': '分屏', 'Remote Play Together': '远程同乐', 'Steam Achievements': 'Steam 成就', 'Steam Cloud': 'Steam 云存档', 'Full controller support': '完全支持手柄', 'Partial Controller Support': '部分支持手柄', 'Single-player': '单人', 'Multi-player': '多人', 'Co-op Campaign': '合作战役', 'Interactive Fiction': '互动小说', 'Text-Based': '文字游戏', 'Walking Simulator': '步行模拟', 'Survival Horror': '生存恐怖', 'Tactical': '战术', 'Tactical RPG': '战术角色扮演', 'JRPG': '日式角色扮演', 'CRPG': '电脑角色扮演', 'Action RPG': '动作角色扮演', 'Loot': '刷宝', 'Procedural Generation': '程序生成', 'Isometric': '等距视角', 'Top-Down': '俯视', 'Top-Down Shooter': '俯视射击', 'Side Scroller': '横版卷轴', '2D Platformer': '2D 平台跳跃', '3D Platformer': '3D 平台跳跃', 'Puzzle Platformer': '解谜平台跳跃', 'Resource Management': '资源管理', 'Economy': '经济', 'Automation': '自动化', 'Base Building': '基地建造', 'Colony Sim': '殖民地模拟', 'Immersive Sim': '沉浸式模拟', 'Time Management': '时间管理', 'Idle': '放置', 'Clicker': '点击游戏', 'Incremental': '增量游戏', 'Trading Card Game': '集换式卡牌', 'Card Battler': '卡牌对战', 'Roguelike Deckbuilder': '肉鸽牌组构建', 'Creature Collector': '生物收集', 'Character Customization': '角色自定义', 'Character Action Game': '角色动作游戏', 'Narration': '旁白', 'Romance': '浪漫', 'Drama': '戏剧', 'Emotional': '情感', 'Psychological': '心理', 'Surreal': '超现实', 'Dark': '黑暗', 'Gore': '血腥', 'Violent': '暴力', 'Zombies': '僵尸', 'Space': '太空', 'Cyberpunk': '赛博朋克', 'Post-apocalyptic': '末日后', 'Medieval': '中世纪', 'Historical': '历史', 'World War II': '二战', 'Military': '军事', 'War': '战争', 'Stealth': '潜行', 'Fishing': '钓鱼', 'Cooking': '烹饪', 'Cats': '猫', 'Dogs': '狗', 'Dinosaurs': '恐龙', 'Robots': '机器人', 'Magic': '魔法', 'Dragons': '龙', 'Nudity': '裸露', 'Sexual Content': '成人内容', 'Mature': '成人向', 'VR': '虚拟现实', 'Moddable': '可模组化', 'Level Editor': '关卡编辑器', 'Replay Value': '重玩价值', 'Short': '短篇', 'Linear': '线性', 'Nonlinear': '非线性', 'Fast-Paced': '快节奏', 'Arcade': '街机', 'Score Attack': '分数挑战', 'Time Attack': '计时挑战', 'Competitive': '竞技', 'Asynchronous Multiplayer': '异步多人', '4 Player Local': '四人本地', 'Local Co-op': '本地合作', 'Online Co-op': '在线合作'}
def translate_tags(value):return ' | '.join(TAG_MAP.get(t,t) for t in (value or '').split(' | '))
app.jinja_env.filters['zh_tags']=translate_tags
app.jinja_env.filters['chinese_tag_name']=lambda tag: chinese_tag_name(tag,translate_tags)
def release_time(t,zone=None):
 try:return chosen_time(dt.datetime.fromtimestamp(int(t),dt.timezone.utc).isoformat(),zone).strftime('%Y-%m-%d %H:%M:%S %z') if t else None
 except (ValueError,TypeError,OverflowError,OSError):return None
app.jinja_env.filters['release_time']=release_time
def rows():
 with db() as c:out=[dict(x) for x in c.execute(SQL)]
 for x in out:
  x['growth']=x['reviews']-x['prev'] if x['reviews'] is not None and x['prev'] is not None else None;x['rate']=round(x['positive']/x['reviews']*100,1) if x['reviews'] and x['positive'] is not None else None;x['cnshare']=round(x['cnreviews']/x['reviews']*100,1) if x['reviews'] and x['cnreviews'] is not None else None
 return out
def release_default(view):
 if view not in ('overview','all'):return 'all'
 with db() as c:r=c.execute('SELECT value FROM settings WHERE key=?',('release_default_'+view,)).fetchone()
 return r[0] if r and r[0] in ('all','released','upcoming') else 'all'
def release_filter(a,view):
 val=a.get('release_status',release_default(view))
 return val if val in ('all','released','upcoming') else 'all'
@app.post('/release-default')
def save_release_default():
 with db() as c:
  for view in ('overview','all'):
   val=request.form.get(view)
   if val in ('all','released','upcoming'):c.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',('release_default_'+view,val))
 target=request.form.get('return_view','settings')
 return redirect(url_for('home',view=target if target in ('overview','all','settings') else 'settings'))
def filtered(rs, a):
 v=a.get('view','overview'); q=a.get('q','').strip().casefold(); group=a.get('group',''); field=a.get('field','genres'); field=field if field in ['genres','tags','developers','publishers','grp'] else 'genres'; begin=a.get('begin','');end=a.get('end','');
 rs=[x for x in rs if (not q or q in ((x.get(v) or '').casefold() if v in ('developers','publishers') else (x['name']+' '+x['english']+' '+str(x['id'])).casefold())) and (not group or group in (x.get(field) or '').split(' | ')) and (not begin or begin<=x['released']<= '9999-99-99' and re.fullmatch(r'\d{4}-\d{2}-\d{2}',x['released'])) and (not end or x['released']<=end and re.fullmatch(r'\d{4}-\d{2}-\d{2}',x['released']))]
 if v in ('overview','all'):
  selected_status=release_filter(a,v)
  if selected_status=='released':rs=[x for x in rs if not x['upcoming']]
  elif selected_status=='upcoming':rs=[x for x in rs if x['upcoming']]
 if v=='new':rs=[x for x in rs if not x['upcoming']]
 if v=='cn':rs=[x for x in rs if not x['upcoming'] and x['cn']]
 if v=='upcoming':rs=[x for x in rs if x['upcoming']]
 if v=='watch':rs=[x for x in rs if x['grp'] is not None]
 if v=='hot':
  day=a.get('begin') or today(); rs=[x for x in rs if not x['upcoming'] and x['released']==day]
 if v=='self':rs=[x for x in rs if x['developers'] and x['developers']==x['publishers']]
 if a.get('lang')=='cn':rs=[x for x in rs if x['cn']]
 if a.get('lang')=='no':rs=[x for x in rs if not x['cn']]
 k=a.get('sort','reviews' if v=='hot' else 'released'); k=k if k in ('released','reviews','players','growth','cnreviews','rate','price','cnshare','name','cn','sampled','followers','hotrank','sellrank','discount','us','tw') else 'released'
 if k=='released':return release_order(rs,a.get('dir','asc' if v=='upcoming' else 'desc')=='asc')
 valid=lambda x:x[k] is not None
 present=[x for x in rs if valid(x)]; missing=[x for x in rs if not valid(x)];present.sort(key=lambda x:x[k],reverse=a.get('dir','desc')!='asc');return present+missing

@app.route('/')
def home():
 v=request.args.get('view','overview');
 if v=='opportunity':return redirect('/?view=all')
 if v=='potential':return potential_page()
 if v=='reports':
  import date_report,sys
  return date_report.show(sys.modules[__name__])
 rs=rows(); stats=[('今日新品',sum(x['released']==today() and not x['upcoming'] for x in rs),{'view':'new','begin':today(),'end':today()}),('今日简中新品',sum(x['released']==today() and not x['upcoming'] and x['cn'] for x in rs),{'view':'cn','begin':today(),'end':today()}),('已收录游戏',len(rs),{'view':'all','release_status':'all'}),('即将发售',sum(x['upcoming'] for x in rs),{'view':'upcoming'}),('竞品关注',sum(x['grp'] is not None for x in rs),{'view':'watch'})]; groups=[]
 if v in ('genres','tags','developers','publishers','reports'):
  field=v if v!='reports' else 'released'; counts={}
  for x in filtered(rs,request.args):
   for g in dict.fromkeys((x[field] or '').split(' | ')):
    if g and (v not in ('developers','publishers') or request.args.get('q','').strip().casefold() in g.casefold()):counts.setdefault(g,[]).append(x)
  import statistics
  for g,items in counts.items():
   vals=[x['reviews'] for x in items if x['reviews'] is not None]; groups.append((g,len(items),sum(x['cn'] for x in items),statistics.median(vals) if vals else None))
  if v in ('publishers','developers'):
   with db() as c:
    for r in c.execute('SELECT name FROM '+('publisher_registry' if v=='publishers' else 'developer_registry')):
     if r[0] not in counts and request.args.get('q','').strip().casefold() in r[0].casefold():groups.append((r[0],0,0,None))
  groups.sort(key=lambda x:x[1],reverse=True)
 result=filtered(rs,request.args); hot_tags=rank_hot_tags(result,dt.datetime.fromisoformat(now())) if v=='tags' else []; focus_day=request.args.get('begin') or today(); focus=[x for x in rs if x['released']==focus_day]; focus_stats={'day':focus_day,'released':sum(not x['upcoming'] for x in focus),'upcoming':sum(bool(x['upcoming']) for x in focus),'cn_released':sum(not x['upcoming'] and bool(x['cn']) for x in focus),'cn_upcoming':sum(bool(x['upcoming']) and bool(x['cn']) for x in focus)};page=max(1,request.args.get('page',1,type=int)); return render_template('index.html',v=v,stats=stats,groups=groups,hot_tags=hot_tags,items=result[(page-1)*50:page*50],total=len(result),page=page,today=today(),focus_stats=focus_stats,release_status=release_filter(request.args,v),release_defaults={k:release_default(k) for k in ('overview','all')})
@app.route('/game/<int:aid>')
def game(aid):
 x=next((x for x in rows() if x['id']==aid),None)
 if not x:return '尚未收录',404
 with db() as c:
  history=[dict(r) for r in c.execute('SELECT * FROM snapshots WHERE id=? ORDER BY ts DESC',(aid,))]
  attempts=[dict(r) for r in c.execute('SELECT ts,metric,issues FROM sample_attempts WHERE id=? ORDER BY seq DESC LIMIT 30',(aid,))]
 for attempt in attempts:attempt['issues']=json.loads(attempt['issues'])
 import sample_history
 import sample_retention
 with db() as c:
  c.execute(sample_retention.SCHEMA)
  c.execute(sample_retention.MAXIMA_SCHEMA)
  archived={r[0] for r in c.execute('SELECT day FROM compacted_snapshot_days WHERE id=?',(aid,))}
  maxima={r['day']:dict(r) for r in c.execute('SELECT * FROM snapshot_day_maxima WHERE id=?',(aid,))}
 history_days=sample_history.groups(history,archived,sample_history.today().isoformat(),maxima)
 return render_template('game.html',history_days=history_days,g=x,history=history,effective=sample_view(history),attempts=attempts,metric_names={'all':'全部动态指标','players':'仅在线人数','reviews':'仅评价','followers':'仅关注人数','reviews_followers':'评价及关注人数'})
@app.post('/watch/<int:aid>')
def watch(aid):
 with db() as c:
  if request.form.get('remove'):c.execute('DELETE FROM watch WHERE id=?',(aid,))
  else:c.execute('INSERT OR REPLACE INTO watch VALUES (?,?,?)',(aid,request.form.get('grp') or '默认分组',request.form.get('note','')))
 return redirect(url_for('game',aid=aid))
@app.post('/stop')
def stop():
 with taskqueue171.GUARD:
  auto_hold.set();stop_event.set();status.update(stopping=True,message='正在停止；等待已发出的网络请求结束')
 return jsonify(ok=True)
@app.post('/resume-auto')
def resume_auto():
 auto_hold.clear();return redirect('/?view=settings')
@app.post('/collect')
def run():
 day=request.form.get('day') or today()
 try:day=dt.date.fromisoformat(day).isoformat()
 except ValueError:return '日期无效',400
 mode=request.form.get('mode','full')
 if mode not in ('full','dynamic','discover'):return '采集模式无效',400
 if not start(max(1,min(300,request.form.get('pages',30,type=int))),mode,max(1,min(6,request.form.get('workers',6,type=int))),begin=day,end=day,scope='date'):return '已有任务运行，请先停止或等待完成',409
 return redirect(url_for('home',view='settings',day=day))
@app.post('/game/<int:aid>/refresh')
def refresh_game(aid):
 with db() as c:
  if not c.execute('SELECT id FROM games WHERE id=?',(aid,)).fetchone():return '尚未收录',404
 if not start(1,'full',6,selected=[aid],metric='all'):return jsonify(ok=False,message='已有任务运行，请稍后重试'),409
 return jsonify(ok=True,message='已提交单游戏采样')
@app.post('/rules')
def add_rule():
 from flask import session
 f=request.form; at=f.get('at_time',''); lo=f.get('min_players',type=int);hi=f.get('max_players',type=int); scope=f.get('scope','released');metric=f.get('metric','all')
 if scope not in ('new','released','watch','all','today_new','future','due','recent7','recent30','upcoming','missing_followers','potential_daily','potential_weekly','today_players','today_metrics','tomorrow','upcoming_daily','recent7_players') or metric not in ('all','players','reviews','details','followers','reviews_followers') or (lo is not None and hi is not None and lo>hi) or any(x is not None and x<0 for x in (lo,hi)):return '规则参数无效',400
 if at and not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',at):return '时间无效',400
 if scope=='new':lo=hi=None
 with db() as c:c.execute('INSERT INTO rules(name,scope,metric,minutes,min_players,max_players,pages,workers,enabled,at_time,owner) VALUES (?,?,?,?,?,?,?,?,1,?,?)',(f.get('name') or '采集规则',scope,metric,max(5,min(43200,f.get('minutes',60,type=int))),lo,hi,max(1,min(300,f.get('pages',3,type=int))),max(1,min(6,f.get('workers',6,type=int))),at or None,session.get('radar_admin')))
 return redirect('/?view=settings')
@app.post('/rules/<int:rid>/<action>')
def change_rule(rid,action):
 with db() as c:
  if action=='delete':c.execute('DELETE FROM rules WHERE id=?',(rid,))
  elif action=='toggle':c.execute('UPDATE rules SET enabled=1-enabled WHERE id=?',(rid,))
 if action=='delete':taskqueue171.cancel_rule(rid)
 elif action=='toggle':
  with db() as c:r=c.execute('SELECT enabled FROM rules WHERE id=?',(rid,)).fetchone()
  if r and not r[0]:taskqueue171.cancel_rule(rid,auto_only=True)
 return redirect('/?view=settings')
@app.context_processor
def rule_context():
 with db() as c:rules=[dict(r) for r in c.execute('SELECT * FROM rules ORDER BY enabled DESC,id')]
 return dict(rules=rules)
@app.post('/timezone')
def timezone_setting():
 global ZONE
 zone=request.form.get('zone')
 if zone not in ('Asia/Shanghai','America/New_York'):return '时区无效',400
 with taskqueue171.GUARD,rate_lock:
  if status['running'] or taskqueue171.busy():return jsonify(ok=False,message='请先结束当前任务并清空等待队列，再切换时区'),409
  old=ZONE
  try:
   ZONE=zone
   with db() as c:
    c.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',('zone',zone))
    rezone_games(c)
    if old!=zone:c.execute("UPDATE rules SET last_run=NULL WHERE enabled=1 AND scope IN ('today_new','today_players','today_metrics','tomorrow','recent7_players','potential_daily','potential_weekly')")
  except Exception:
   ZONE=old;raise
 return redirect('/?view=settings')
@app.post('/settings')
def settings():
 with db() as c:c.executemany('INSERT OR REPLACE INTO settings VALUES (?,?)',[('auto',request.form.get('auto','0')),('pages',str(max(1,min(30,request.form.get('pages',3,type=int)))))])
 return redirect('/?view=settings')
@app.route('/status')
def state():
 with db() as c:
  r=[dict(x) for x in c.execute('SELECT * FROM runs ORDER BY ts DESC LIMIT 10')];s=dict(c.execute('SELECT key,value FROM settings').fetchall())
  recent=[dict(x) for x in c.execute("SELECT * FROM runs WHERE trigger='auto' ORDER BY ts DESC LIMIT 5")]
  per_rule={str(row[0]):[dict(x) for x in c.execute('SELECT * FROM runs WHERE rule_id=? ORDER BY ts DESC LIMIT 5',(row[0],))] for row in c.execute('SELECT id FROM rules')}
  discovery=c.execute("SELECT * FROM runs WHERE task_scope IN ('today_new','new','legacy_discovery','manual_date_discovery') AND (task_zone=? OR task_zone IS NULL AND ?='Asia/Shanghai') AND target_begin<=? AND target_end>=? ORDER BY ts DESC LIMIT 1",(ZONE,ZONE,today(),today())).fetchone()
  discovery=dict(discovery) if discovery else None
 with db() as c:n=c.execute('SELECT count(*) FROM games WHERE upcoming=0 AND released=?',(today(),)).fetchone()[0]
 day=request.args.get('day') or today()
 with db() as c: count=c.execute('SELECT count(*) FROM games WHERE upcoming=0 AND released=?',(day,)).fetchone()[0]
 with db() as c: upcoming=c.execute('SELECT count(*) FROM games WHERE upcoming=1 AND released=?',(day,)).fetchone()[0]
 st=dict(status)
 for k in ('started','finished'):st[k]=display_time(st.get(k))
 for run in r+recent+[x for rr in per_rule.values() for x in rr]+([discovery] if discovery else []):
  for k in ('ts','finished'):run[k]=display_time(run[k])
  run['task_zone_label']={'Asia/Shanghai':'北京时间','America/New_York':'美国东部时间'}.get(run.get('task_zone'),'原任务时区未记录')
 from radar16 import potential_status_data
 return jsonify(queue_running=taskqueue171.running(),potential=potential_status_data(),status=st,runs=r,recent_auto=recent,rule_history=per_rule,today_discovery=discovery,settings=s,today_count=n,selected_count=count,selected_upcoming=upcoming,beijing_date=today(),zone=zone_label(),auto_hold=auto_hold.is_set())
@app.route('/export')
def export():
 wb=Workbook();ws=wb.active;ws.title='游戏报表';keys=['id','name','english','released','cn','tw','price','us','discount','genres','tags','developers','publishers','reviews','rate','cnreviews','cnshare','players','growth','sampled','upcoming','release_raw','release_precision','release_utc'];ws.append(['AppID','游戏','英文名','发售日期','简中','繁中','中国区价格','美国区价格','折扣%','类型','标签','开发商','发行商','评价数','好评率%','简中评价','简中占比%','在线人数','评价增量','采样时间（'+zone_label()+'）','发售状态','Steam原始日期','发售日期精度','发售时间（'+zone_label()+'）']);
 for x in filtered(rows(),request.args):ws.append([translate_tags(x[k]) if k in ('tags','genres') else display_time(x[k]) if k=='sampled' else ('预计发售' if x[k] else '已发售') if k=='upcoming' else release_time(x[k]) if k=='release_utc' else x[k] for k in keys])
 for cell in ws[1]:cell.font=Font(bold=True,color='FFFFFF');cell.fill=PatternFill('solid',fgColor='244766')
 for col in ws.columns:ws.column_dimensions[col[0].column_letter].width=22
 ws.freeze_panes='C2';ws.auto_filter.ref=ws.dimensions;buf=io.BytesIO();wb.save(buf);buf.seek(0);return send_file(buf,as_attachment=True,download_name='Steam-market-'+today()+'.xlsx')
def publisher_ids(name):
 ids=[]; seen=set(); offset=0
 while True:
  check_stop();status['message']=f'正在扫描发行商 {name} · 已发现 {len(ids)} 款'
  raw=js('https://store.steampowered.com/search/results/',publisher=name,start=offset,count=50,infinite=1,category1=998,cc='CN',l='english',ignore_preferences=1)
  if 'results_html' not in raw:raise ValueError('发行商搜索响应缺少 results_html')
  links=BeautifulSoup(raw['results_html'],'html.parser').select('a.search_result_row'); fresh=0
  for a in links:
   aid=a.get('data-ds-appid','')
   if aid.isdigit() and int(aid) not in seen:seen.add(int(aid));ids.append(int(aid));fresh+=1
  if not links or len(links)<50 or (raw.get('total_count') is not None and offset+len(links)>=int(raw['total_count'])):break
  if not fresh:raise ValueError('发行商搜索分页重复，无法确认已扫描全部')
  offset+=50
  if offset>=50000:raise ValueError('达到安全分页上限，无法确认全部作品')
 return ids

def verify_publisher(link, choice=''):
 u=urlsplit(link.strip()); path=u.path.strip('/').split('/')
 if u.scheme!='https' or u.netloc!='store.steampowered.com':raise ValueError('请输入 https://store.steampowered.com 的官方链接')
 if len(path)>=2 and path[0]=='app' and path[1].isdigit():
  aid=int(path[1]); d=js('https://store.steampowered.com/api/appdetails',appids=aid,cc='CN',l='english').get(str(aid),{}).get('data',{})
  names=d.get('publishers',[])
  if not names:raise ValueError('该游戏没有可验证的发行商')
  if choice and choice not in names:raise ValueError('指定名称不属于该游戏的官方发行商；可选：'+ ' / '.join(names))
  if len(names)>1 and not choice:raise ValueError('该游戏有多家发行商，请填写其中一家准确名称：'+' / '.join(names))
  return choice or names[0],f'https://store.steampowered.com/app/{aid}/',aid
 if len(path)>=2 and path[0] in ('publisher','pub','developer','dev','curator') or path[0]=='search':
  # Creator pages may represent multiple companies; require an exact publisher and verify against a game.
  name=choice or parse_qs(u.query).get('publisher',[''])[0]
  if not name:raise ValueError('主页可能包含多个品牌，请同时填写发行商准确名称；也可直接使用旗下游戏链接')
  r=get(link); final=urlsplit(r.url)
  if final.netloc!='store.steampowered.com':raise ValueError('主页未返回 Steam 商店页面')
  ids=publisher_ids(name)
  for aid in ids[:15]:
   d=js('https://store.steampowered.com/api/appdetails',appids=aid,cc='CN',l='english').get(str(aid),{}).get('data',{})
   if name in d.get('publishers',[]):
    page=get(f'https://store.steampowered.com/app/{aid}/',l='english').text
    from urllib.parse import urljoin
    links=BeautifulSoup(page,'html.parser').select('#publishers a')
    if path[0]=='search' and parse_qs(u.query).get('publisher',[''])[0]==name or any(urlsplit(urljoin('https://store.steampowered.com',a.get('href',''))).path.rstrip('/')==final.path.rstrip('/') for a in links):return name,link,aid
  raise ValueError('未能验证该主页与发行商名称的对应关系，请改用旗下游戏链接')
 raise ValueError('支持 Steam 游戏链接、发行商/开发商主页或发行商搜索链接')

@app.post('/publishers/add')
def add_publisher():
 if status['running']:return '请先停止采集，再验证发行商。',409
 stop_event.clear()
 try:name,link,aid=verify_publisher(request.form.get('link',''),request.form.get('name','').strip())
 except Exception as e:return render_template('publisher_error.html',error=reason(e)),400
 with db() as c:c.execute('INSERT OR REPLACE INTO publisher_registry VALUES (?,?,?,?)',(name,link,aid,now()))
 return redirect(url_for('publisher_page',name=name))

def company_catalog(kind,name,args,rs):
 field=kind+'s'
 all_items=[x for x in rs if name and name in (x.get(field) or '').split(' | ')]
 filters={k:args.get(k,'') for k in ('q','begin','end','lang')}
 selected=release_filter(args,kind+'s')
 sort=args.get('sort','released'); direction=args.get('dir','desc')
 items=filtered(all_items,dict(filters,view='all',release_status=selected,sort=sort,dir=direction))
 return dict(items=items,total=len(all_items),cn_total=sum(bool(x['cn']) for x in all_items),released_total=sum(not x['upcoming'] for x in all_items),upcoming_total=sum(bool(x['upcoming']) for x in all_items),release_status=selected,company_filters=filters)

import company_profiles


@app.post('/<kind>/bind-homepage')
def bind_company_homepage(kind):
 if not app.config.get('RADAR_COMPANY_BIND_ENABLED'):return '此功能需要服务器账号登录',403
 if kind not in ('developer','publisher'):return '未知公司类型',404
 name=request.form.get('name','')
 if not name or len(name)>300:return '未指定公司名称',404
 with db() as c:
  known=c.execute('SELECT 1 FROM '+kind+'_registry WHERE name=?',(name,)).fetchone()
  if not known:
   known=c.execute("SELECT 1 FROM games WHERE instr(' | ' || "+kind+"s || ' | ', ?) > 0 LIMIT 1",(' | '+name+' | ',)).fetchone()
 if not known:return '未找到该公司',404
 saved=company_profiles.bind(db,kind,name,request.form.get('homepage','').strip())
 return redirect(url_for(kind+'_page',name=name,homepage_binding='saved' if saved else 'invalid',_anchor='steam-company-profile'),303)


def company_page(kind):
 name=request.args.get('name','')
 if not name:return ('未指定公司名称',404)
 catalog=company_catalog(kind,name,request.args,rows())
 with db() as c:reg=c.execute('SELECT * FROM '+kind+'_registry WHERE name=?',(name,)).fetchone()
 if not reg and not catalog['total']:return ('未找到该公司',404)
 with db() as c:
  c.execute(company_profiles.SCHEMA)
  candidates=c.execute("SELECT id FROM games WHERE instr(' | ' || "+kind+"s || ' | ', ?) > 0 ORDER BY released DESC LIMIT 3",(' | '+name+' | ',)).fetchall()
 aids=tuple(dict.fromkeys(([reg['aid']] if reg and reg['aid'] else [])+[g['id'] for g in candidates]))[:3]
 profile=company_profiles.manual_profile(db,kind,name,get) or company_profiles.load(db,kind,name,aids,reg['link'] if reg else None,get)
 return render_template(kind+'.html',v=kind+'s',name=name,reg=reg,today=today(),steam_profile=profile,company_kind=kind,logo=None,**catalog)
@app.get('/developer')
def developer_page():return company_page('developer')
@app.get('/publisher')
def publisher_page():return company_page('publisher')

@app.post('/publisher/collect')
def publisher_collect():
 name=request.form.get('name','')
 with db() as c:reg=c.execute('SELECT 1 FROM publisher_registry WHERE name=?',(name,)).fetchone()
 if not reg and not any(name in (g['publishers'] or '').split(' | ') for g in rows()):return '未知发行商',404
 if not start(1,'full',6,publisher=name,scope='publisher',metric='details' if request.form.get('metric')=='details' else 'all'):return '已有采集任务，请先停止或等待完成',409
 return redirect(url_for('publisher_page',name=name))

@app.post('/publisher/refresh')
def publisher_refresh():
 return refresh_company('publisher')
 name=request.form.get('name','')
 if status['running']:return '请先停止采集',409
 stop_event.clear()
 with db() as c:reg=c.execute('SELECT * FROM publisher_registry WHERE name=?',(name,)).fetchone()
 games=[g for g in rows() if name in (g['publishers'] or '').split(' | ')]
 aid=reg['aid'] if reg else (games[0]['id'] if games else None)
 if not aid:return '没有可验证的关联游戏',400
 try:
  d=js('https://store.steampowered.com/api/appdetails',appids=aid,cc='CN',l='english').get(str(aid),{}).get('data',{}); names=d.get('publishers',[])
  if name in names:new=name
  elif len(names)==1:new=names[0]
  else:raise ValueError('无法唯一确认发行商名称：'+' / '.join(names))
  details(aid)
  with db() as c:c.execute('INSERT OR REPLACE INTO publisher_registry VALUES (?,?,?,?)',(new,f'https://store.steampowered.com/app/{aid}/',aid,now()))
  # Do not rename old game affiliations without individually verifying them.
  return redirect(url_for('publisher_page',name=new))
 except Exception as e:return render_template('publisher_error.html',error=reason(e)),400

init()
with db() as c:
 row=c.execute("SELECT value FROM settings WHERE key='zone'").fetchone()
 if row and row[0] in ('Asia/Shanghai','America/New_York'):ZONE=row[0]
 for col,typ in [('release_raw','TEXT'),('release_utc','INTEGER'),('release_precision','TEXT'),('release_checked','TEXT')]:
  if col not in [r[1] for r in c.execute('PRAGMA table_info(games)')]:c.execute('ALTER TABLE games ADD COLUMN '+col+' '+typ)
 c.execute("UPDATE games SET release_raw=released,release_precision='legacy_date' WHERE release_raw IS NULL")
 rezone_games(c)
 c.execute('CREATE TABLE IF NOT EXISTS rules(id INTEGER PRIMARY KEY,name TEXT,scope TEXT,metric TEXT,minutes INTEGER,min_players INTEGER,max_players INTEGER,pages INTEGER,workers INTEGER,enabled INTEGER,last_run TEXT)')
 if 'at_time' not in [r[1] for r in c.execute('PRAGMA table_info(rules)')]:c.execute('ALTER TABLE rules ADD COLUMN at_time TEXT')
 c.execute('CREATE TABLE IF NOT EXISTS publisher_registry(name TEXT PRIMARY KEY,link TEXT,aid INTEGER,verified TEXT)')
 for col,typ in [('task_name','TEXT'),('task_scope','TEXT'),('trigger','TEXT'),('rule_id','INTEGER'),('metric','TEXT'),('workers','INTEGER'),('target_begin','TEXT'),('target_end','TEXT'),('result','TEXT'),('counts','TEXT'),('task_zone','TEXT')]:
  if col not in [r[1] for r in c.execute('PRAGMA table_info(runs)')]:c.execute('ALTER TABLE runs ADD COLUMN '+col+' '+typ)
 c.execute('CREATE INDEX IF NOT EXISTS idx_runs_rule_ts ON runs(rule_id,ts DESC)')
 c.execute('CREATE INDEX IF NOT EXISTS idx_snapshot_id_ts ON snapshots(id,ts DESC)')
 c.execute('CREATE TABLE IF NOT EXISTS sample_attempts(seq INTEGER PRIMARY KEY AUTOINCREMENT,id INTEGER NOT NULL,ts TEXT NOT NULL,metric TEXT NOT NULL,issues TEXT NOT NULL)')
 c.execute('CREATE INDEX IF NOT EXISTS idx_attempt_id ON sample_attempts(id,seq DESC)')
# Register V1.6 extensions before starting the server.
from radar16 import install
install(globals())
import taskqueue171
taskqueue171.install(globals())
if __name__=='__main__':
 with db() as c:c.execute("UPDATE runs SET finished=?,summary='上次运行中断',result='interrupted' WHERE finished IS NULL",(now(),))
 taskqueue171.launch()
 threading.Thread(target=scheduler,daemon=True).start();app.run(host='127.0.0.1',port=8765,debug=False)
