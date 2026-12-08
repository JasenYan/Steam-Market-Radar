"""Persistent serial task queue. 5 waiting jobs, plus at most one running job."""
import json, threading, time, re, uuid, datetime as dt

LIMIT=5
TASK_PATH=re.compile(r'^/(?:collect|game/\d+/refresh|retry16|followers16|(?:publisher|developer)/(?:collect|refresh)|(?:publishers|developers)/add|rules16/\d+|potential/run)$')

def install(ns):
 global N, app, db
 N=ns;app=ns['app'];db=ns['db']
 with db() as c:
  c.execute('''CREATE TABLE IF NOT EXISTS task_queue171(id TEXT PRIMARY KEY, path TEXT NOT NULL, form TEXT NOT NULL, label TEXT NOT NULL, trigger TEXT NOT NULL, rule_id INTEGER, zone TEXT NOT NULL, created TEXT NOT NULL, started TEXT, finished TEXT, state TEXT NOT NULL, message TEXT, result_url TEXT)''')
  c.execute('CREATE INDEX IF NOT EXISTS queue171_state ON task_queue171(state,created)')
 app.before_request(intercept)
 app.add_url_rule('/queue171',view_func=queue_data)
 app.add_url_rule('/queue171/<job_id>',view_func=job_data)
 app.add_url_rule('/queue171/<job_id>/cancel',view_func=cancel,methods=['POST'])

GUARD=threading.RLock(); WAKE=threading.Event(); LOCAL=threading.local()
def in_worker():return getattr(LOCAL,'active',False)
def busy():
 with db() as c:return bool(c.execute("SELECT 1 FROM task_queue171 WHERE state IN ('waiting','running') LIMIT 1").fetchone())
def running():
 with db() as c:return bool(c.execute("SELECT 1 FROM task_queue171 WHERE state='running' LIMIT 1").fetchone())
def pending_auto():
 with db() as c:return bool(c.execute("SELECT 1 FROM task_queue171 WHERE state='waiting' AND trigger='auto' LIMIT 1").fetchone())

def describe(path,form):
 if path=='/internal/favorites-refresh':return '收藏游戏每日刷新 · '+form['day'],None
 rid=None
 if path.startswith('/rules16/'):
  rid=int(path.split('/')[-1]);
  with db() as c:r=c.execute('SELECT name FROM rules WHERE id=?',(rid,)).fetchone()
  return (r[0] if r else '规则 #'+str(rid)),rid
 if path=='/collect':return {'discover':'增量发现 / 核验上线','full':'完整采集','dynamic':'动态刷新'}.get(form.get('mode','full'),'指定日期采集')+' · '+form.get('day',N['today']()),None
 if path.startswith('/game/'):
  aid=int(path.split('/')[2]);
  with db() as c:r=c.execute('SELECT name FROM games WHERE id=?',(aid,)).fetchone()
  return '单游戏刷新 · '+(r[0] if r else str(aid)),None
 if path=='/potential/run':return ('生成周报' if form.get('period')=='weekly' else '更新日报')+' · '+form.get('day',N['today']()),None
 if path=='/retry16':return '补采失败任务',None
 if path=='/followers16':return ('补采缺失关注数' if form.get('missing') else '刷新全部关注数'),None
 kind='发行商' if path.startswith('/publisher') else '开发商'
 action='扫描作品' if path.endswith('/collect') else '刷新档案' if path.endswith('/refresh') else '验证并添加'
 return kind+action+' · '+(form.get('name') or form.get('link') or '未指定')[:120],None

