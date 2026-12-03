"""Completed-week aggregate from real local snapshots; no last-day grade inheritance."""
import datetime as dt, statistics, math
import potential20 as model
UTC=dt.timezone.utc

def summarize(g, history, start, end, release, local_day, boundary):
 start=max(start,release);h=[x for x in history if start<=x['_time']<end]
 if not h or start>=end:return None
 online=[x for x in h if x['players'] is not None and x['players']>=0]
 reviews=[x for x in h if x['reviews'] is not None and x['positive'] is not None and 0<=x['positive']<=x['reviews']]
 latest=reviews[-1] if reviews else None
 # Coverage-adjusted trapezoid integral. No intervals >4h, no extrapolation.
 area=span=0.; daily={}; buckets={}
 for x in online:buckets.setdefault(local_day(x['ts']),[]).append(x)
 for a,b in zip(online,online[1:]):
  seconds=(b['_time']-a['_time']).total_seconds()
  if 0<seconds<=14400:area+=(a['players']+b['players'])*seconds/2;span+=seconds
 duration=(end-start).total_seconds();coverage=min(1,span/duration)
 average=area/span if span and coverage>=.75 else None
 valid_days=[d for d,v in buckets.items() if len(v)>=2 and (v[-1]['_time']-v[0]['_time']).total_seconds()>=3600]
 for d in valid_days:
  day_end=min(end,boundary((dt.date.fromisoformat(d)+dt.timedelta(days=1)).isoformat()))
  ratio,matched=model.match_daily(h,day_end)
  if ratio is not None:daily[d]=ratio
 ratios=list(daily.values());ratio=statistics.median(ratios) if ratios else None
 typical=statistics.median([statistics.median([x['players'] for x in buckets[d]]) for d in valid_days]) if valid_days else None
 peak=max((x['players'] for x in online),default=None)
 delta=reviews[-1]['reviews']-reviews[0]['reviews'] if len(reviews)>=2 else None
 hours=(reviews[-1]['_time']-reviews[0]['_time']).total_seconds()/3600 if len(reviews)>=2 else 0
 growth=delta*24/hours if delta is not None and hours>=24 else None
 f=next((x for x in reversed(h) if x['followers'] is not None),None)
 return dict(id=g['id'],name=g['name'],cover=g['cover'],cn=g['cn'],released=g['released'],release_utc=g.get('release_utc'),free=g['free'],early=g['early'],genre=(g['genres'] or '').split(' | ')[0],age=(dt.date.fromisoformat(local_day((end-dt.timedelta(seconds=1)).isoformat()))-dt.date.fromisoformat(g['released'])).days,algorithm='2.0',weekly_method='weekly171',sampled=h[-1]['ts'],reviews=latest['reviews'] if latest else None,positive=latest['positive'] if latest else None,reviews_ts=latest['ts'] if latest else None,players=online[-1]['players'] if online else None,players_ts=online[-1]['ts'] if online else None,followers=f['followers'] if f else None,followers_ts=f['ts'] if f else None,peak_players=peak,weekly_peak_players=peak,avg_players=round(average,1) if average is not None else None,coverage=round(coverage*100,1),online_samples=len(online),week_growth=delta,growth=round(growth,1) if growth is not None else None,review_span_hours=round(hours,1),observed_days=len(valid_days),eligible_days=(dt.date.fromisoformat(local_day((end-dt.timedelta(seconds=1)).isoformat()))-dt.date.fromisoformat(local_day(start.isoformat()))).days+1,online_ratio=ratio,matched_buckets=len(ratios),weekly_typical_players=typical,first=valid_days[0] if valid_days else None,days=len(valid_days),raw={'current':typical,'peak':peak if valid_days else None,'average':average,'reviews_growth':growth,'scale':latest['reviews'] if latest else None})

def score_all(metrics,cfg,wilson,percentile):
 for m in metrics:
  peers=[x for x in metrics if x['free']==m['free'] and x['early']==m['early'] and abs(x['age']-m['age'])<=1]
  same=[x for x in peers if x['genre']==m['genre']]
  def compare(k):
   for group in (same,peers):
    vals=[x['raw'][k] for x in group if x['raw'][k] is not None]
    if len(vals)>=5:return percentile(m['raw'][k],vals)
   return None
  p=[x['online_ratio'] for x in peers if x['id']!=m['id'] and x['online_ratio'] is not None];peer=statistics.median(p) if len(p)>=5 else None
  raw=m['raw']; subs={k:model.combined(raw[k],cap,compare(k)) for k,cap in [('current',3000),('peak',6000),('average',3000),('reviews_growth',300),('scale',1000)]}
  subs['trend']=model.trend_score(m['online_ratio'],peer);subs['quality']=wilson(m['positive'],m['reviews']);score,heat,weight=model.score_parts(subs)
  online_weight=5*(subs['current'] is not None)+15*(subs['peak'] is not None)
  parts={'reviews_growth':subs['reviews_growth'],'online':((subs['current'] or 0)*5+(subs['peak'] or 0)*15)/online_weight if online_weight else None,'average':subs['average'],'quality':subs['quality'],'scale':subs['scale'],'persistence':subs['trend'],'followers_growth':None}
  grade='—' if score is None else 'S' if score>=90 else 'A' if score>=80 else 'B' if score>=70 else 'C' if score>=60 else 'D'
  scale_ok=max(m['weekly_typical_players'] or 0,m['peak_players'] or 0,m['avg_players'] or 0)>=200 or (m['growth'] or 0)>=50 or (m['reviews'] or 0)>=100
  evidence=m['observed_days']>=cfg['min_days'] and weight>=60 and m['reviews'] is not None and m['reviews']>=cfg['min_reviews'] and scale_ok
  qualified=bool(evidence and score is not None and score>=cfg['threshold'])
  high=bool(qualified and grade=='S' and weight>=75 and m['matched_buckets']>=2 and m['coverage']>=75)
  candidate=bool(not qualified and heat is not None and heat>=80 and scale_ok)
  ratio=m['online_ratio'];trend='趋势待验证' if ratio is None else '同时段增长' if ratio>=1.15 else '同时段基本稳定' if ratio>=.85 else '同时段回落（非衰退结论）'
  m.update(score=score,heat_score=heat,confidence=weight,grade=grade,state='周度潜力' if qualified else '复核观察',stage='整周综合评估',high_confirmed=high,candidate=candidate,trend=trend,peer_ratio=peer,parts=parts,subscores=subs,online_current_score=subs['current'],online_peak_score=subs['peak'],reason='整周真实采样；有效在线日 '+str(m['observed_days'])+'；覆盖 '+str(m['coverage'])+'%；'+trend,group='整周新品，同商业模式、发售阶段、相近日龄；75%绝对规模 + 25%同组排名（≥5款）',peers=len(peers))
 for m in metrics:m.pop('raw',None)
 return metrics
