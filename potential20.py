"""Transparent market radar 2.0 heuristic. All windows are elapsed UTC time."""
import math, statistics, datetime as dt
from collections import defaultdict
WEIGHTS={'reviews_growth':25,'online':20,'average':20,'quality':5,'scale':10,'persistence':20,'followers_growth':0}
SUBWEIGHTS={'current':5,'peak':15,'average':20,'trend':20,'reviews_growth':25,'scale':10,'quality':5}

def clip(x):return max(0,min(100,x))
def timed_average(history, start, end):
    """Trapezoidal estimate; do not interpolate gaps >4h or extrapolate edges."""
    points=sorted((x['_time'],x['players']) for x in history if x['players'] is not None and x['players']>=0)
    area=seconds=0.
    for (a,v),(b,w) in zip(points,points[1:]):
        gap=(b-a).total_seconds()
        if not 0<gap<=14400:continue
        lo,hi=max(a,start),min(b,end)
        if hi<=lo:continue
        lv=v+(w-v)*(lo-a).total_seconds()/gap;hv=v+(w-v)*(hi-a).total_seconds()/gap
        span=(hi-lo).total_seconds();area+=(lv+hv)*span/2;seconds+=span
    coverage=min(1,seconds/(end-start).total_seconds())
    return (area/seconds if coverage>=.75 and seconds else None),coverage