def submit(path,form,trigger='manual'):
 from flask import has_request_context, session
 owner=session.get('radar_admin') if trigger=='manual' and has_request_context() else None
 form=dict(form); label,rid=describe(path,form)
 payload=json.dumps(form,ensure_ascii=False,sort_keys=True)
 with GUARD,db() as c:
  c.execute('BEGIN IMMEDIATE')
  existing=c.execute("SELECT id,state FROM task_queue171 WHERE state IN ('waiting','running') AND ((path=? AND form=?) OR (rule_id IS NOT NULL AND rule_id=?))",(path,payload,rid)).fetchone()
  if existing:return dict(ok=True,id=existing['id'],state=existing['state'],message='相同任务已在队列中，未重复添加'),200
  n=c.execute("SELECT count(*) FROM task_queue171 WHERE state='waiting'").fetchone()[0]
  if n>=LIMIT:return dict(ok=False,message='等待队列已满（5/5），请删除等待任务或稍后重试。'),409
  if rid is not None and not c.execute('SELECT 1 FROM rules WHERE id=?',(rid,)).fetchone():return dict(ok=False,message='规则不存在'),404
  job=uuid.uuid4().hex
  c.execute('INSERT INTO task_queue171(id,path,form,label,trigger,rule_id,zone,created,state,owner) VALUES (?,?,?,?,?,?,?,?,?,?)',(job,path,payload,label,trigger,rid,N['ZONE'],N['now'](),'waiting',owner))
 WAKE.set();return dict(ok=True,id=job,state='waiting',position=n+1,message='已加入任务队列（等待位置 '+str(n+1)+'）'),202

def submit_rule(r):
 if pending_auto():return False
 with db() as c:
  cancelled=c.execute("SELECT finished FROM task_queue171 WHERE rule_id=? AND trigger='auto' AND state='cancelled' AND message='用户取消等待任务' ORDER BY finished DESC LIMIT 1",(r['id'],)).fetchone()
 if cancelled and cancelled[0]:
  stamp=cancelled[0];current=N['now']()
  if r['scope']=='potential_weekly':
   a=dt.date.fromisoformat(N['local_day'](stamp));b=dt.date.fromisoformat(N['today']())
   if a-dt.timedelta(days=a.weekday())==b-dt.timedelta(days=b.weekday()):return False
  elif r['at_time']:
   if N['local_day'](stamp)==N['today']():return False
  elif (dt.datetime.fromisoformat(current)-dt.datetime.fromisoformat(stamp)).total_seconds()<r['minutes']*60:return False
 data,code=submit('/rules16/'+str(r['id']),{},'auto');return code==202

def intercept():
 req=N['request'];path=req.path
 if req.method=='POST' and TASK_PATH.fullmatch(path) and not in_worker():
  data,code=submit(path,req.form.to_dict());return N['jsonify'](data),code
 # Date parameters belong to the zone at submission; no silent reinterpretation.
 if req.method=='POST' and path=='/timezone' and busy():return N['jsonify'](ok=False,message='请先清空等待队列并结束当前任务，再切换时区。'),409

def public(r):
 d={k:r[k] for k in ('id','label','trigger','state','created','started','finished','message','result_url','zone')}
 allowed=app.config.get("RADAR_CAN_MANAGE_OWNED")
 d["can_cancel"]=bool(r["state"]=="waiting" and allowed and allowed(r["owner"] if r["trigger"]=="manual" else None))
 for k in ('created','started','finished'):d[k]=N['display_time'](d[k])
 return d

def queue_data():
 with db() as c:
  active=[public(r) for r in c.execute("SELECT * FROM task_queue171 WHERE state IN ('running','waiting') ORDER BY CASE state WHEN 'running' THEN 0 ELSE 1 END,rowid")]
  recent=[public(r) for r in c.execute("SELECT * FROM task_queue171 WHERE state NOT IN ('running','waiting') ORDER BY finished DESC,rowid DESC LIMIT 5")]
 return N['jsonify'](active=active,recent=recent,limit=LIMIT,paused=N['auto_hold'].is_set(),waiting=sum(r['state']=='waiting' for r in active))

def job_data(job_id):
 with db() as c:r=c.execute('SELECT * FROM task_queue171 WHERE id=?',(job_id,)).fetchone()
 return N['jsonify'](public(r)) if r else (N['jsonify'](ok=False,message='任务不存在'),404)

