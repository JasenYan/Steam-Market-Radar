"""Discover Steam creator profiles from independently linked game credits."""
import re
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

STORE = "https://store.steampowered.com"
SCHEMA = """CREATE TABLE IF NOT EXISTS company_profiles (
 kind TEXT NOT NULL, name TEXT NOT NULL, homepage TEXT, title TEXT, logo TEXT,
 description TEXT, checked INTEGER NOT NULL, state TEXT NOT NULL,
 PRIMARY KEY(kind,name))"""
POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="steam-company")
LOCK = Lock()
PENDING = set()


def homepage(url):
    parts = urlsplit(urljoin(STORE, url))
    if parts.scheme == "https" and parts.netloc == "store.steampowered.com":
        match = re.fullmatch(r"/(developer|publisher|dev|pub|curator)/([A-Za-z0-9_-]{1,128})/?", parts.path)
        if match:
            return STORE + "/" + "/".join(match.groups()) + "/"
    return None


def parse(html):
    soup = BeautifulSoup(html, "html.parser")
    heading = soup.select_one(".curator_name")
    if not heading or not soup.select_one("#curator_avatar_image, .creator_grid_ctn"):
        return None
    title = heading.get_text(" ", strip=True)
    if not title:
        return None
    description = soup.select_one(".page_desc")
    meta = soup.select_one('meta[property="og:description"]')
    summary = description.get_text("\n", strip=True) if description else (meta.get("content", "") if meta else "")
    image = soup.select_one("#curator_avatar_image img, img.curator_avatar")
    meta_image = soup.select_one('meta[property="og:image"]')
    src = (image.get("src") if image else None) or (meta_image.get("content") if meta_image else None)
    logo = None
    if src:
        u = urlsplit(src)
        if u.scheme == "https" and not u.username and not u.password and (u.hostname or "").endswith(
            (".steamstatic.com", ".steamusercontent.com", ".akamaihd.net", ".cdn.queniuqe.com")
        ):
            logo = src
    return title[:300], logo, summary.strip()[:1500]


def load(db, kind, name, aids, registered, get):
    key = (kind, name)
    with db() as c:
        row = c.execute("SELECT * FROM company_profiles WHERE kind=? AND name=?", key).fetchone()
    record = dict(row) if row else {}
    if record and time.time() - record["checked"] < (7 * 86400 if record["state"] == "found" else 3600):
        return record
    with LOCK:
        if len(PENDING) < 12 and key not in PENDING:
            PENDING.add(key)
            POOL.submit(refresh, db, kind, name, aids, registered, get)
        pending = key in PENDING
    return record if record.get("homepage") else {"state": "pending" if pending else "retry"}


def refresh(db, kind, name, aids, registered, get):
    key = (kind, name)
    try:
        try:
            profile = discover(kind, name, aids, registered, get)
            state = "found" if profile else "missing"
        except Exception:
            profile, state = None, "retry"
        with db() as c:
            if profile:
                c.execute("INSERT OR REPLACE INTO company_profiles VALUES (?,?,?,?,?,?,?,?)",
                          (*key, *profile, int(time.time()), state))
            else:
                c.execute("""INSERT INTO company_profiles(kind,name,checked,state) VALUES (?,?,?,?)
                    ON CONFLICT(kind,name) DO UPDATE SET checked=excluded.checked,state=excluded.state""",
                          (*key, int(time.time()), state))
    finally:
        with LOCK:
            PENDING.discard(key)


def discover(kind, name, aids, registered, get):
    candidates = dict.fromkeys(filter(None, [homepage(registered or "")]))
    failed = False
    for aid in aids:
        try:
            page = get(f"{STORE}/app/{int(aid)}/", l="english")
            if not page.ok:
                failed |= page.status_code == 429 or page.status_code >= 500
                continue
            if not page.url.startswith(f"{STORE}/app/{int(aid)}/"):
                failed = True
                continue
            soup = BeautifulSoup(page.text, "html.parser")
            for link in soup.select(f"#{kind}s a[href], .dev_row a[href]"):
                if link.get_text(" ", strip=True).casefold() == name.casefold():
                    candidate = homepage(link["href"])
                    if candidate:
                        candidates[candidate] = None
        except Exception:
            failed = True
    for link in candidates:
        try:
            response = get(link, l="schinese")
            if response.ok and homepage(response.url):
                profile = parse(response.text)
                if profile:
                    return homepage(response.url), *profile
            failed |= response.status_code == 429 or response.status_code >= 500
        except Exception:
            failed = True
    if failed:
        raise RuntimeError("Steam profile lookup incomplete")
    return None


MANUAL_SCHEMA = """CREATE TABLE IF NOT EXISTS company_profile_bindings (
 kind TEXT NOT NULL, name TEXT NOT NULL, homepage TEXT NOT NULL, title TEXT,
 logo TEXT, description TEXT, checked INTEGER NOT NULL DEFAULT 0,
 PRIMARY KEY(kind,name))"""


def bind(db, kind, name, raw):
    try:
        link = homepage(raw) if raw.startswith("https://") else None
    except ValueError:
        link = None
    if not link:
        return False
    with db() as c:
        c.execute(MANUAL_SCHEMA)
        c.execute("""INSERT INTO company_profile_bindings(kind,name,homepage) VALUES (?,?,?)
            ON CONFLICT(kind,name) DO UPDATE SET homepage=excluded.homepage,
            title=NULL,logo=NULL,description=NULL,checked=0
            WHERE homepage<>excluded.homepage OR title IS NULL""", (kind, name, link))
    return True


def manual_profile(db, kind, name, get):
    key = (kind, name)
    with db() as c:
        c.execute(MANUAL_SCHEMA)
        row = c.execute("SELECT * FROM company_profile_bindings WHERE kind=? AND name=?", key).fetchone()
    if row is None:
        return None
    profile = dict(row)
    profile["manual"] = True
    profile["state"] = "found" if profile["title"] else "retry"
    link = profile["homepage"]
    if time.time() - profile["checked"] >= (7 * 86400 if profile["title"] else 3600):
        job = (*key, link)
        with LOCK:
            if len(PENDING) < 12 and job not in PENDING:
                PENDING.add(job)
                POOL.submit(update_manual, db, job, get)
            if job in PENDING and not profile["title"]:
                profile["state"] = "pending"
    return profile


def update_manual(db, job, get):
    kind, name, link = job
    try:
        metadata = None
        try:
            response = get(link, l="schinese")
            if response.ok and homepage(response.url):
                metadata = parse(response.text)
        except Exception:
            pass
        with db() as c:
            if metadata:
                c.execute("""UPDATE company_profile_bindings SET title=?,logo=?,description=?,checked=?
                    WHERE kind=? AND name=? AND homepage=?""", (*metadata, int(time.time()), kind, name, link))
            else:
                c.execute("""UPDATE company_profile_bindings SET checked=?
                    WHERE kind=? AND name=? AND homepage=?""", (int(time.time()), kind, name, link))
    finally:
        with LOCK:
            PENDING.discard(job)
