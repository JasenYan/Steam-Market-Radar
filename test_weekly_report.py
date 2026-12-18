import gzip
import json
import sqlite3
from datetime import date
from pathlib import Path
from types import SimpleNamespace

from jinja2 import Environment, FileSystemLoader, DictLoader, ChoiceLoader, StrictUndefined
from weekly_report import week_groups
from market_reports import archive_closed_periods, build


def test_weekly_report():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE games(id,name,cn,released,tags,cover,upcoming);
        CREATE TABLE snapshots(id,players,reviews,positive,ts);
        CREATE TABLE potential_runs(period,day,zone);
        CREATE TABLE potential_records(period,day,zone,id,payload);
        CREATE TABLE market_report_archive(period,start_day,end_day,created,payload,PRIMARY KEY(period,start_day));
        INSERT INTO games VALUES(1,'Test',1,'2026-12-07','测试','',0),(2,'Second',0,'2026-12-08','','',0);
        INSERT INTO snapshots VALUES(1,20,10,8,'2026-12-09'),(1,300,400,200,'2026-12-14');
    """)
    radar = SimpleNamespace(db=lambda:db, now=lambda:'2026-12-14T00:00:00', status={})
    for day,state in [('07','潜力'),('08','高潜力'),('10','观察')]:
        db.execute("INSERT INTO potential_records VALUES('daily',?,'Asia/Shanghai',1,?)",
                   ('2026-12-'+day,json.dumps(dict(state=state))))
    db.commit()
    root = Path(__file__).resolve().parent
    env = Environment(loader=ChoiceLoader([DictLoader({'base.html':'{% block content %}{% endblock %}'}),
                      FileSystemLoader([root/'templates',root])]), undefined=StrictUndefined, autoescape=True)
    env.filters['chinese_tag_name'] = str
    env.globals['week_groups'] = week_groups
    env.globals['url_for'] = lambda *args, **kwargs: '/'
    def render(report, printed=True):
        return env.get_template('market_report_view.html').render(
            report=report, row=dict(period='weekly',start_day='2026-12-07',end_day='2026-12-13',created='test'),
            orientation='portrait',printed=printed,exported='test',origin='https://example.com')
    def read():
        return json.loads(gzip.decompress(db.execute(
            "SELECT payload FROM market_report_archive WHERE period='weekly'").fetchone()[0]))
    archive_closed_periods(radar)
    report = read()
    assert not report['week_ready'] and '尚无周评' in render(report)
    assert report['change_counts'] == {'晋级':1}
    del report['week_ready'],report['week_changes'],report['prior_counts']
    assert '旧版归档' in render(report)
    db.execute("INSERT INTO potential_runs VALUES('weekly','2026-12-07','Asia/Shanghai')")
    for aid in [1,2]:
        db.execute("INSERT INTO potential_records VALUES('weekly','2026-12-07','Asia/Shanghai',?,?)",
                   (aid,json.dumps(dict(state='周度潜力',algorithm='2.0',high_confirmed=True,score=91-aid))))
    db.commit()
    archive_closed_periods(radar)
    report = read()
    assert report['high'] == report['potential'] == 1
    assert report['online_leaders'][0]['v'] == 20
    assert '日榜变化' in render(report) and '独立评估' in render(report)
    assert not db.execute("SELECT * FROM pending_market_weeks").fetchall()
    assert '暂无新游' in render(build(db,'weekly',date(2025,12,1),date(2025,12,7)))
    base = report['weekly_assessments'][0]
    games = [dict(base, id=i, peak=5000+i) for i in range(52)]
    games.extend([dict(base, id=52, path=['高潜力']*3),
                  dict(base, id=53, reviews=100, positive=96),
                  dict(base, id=54, path=['高潜力',None,'高潜力','高潜力'])])
    groups = week_groups(games)
    assert [g[0] for g in groups] == ['爆款热门','持续高潜力','数据亮点与风险','其他入选作品']
    assert groups[0][1][0]['id'] == 51
    assert sum(len(cards)+len(rows) for _, cards, rows in groups) == 55
    report['weekly_assessments'] = games
    assert render(report, False).count('class="week-card"') == 5
    assert '<details>' in render(report, False) and '<details>' not in render(report)
    db.close()


if __name__ == '__main__':
    test_weekly_report()