def cancel(job_id):
 with GUARD,db() as c:
  n=c.execute("UPDATE task_queue171 SET state='cancelled',finished=?,message='用户取消等待任务' WHERE id=? AND state='waiting'",(N['now'](),job_id)).rowcount
 return N['jsonify'](ok=bool(n),message='已删除等待任务' if n else '任务已开始或已结束，无法删除'),200 if n else 409

def cancel_rule(rid,auto_only=False):
 with GUARD,db() as c:c.execute("UPDATE task_queue171 SET state='cancelled',finished=?,message='规则已删除或停用' WHERE rule_id=? AND state='waiting'"+(" AND trigger='auto'" if auto_only else ''),(N['now'](),rid))

def execute_one():
 with GUARD,db() as c:
  if N['auto_hold'].is_set() or N['status']['running']:return False
  c.execute('BEGIN IMMEDIATE')
  r=c.execute("SELECT * FROM task_queue171 WHERE state='waiting' ORDER BY rowid LIMIT 1").fetchone()
  if not r:return False
  r=dict(r);N['stop_event'].clear();c.execute("UPDATE task_queue171 SET state='running',started=? WHERE id=?",(N['now'](),r['id']))
 LOCAL.active=True;state='complete';message='任务已完成';result_url=None
 old_started=N['status'].get('started')
 try:
  if r['zone']!=N['ZONE']:raise ValueError('任务提交时区已改变，请重新提交')
  form=json.loads(r['form']);path=r['path']
  with app.test_request_context(path,method='POST',data=form):
   if path=='/internal/favorites-refresh' and r['trigger']=='auto':
    import app as radar
    import game_favorites
    message=game_favorites.refresh(radar,form['day'])
   elif r['trigger']=='auto' and r['rule_id'] is not None:
    import radar16
    with db() as c:rule=c.execute('SELECT * FROM rules WHERE id=? AND enabled=1',(r['rule_id'],)).fetchone()
    if not rule:state='cancelled';message='自动规则已停用或删除'
    elif not radar16.dispatch(dict(rule),trigger='auto'):raise RuntimeError('自动规则未能启动')
   else:
    req=N['request'];response=app.make_response(app.view_functions[req.endpoint](**(req.view_args or {})))
    if response.status_code>=400:
     data=response.get_json(silent=True) or {}; body=response.get_data(as_text=True)
     raise ValueError(data.get('message') or N['BeautifulSoup'](body,'html.parser').get_text(' ',strip=True)[:500])
    if 300<=response.status_code<400:result_url=response.headers.get('Location')
    if result_url and (not result_url.startswith('/') or result_url.startswith('//')):result_url=None
  if state=='complete' and N['status'].get('started')!=old_started:
   with db() as c:run=c.execute('SELECT result,summary FROM runs WHERE ts=?',(N['status'].get('started'),)).fetchone()
   if run:state=run['result'] or 'complete';message=(run['summary'] or '').split('\n')[0]
  if N['stop_event'].is_set() and state=='complete':state='stopped';message='任务已停止'
 except Exception as e:
  state='stopped' if N['stop_event'].is_set() else 'failed';message=N['reason'](e)
  if N['status'].get('running'):
   N['status'].update(running=False,stopping=False,finished=N['now'](),message=message)
   if N['lock'].locked():N['lock'].release()
 finally:
  LOCAL.active=False
  with db() as c:c.execute('UPDATE task_queue171 SET state=?,finished=?,message=?,result_url=? WHERE id=?',(state,N['now'](),message,result_url,r['id']))
 return True

def run_worker():
 while True:
  try:
   if execute_one():continue
  except Exception:
   import traceback;traceback.print_exc()
  WAKE.wait(1);WAKE.clear()

def launch():
 with db() as c:c.execute("UPDATE task_queue171 SET state='interrupted',finished=?,message='上次运行中断；请重新提交' WHERE state='running'",(N['now'](),))
 threading.Thread(target=run_worker,daemon=True,name='radar-queue').start()