def match_daily(history, anchor):
    """Nearest points 24h apart, tolerance 60 min; median by distinct 4h blocks."""
    current=[x for x in history if x['players'] is not None and 0<=(anchor-x['_time']).total_seconds()<86400]
    prior=[x for x in history if x['players'] is not None and 86400<=(anchor-x['_time']).total_seconds()<172800+3600]
    buckets=defaultdict(list)
    for x in current:
        goal=x['_time']-dt.timedelta(hours=24)
        if not prior:continue
        b=min(prior,key=lambda y:abs((y['_time']-goal).total_seconds()))
        if abs((b['_time']-goal).total_seconds())>3600 or b['players']<10:continue
        buckets[int((anchor-x['_time']).total_seconds()//14400)].append(x['players']/b['players'])
    med=[statistics.median(v) for v in buckets.values()]
    return (statistics.median(med) if len(med)>=2 else None),len(med)

def absolute(v, cap):
    if v is None:return None
    return clip(100*math.log1p(max(0,v))/math.log1p(cap))

def combined(v, cap, relative):
    a=absolute(v,cap)
    if a is None:return None
    if v<=0:return 0.
    return a if relative is None else .75*a+.25*relative

def trend_score(ratio, peer):
    if ratio is None:return None
    # A stable population scores 65, 50% growth approaches 100. Normal launch
    # decay (peer median) gets partial credit, never rewards severe absolute loss.
    adjusted=ratio/max(.5,peer) if peer is not None else ratio
    return clip(65+55*math.log2(max(.05,ratio))*.6+55*math.log2(max(.05,adjusted))*.4)

def rate_growth(a,b, hours):
    if a is None or b is None or not 20<=hours<=28:return None
    return (a-b)*24/hours

def score_parts(parts):
    weight=sum(SUBWEIGHTS[k] for k,v in parts.items() if v is not None)
    if not weight:return None,None,0
    total=sum(SUBWEIGHTS[k]*v for k,v in parts.items() if v is not None)
    # Missing evidence is neutral, not zero and never reweighted to full marks.
    return round((total+50*(100-weight))/100,1),round(total/weight,1),weight

def classify(m, prev, cfg):
    prev=prev or {}; score=m.get('score'); heat=m.get('heat_score'); confidence=m.get('confidence',0)
    fresh=m.get('fresh_online',False); new=m.get('new_online_today',False); ratio=m.get('online_ratio'); peer=m.get('peer_ratio'); av=m.get('average_ratio'); pk=m.get('peak_ratio')
    comparable=fresh and new and ratio is not None
    abnormal=bool(comparable and peer is not None and ratio<=.85 and ratio<=peer*.8 and av is not None and av<=.85)
    severe=bool(comparable and peer is not None and ratio<=.35 and ratio<=peer*.7 and av is not None and av<=.5 and pk is not None and pk<=.5)
    # No same-time baseline -> no decline classification, even if current/peak is tiny.
    trend='趋势待验证'
    if comparable:
        if severe:trend='严重异常下跌'
        elif abnormal:trend='异常下降'
        elif ratio>=1.15 and (av is None or av>=.95):trend='持续增长'
        elif .85<=ratio<=1.15:trend='稳定表现'
        elif ratio<.85 and peer is not None and ratio>=peer*.8:trend='自然回落'
        elif ratio<.85:trend='回落待核验'
        else:trend='趋势待验证'
    grade='—' if score is None else 'S' if score>=90 else 'A' if score>=80 else 'B' if score>=70 else 'C' if score>=60 else 'D'
    # Absolute market scale guard. Short-form titles can qualify on review velocity.
    scale_ok=bool(max(m.get('players') or 0,m.get('peak_players') or 0,m.get('avg_players') or 0)>=200 or (m.get('growth') or 0)>=50 or (m.get('reviews') or 0)>=100)
    evidence=bool(fresh and not m.get('reviews_stale') and m.get('reviews') is not None and m['reviews']>=cfg['min_reviews'] and scale_ok)
    qualifies=bool(evidence and score is not None and score>=max(70,cfg['threshold']) and confidence>=60 and not abnormal and not severe)
    # Counts use yesterday only; never inherit old algorithm grades or count a day twice.
    previous=prev if prev.get('algorithm')=='2.1' else {}
    good=((previous.get('good_streak') or 0) if previous.get('new_online_today') else 0)+1 if qualifies and new else (previous.get('good_streak') or 0) if qualifies else 0
    decline=((previous.get('decline_streak') or 0) if previous.get('new_online_today') else 0)+1 if abnormal else 0
    if decline>=3:trend='持续异常下降'
    confirmed=bool(qualifies and grade=='S' and confidence>=75 and good>=2 and comparable and av is not None)
    candidate=bool(evidence and heat is not None and heat>=80 and not abnormal and not severe and not confirmed and (not qualifies or grade=='S'))
    if severe or decline>=3:state='观察';stage='降级观察'
    elif not fresh:state='观察';stage='待新采样（不沿用旧等级）'
    elif not new:state='潜力' if qualifies else '观察';stage='沿用有效数据 · 待今日采样'
    elif confirmed:state='潜力';stage='S级已验证'
    elif qualifies:state='潜力';stage=grade+'级 · '+('持续达标' if good>=2 else '首日达标')
    elif candidate:state='观察';stage='首发重点候选 · 数据待验证'
    else:state='观察' if confidence<60 or not fresh or m.get('reviews') is None or abnormal else '未入选';stage='待补充数据' if confidence<60 else '市场规模/评分待达标'
    if abnormal and not severe and decline<3:state='观察';stage='异常下降观察 '+str(decline)+'/3'
    return dict(state=state,stage=stage,grade=grade,trend=trend,good_streak=good,decline_streak=decline,high_confirmed=confirmed,candidate=candidate,abnormal=abnormal,severe=severe,scale_ok=scale_ok,qualifies=qualifies)

# 2.1 daily discovery stage: known, short-window launch evidence has its own
# fixed scorecard, not a renormalization of missing 24h trend metrics.
def early_score(m):
    s=m.get('subscores') or {}
    if not m.get('fresh_online') or s.get('peak') is None or m.get('reviews_stale') or m.get('reviews') is None:
        return None
    vals={'peak':absolute(m.get('peak_players'),1000),'current':absolute(m.get('players'),1000),'scale':absolute(m.get('reviews'),100),'quality':s.get('quality')}
    weights={'peak':55,'current':5,'scale':35,'quality':5}
    return round(sum(weights[k]*(v if v is not None else 50) for k,v in vals.items())/100,1)

def classify_daily(m, prev, cfg):
    prev=prev or {}
    m['full_score']=m.get('score')
    m['initial_score']=early_score(m)
    full=classify(m,prev,cfg)
    # Switch to the full scorecard when both actual online trend and average
    # are known. Never use early scoring to conceal validated deterioration.
    complete=bool(m.get('confidence',0)>=60 and m.get('avg_players') is not None and m.get('online_ratio') is not None)
    if complete or full['abnormal'] or full['severe'] or m['initial_score'] is None:
        m['score_mode']='综合评估'
        return full
    m['score_mode']='新品初筛'
    score=m['initial_score'];m['score']=score
    grade='S' if score>=90 else 'A' if score>=80 else 'B' if score>=70 else 'C' if score>=60 else 'D'
    reviews=m.get('reviews') or 0;peak=m.get('peak_players') or 0
    scale_ok=(peak>=200 and reviews>=cfg['min_reviews']) or (reviews>=max(100,cfg['min_reviews']) and peak>=10)
    qualified=bool(scale_ok and score>=max(70,cfg['threshold']))
    previous=prev if prev.get('algorithm')=='2.1' else {}
    good=(previous.get('good_streak') or 0)+1 if qualified and m.get('new_online_today') and previous.get('new_online_today') else 1 if qualified and m.get('new_online_today') else (previous.get('good_streak') or 0) if qualified else 0
    candidate=bool(not qualified and (peak>=200 or reviews>=100) and score>=70)
    stage=('首发重点潜力 · 待趋势验证' if score>=90 else '新品潜力 · 待趋势验证') if qualified else '重点候选 · 待补充证据' if candidate else '初筛未达标'
    if not m.get('new_online_today'):stage+=' · 待今日采样'
    return dict(full,state='潜力' if qualified else '观察' if candidate else '未入选',stage=stage,grade=grade,good_streak=good,decline_streak=0,high_confirmed=False,candidate=candidate,scale_ok=scale_ok,qualifies=qualified)
