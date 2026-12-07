"""Three-level editorial watchlist. Thresholds are initial operational heuristics."""
import datetime as dt
import statistics
import potential20 as core
DAY=dt.timedelta(days=1)
VERSION='2.3'

def launch_evidence(h, release, anchor):
    end=min(release+DAY,anchor)
    h=[x for x in h if release<=x['_time']<=end and x['_time']<release+DAY]
    p=[x for x in h if x.get('players') is not None and x['players']>=0]
    r=[x for x in h if x.get('reviews') is not None and x.get('positive') is not None and 0<=x['positive']<=x['reviews']]
    strong=[x for x in p if x['players']>=200]
    return dict(launch_peak=max((x['players'] for x in p),default=None),launch_reviews=r[-1]['reviews'] if r else None,launch_online_confirmed=len(strong)>=2 and (strong[-1]['_time']-strong[0]['_time']).total_seconds()>=1800)

def stable_evidence(h,release,anchor):
    windows=[]
    n=min(3,max(0,int((anchor-release).total_seconds()//86400)))
    for i in range(n-1,-1,-1):
        end=anchor-i*DAY;start=end-DAY
        avg,cov=core.timed_average(h,start,end)
        p=[x['players'] for x in h if start<=x['_time']<end and x.get('players') is not None]
        windows.append((avg,cov,max(p,default=0)))
    ratios=[core.match_daily(h,anchor-i*DAY)[0] for i in range(n-2,-1,-1)]
    streak=0
    for i,(avg,cov,peak) in enumerate(windows):
        ok=avg is not None and cov>=.75 and avg>=80 and peak>=200
        if not ok:streak=0;continue
        if i and streak and ratios[i-1] is not None and ratios[i-1]>=.8 and avg>=.8*windows[i-1][0]:streak+=1
        else:streak=1
    return dict(stable_days=streak,stable_ratios=ratios,stable_averages=[round(w[0],1) if w[0] is not None else None for w in windows], continuation_windows=windows)

def launch_rank(m,all_metrics):
    # Compare same launch calendar day and commercial model; don't rank unknowns.
    peers=[x for x in all_metrics if x['released']==m['released'] and x['free']==m['free'] and x['early']==m['early'] and x.get('launch_peak') is not None]
    if len(peers)<10 or m.get('launch_peak') is None:return None
    v=m['launch_peak'];return 100*(sum(x['launch_peak']<v for x in peers)+.5*sum(x['launch_peak']==v for x in peers))/len(peers)

def classify(m,prev,cfg):
    full=core.classify(m,{},cfg)
    m['full_score']=m.get('score');m['initial_score']=core.early_score(m);m['score_mode']='市场参考评分'
    peak=m.get('launch_peak') or 0;rev=m.get('launch_reviews') or 0;rank=m.get('launch_rank')
    strong_peak = peak >= 500 and (m.get('launch_online_confirmed') or rev >= 20)
    strong_rank = rank is not None and rank >= 90 and peak >= 200 and rev >= 20
    launch = strong_peak or strong_rank
    voice_only = rev >= 100 and not launch
    hours=m.get('release_hours',999);fresh=bool(m.get('fresh_online'));review_fresh=m.get('reviews') is not None and not m.get('reviews_stale')
    current=m.get('players') or 0;rolling=m.get('peak_players') or 0;avg=m.get('avg_players') or 0;reviews=m.get('reviews') or 0;growth=m.get('growth') or 0
    stable=m.get('stable_days',0)
    potential=(fresh and (avg>=80 or current>=200 or (rolling>=200 and (m.get('online_samples',0)>=2 or (review_fresh and reviews>=10))) or (rank is not None and rank>=70 and rolling>=100 and review_fresh and reviews>=20))) or (review_fresh and (reviews>=50 or growth>=15)) or (fresh and stable>=2)
    moderate=(fresh and (max(rolling,current)>=50 or avg>=20)) or (review_fresh and (reviews>=20 or growth>=5))
    prior=prev if prev and prev.get('algorithm')==VERSION else {}
    bad=full['abnormal'];severe=full['severe'];new=m.get('new_online_today');old=prior.get('state')
    comparable=fresh and new and m.get('online_ratio') is not None and m.get('average_ratio') is not None and m.get('peer_ratio') is not None
    decline=(prior.get('decline_streak') or 0)+1 if bad and new else 0 if comparable else (prior.get('decline_streak') or 0)
    high=(fresh and stable>=3) or (launch and hours<72 and fresh)
    state='高潜力' if high else '潜力' if potential else '观察' if moderate else '未入选'
    if high and stable>=3 and fresh:stage='连续3个24小时周期稳定达标'
    elif high and strong_peak:stage=f'首发采样峰值 {peak} 人 · 持续验证'
    elif high:stage=f'首发同组前10% · 峰值 {peak} 人，评价 {rev} 条'
    elif potential and voice_only and hours<72:stage=f'首发评价 {rev} 条 · 待在线验证'
    elif potential:stage='连续2个24小时周期达标' if stable>=2 else '在线或评价表现良好'
    elif moderate:stage='中等或偏上 · 持续观察'
    else:stage='尚无足够市场信号'
    # Proven deterioration can move one tier down; do not treat overnight troughs as evidence.
    if severe or (bad and decline>=3):
        basis=old or state
        state='潜力' if basis=='高潜力' else '观察' if basis in ('潜力','观察') or moderate else '未入选'
        stage='确认异常下降 · 降级至'+state
    elif bad:
        state=old if old in ('高潜力','潜力') and not (old=='高潜力' and voice_only) else ('潜力' if potential else '观察')
        stage='异常回落待复核 · '+str(decline)+'/3'
    elif not fresh and m.get('players') is not None and old in ('高潜力','潜力') and state!='高潜力' and not (old=='高潜力' and voice_only):
        state=old;stage='沿用此前等级 · 待新在线采样（48h内）'
    elif full['trend'] in ('自然回落','趋势待验证','回落待核验') and old=='高潜力' and state!='高潜力' and potential and not voice_only:
        state='高潜力';stage=full['trend']+' · 仍达潜力规模，继续验证'
    state, stage = continuation(m, state, stage, stable)
    return dict(full,state=state,stage=stage,high_confirmed=state=='高潜力',candidate=False,qualifies=state in ('高潜力','潜力'),good_streak=stable,decline_streak=decline,grade=None,trend='持续异常下降' if decline>=3 else full['trend'])

def continuation(m, state, stage, stable):
    # Full post-release windows only. Preserve the launch-day decision.
    if m.get('release_hours', 0) < 48:
        return state, stage
    windows = m.get('continuation_windows', [])[-2:]
    covered = len(windows) == 2 and all(avg is not None and coverage >= .75 for avg, coverage, _ in windows)
    if not covered or not m.get('fresh_online'):
        return ('潜力', '后续在线覆盖不足 · 高潜力待核验') if state == '高潜力' else (state, stage)
    growth = (m.get('previous_growth'), m.get('growth'))
    comparable_reviews = not m.get('reviews_stale') and all(n is not None and n >= 0 for n in growth)
    avg_pair = [w[0] for w in windows]
    peak_pair = [w[2] for w in windows]
    evidence = f'近两段24小时平均在线 {avg_pair[0]:.1f} → {avg_pair[1]:.1f}，采样峰值 {peak_pair[0]} → {peak_pair[1]}'
    if comparable_reviews:
        evidence += f'，评价日增量 {growth[0]:g} → {growth[1]:g}'
    elif any(n is not None and n < 0 for n in growth):
        evidence += '，评价净减少待核验'
    else:
        evidence += '，评价增量待补采'
    strong_online = (min(avg_pair) >= 150 and avg_pair[-1] >= 200) or (stable >= 3 and avg_pair[-1] >= 80)
    online_supported = avg_pair[-1] >= 80 or min(avg_pair) >= 60 or min(peak_pair) >= 200
    review_cliff = comparable_reviews and growth[0] >= 15 and growth[1] <= .2 * growth[0]
    if strong_online:
        return '高潜力', '近两段在线规模持续达标 · ' + evidence
    if online_supported:
        return '潜力', '在线仍有支撑 · ' + evidence
    if review_cliff:
        return '观察', '异常回落 · 在线支撑不足，评价新增较前一窗口下降至少80% · ' + evidence
    if state == '高潜力':
        state, stage = '潜力', '首发突出，后续在线待验证'
    if comparable_reviews and max(avg_pair) < 80 and max(growth) < 10 and state == '潜力':
        return '观察', '在线规模偏低，评价新增偏少 · ' + evidence
    if stage.startswith(('确认异常下降','异常回落待复核')):
        stage = '在线走势待核验'
    return state, stage + ' · ' + evidence


def classify_week(m):
    avg=m.get('avg_players') or 0;peak=m.get('peak_players') or 0;growth=m.get('growth') or 0;delta=m.get('week_growth') or 0;reviews=m.get('reviews') or 0;days=m.get('observed_days') or 0
    strong=(avg>=200 and days>=3) or (peak>=500 and (growth>=20 or delta>=100) and days>=2) or (growth>=50 and delta>=100 and days>=2)
    potential=(avg>=80 and days>=2) or (peak>=200 and days>=2 and (reviews>=50 or growth>=15 or delta>=50)) or (growth>=15 and delta>=30) or (reviews>=100 and days>=1)
    moderate=peak>=50 or avg>=20 or reviews>=20 or growth>=5
    state='高潜力' if strong else '潜力' if potential else '观察' if moderate else '未入选'
    m.update(algorithm=VERSION,state=state,high_confirmed=strong,candidate=False,grade=None,stage={'高潜力':'周度综合表现突出','潜力':'周度表现良好','观察':'周度持续观察','未入选':'周度市场信号不足'}[state],score_mode='周综合参考评分')
    return m
