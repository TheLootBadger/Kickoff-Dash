#!/usr/bin/env python3
"""Kickoff Desk - Datenabruf fuer das Football-Dashboard (laeuft per GitHub Actions alle 30 Minuten).

Quellen (alle frei zugaenglich, ohne Schluessel):
  NFL, College    ESPN (site.api.espn.com): Spielplaene, Tabellen, Ranglisten, Spielerstatistik
  CFL             cfl.ca (Spielplan aus der Seite) + api.stats.cfl.ca (Tabelle, Teams)
  AFL             Squiggle-API (api.squiggle.com.au)
  GFL, EFA, AFLE  kicker.de (Spielplan und Tabelle als HTML)
  GFL 2           gfl.info (nur Tabelle)
  News            Google News RSS
Alle Quellen werden in eine einheitliche Form gebracht (Spiele + Tabellen) und als public/data.js geschrieben.
Zwischenstand liegt in work/ und wird von GitHub zwischengespeichert. FORCE=1 laedt alles sofort neu.
"""
import hashlib
import html
import json
import os
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

ROOT = os.path.dirname(os.path.abspath(__file__))
PUBLIC = os.path.join(ROOT, "public")
WORK = os.path.join(ROOT, "work")
CACHE = os.path.join(WORK, "cache")
LOGOS = os.path.join(PUBLIC, "logos")
STATE_FILE = os.path.join(WORK, "state.json")
FORCE = os.environ.get("FORCE", "") == "1"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
# Squiggle bittet um einen erkennbaren User-Agent
UA_SQUIGGLE = "KickoffDesk/1.0 (private dashboard; GitHub Actions)"

for d in (CACHE, LOGOS):
    os.makedirs(d, exist_ok=True)


# ---------- Hilfsfunktionen ----------
def now_ms():
    return int(time.time() * 1000)


def get(url, headers=None, binary=False, ua=UA):
    h = {"User-Agent": ua, "Accept": "*/*", "Accept-Language": "de,en;q=0.8"}
    h.update(headers or {})
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=30) as r:
        data = r.read()
        final = r.geturl() if hasattr(r, "geturl") else url
    if binary:
        return data
    txt = data.decode("utf-8", "replace")
    get.last_url = final
    return txt


get.last_url = ""


def get_json(url, headers=None, ua=UA):
    return json.loads(get(url, headers, ua=ua))


def cache_path(key):
    return os.path.join(CACHE, re.sub(r"[^A-Za-z0-9_-]", "_", key) + ".json")


def load(key):
    try:
        with open(cache_path(key), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def ms_iso(s):
    return int(datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp() * 1000)


def text(h):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", h or ""))).strip()


def num(v):
    try:
        return int(float(str(v).strip().replace("+", "").replace(",", ".")))
    except Exception:
        return None


def fnum(v):
    try:
        return float(str(v).strip().replace(",", "."))
    except Exception:
        return None


def side(name, logo=None, score=None):
    return {"name": name, "logo": logo, "score": score}


def game(gid, t, home, away, state, ot="", det="", comp=""):
    """Einheitliches Spiel: state pre | in | post, ot '' | 'OT'."""
    return {"id": str(gid), "t": t, "home": home, "away": away, "state": state, "ot": ot, "det": det, "comp": comp}


def row(pos, name, logo=None, gp=None, w=None, l=None, t=None, pf=None, pa=None, pct=None, pts=None, rec=None):
    return {"pos": pos, "name": name, "logo": logo, "gp": gp, "w": w, "l": l, "t": t, "pf": pf, "pa": pa,
            "pct": pct, "pts": pts, "rec": rec}


# ---------- Konfiguration und Zustand ----------
with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f:
    cfg = json.load(f)

S = {"at": {}, "err": {}, "news": {}, "logos": {}, "champ": {}}
if os.path.exists(STATE_FILE):
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            S.update(json.load(f))
    except Exception:
        pass
for k in ("at", "err", "news", "logos", "champ"):
    if not isinstance(S.get(k), dict):
        S[k] = {}


def due(key, minutes):
    return FORCE or now_ms() - int(S["at"].get(key, 0)) > minutes * 60e3


def attempt(key, label, minutes, fn):
    """Fuehrt fn() aus, wenn faellig, und speichert das Ergebnis. Fehler erscheinen in der Seite unter Info."""
    if not due(key, minutes):
        return
    try:
        data = fn()
        with open(cache_path(key), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        S["at"][key] = now_ms()
        S["err"].pop(key, None)
    except Exception as e:  # noqa: BLE001
        S["err"][key] = f"{label}: {e}"


teams = cfg.get("teams", [])
leagues = {l["id"]: l for l in cfg.get("leagues", [])}
players = cfg.get("players", [])
YEAR = datetime.now(timezone.utc).year

# ---------- ESPN: NFL und College ----------
ESPN = "https://site.api.espn.com/apis/"


def espn_side(c):
    t = c.get("team") or {}
    sc = c.get("score")
    if isinstance(sc, dict):
        sc = sc.get("displayValue") if sc.get("displayValue") is not None else sc.get("value")
    logo = ((t.get("logos") or [{}])[0] or {}).get("href") or t.get("logo")
    return side(t.get("displayName") or t.get("name"), logo, num(sc))


def espn_event(ev, comp=""):
    c = (ev.get("competitions") or [{}])[0]
    st = ((c.get("status") or ev.get("status") or {}).get("type") or {})
    state = st.get("state") or "pre"
    cs = c.get("competitors") or []
    h = next((x for x in cs if x.get("homeAway") == "home"), cs[0] if cs else {})
    a = next((x for x in cs if x.get("homeAway") == "away"), cs[-1] if cs else {})
    det = st.get("shortDetail") or "" if state == "in" else ""
    ot = "OT" if state == "post" and "OT" in (st.get("detail") or st.get("shortDetail") or "") else ""
    hs, as_ = espn_side(h), espn_side(a)
    if state == "pre":
        hs["score"] = as_["score"] = None
    if st.get("name") in ("STATUS_POSTPONED", "STATUS_CANCELED"):
        det = "Abgesagt" if st.get("name") == "STATUS_CANCELED" else "Verschoben"
    wk = (ev.get("week") or {}).get("text") or ""
    return game(ev.get("id"), ms_iso(ev["date"]), hs, as_, state, ot, det, f"{comp} · {wk}" if wk else comp)


def nfl_schedule(abbr):
    out = {}
    for stype in (2, 3):
        j = get_json(ESPN + f"site/v2/sports/football/nfl/teams/{abbr}/schedule?seasontype={stype}")
        for ev in j.get("events") or []:
            g = espn_event(ev, "NFL" if stype == 2 else "NFL Playoffs")
            out[g["id"]] = g
    return list(out.values())


def nfl_standings():
    j = get_json(ESPN + "v2/sports/football/nfl/standings?level=3")
    out = []
    for conf in j.get("children") or []:
        for div in conf.get("children") or []:
            rows = []
            for e in (div.get("standings") or {}).get("entries") or []:
                s = {x.get("name"): x.get("value") for x in e.get("stats") or []}
                t = e.get("team") or {}
                w, l, tie = num(s.get("wins")), num(s.get("losses")), num(s.get("ties"))
                rows.append(row(0, t.get("displayName"), ((t.get("logos") or [{}])[0] or {}).get("href"),
                                (w or 0) + (l or 0) + (tie or 0), w, l, tie, num(s.get("pointsFor")),
                                num(s.get("pointsAgainst")), s.get("winPercent")))
            rows.sort(key=lambda r: (-(r["pct"] or 0), -((r["pf"] or 0) - (r["pa"] or 0))))
            for i, r in enumerate(rows):
                r["pos"] = i + 1
            out.append({"name": div.get("name") or "", "rows": rows})
    return out


def ncaa_rankings():
    j = get_json(ESPN + "site/v2/sports/football/college-football/rankings")
    want = {"Playoff Committee Rankings": "CFP-Rangliste", "AP Top 25": "AP Top 25"}
    out = []
    for r in j.get("rankings") or []:
        if r.get("name") not in want:
            continue
        rows = []
        for x in r.get("ranks") or []:
            t = x.get("team") or {}
            nm = f"{t.get('location') or ''} {t.get('name') or ''}".strip() or t.get("nickname")
            rows.append(row(x.get("current"), nm, ((t.get("logos") or [{}])[0] or {}).get("href") or t.get("logo"),
                            rec=x.get("recordSummary")))
        out.append({"name": want[r["name"]], "rows": rows})
    out.sort(key=lambda g: 0 if g["name"].startswith("CFP") else 1)
    return out


def espn_final(path, pick):
    """Sieger des letzten abgeschlossenen Finales (NFL: Super Bowl, College: CFP-Finale)."""
    for y in (YEAR, YEAR - 1):
        j = get_json(ESPN + f"site/v2/sports/football/{path}&dates={y}")
        for ev in j.get("events") or []:
            c = (ev.get("competitions") or [{}])[0]
            notes = " ".join(n.get("headline") or "" for n in c.get("notes") or [])
            if not pick(notes) or ((ev.get("status") or {}).get("type") or {}).get("state") != "post":
                continue
            w = next((x for x in c.get("competitors") or [] if x.get("winner")), None)
            if w:
                t = ms_iso(ev["date"])
                lbl = notes.strip() if "Super Bowl" in notes else f"CFP-Finale {datetime.fromtimestamp(t / 1000, timezone.utc).year}"
                return {"champ": (w.get("team") or {}).get("displayName"), "champYear": lbl, "t": t}
    return None


# ---------- NFL-Spieler (ESPN Gamelog) ----------
STATN = {"receptions": "Rec", "receivingTargets": "Targets", "receivingYards": "Rec-Yds", "receivingTouchdowns": "Rec-TD",
         "rushingAttempts": "Läufe", "rushingYards": "Lauf-Yds", "rushingTouchdowns": "Lauf-TD",
         "completions": "Comp", "passingAttempts": "Pässe", "passingYards": "Pass-Yds", "passingTouchdowns": "Pass-TD",
         "interceptions": "INT", "totalTackles": "Tackles", "soloTackles": "Solo", "sacks": "Sacks",
         "fieldGoalsMade": "FG", "fieldGoalAttempts": "FG-Vers.", "longFieldGoalMade": "FG lang",
         "extraPointsMade": "XP", "yardsPerReception": "Ø Yds", "longReception": "Längster", "yardsPerRushAttempt": "Ø Lauf", "longRushing": "Längster Lauf",
         "fumblesLost": "Fum. verl.", "fumblesForced": "FF", "kicksBlocked": "Geblockt", "QBRating": "Rating", "completionPct": "Comp %", "totalKickingPoints": "Punkte", "fumbles": "Fumbles", "passesDefended": "PD"}


def nfl_player(pid):
    base = "https://site.web.api.espn.com/apis/common/v3/sports/football/nfl/athletes/"
    a = (get_json(base + str(pid)).get("athlete") or {})
    t = a.get("team") or {}
    out = {"name": a.get("displayName"), "team": t.get("displayName"), "teamLogo": (t.get("logos") or [{}])[0].get("href")
           if t.get("logos") else t.get("logo"), "pos": (a.get("position") or {}).get("abbreviation"),
           "status": (a.get("status") or {}).get("name"), "games": []}
    try:
        gl = get_json(base + f"{pid}/gamelog")
    except Exception:
        return out
    names = gl.get("names") or []
    evs = gl.get("events") or {}
    rows = []
    for stp in gl.get("seasonTypes") or []:
        for cat in stp.get("categories") or []:
            for e in cat.get("events") or []:
                meta = evs.get(str(e.get("eventId"))) or {}
                stats = [[STATN.get(n, n), v] for n, v in zip(names, e.get("stats") or []) if v not in (None, "-", "")]
                rows.append({"id": str(e.get("eventId")), "t": ms_iso(meta["gameDate"]) if meta.get("gameDate") else 0,
                             "atVs": meta.get("atVs"), "res": meta.get("gameResult"), "score": meta.get("score"),
                             "opp": (meta.get("opponent") or {}).get("displayName"),
                             "oppLogo": (meta.get("opponent") or {}).get("logo"), "stats": stats})
    seen, games = set(), []
    for r in sorted(rows, key=lambda r: -r["t"]):
        if r["id"] not in seen:
            seen.add(r["id"]); games.append(r)
    out["games"] = games[:6]
    return out


# ---------- CFL (cfl.ca Spielplan + api.stats.cfl.ca) ----------
def nuxt_payload(page):
    m = re.search(r'<script[^>]*id="__NUXT_DATA__"[^>]*>(.*?)</script>', page, re.S)
    if not m:
        raise ValueError("keine Spieldaten in der Seite")
    return json.loads(m.group(1))


def nuxt_val(D, i, depth=0):
    """Loest einen Wert aus dem Nuxt-Datenformat auf (Zahlen sind Verweise auf Positionen)."""
    if not isinstance(i, int) or isinstance(i, bool):
        return i
    if i < 0 or i >= len(D) or depth > 6:
        return None
    v = D[i]
    if isinstance(v, list):
        if v and isinstance(v[0], str) and v[0] in ("Reactive", "ShallowReactive", "Ref", "ShallowRef", "EmptyRef"):
            return nuxt_val(D, v[1], depth + 1)
        return [nuxt_val(D, x, depth + 1) for x in v]
    if isinstance(v, dict):
        return {k: nuxt_val(D, x, depth + 1) for k, x in v.items()}
    return v


def cfl_teams():
    out = {}
    for t in get_json("https://api.stats.cfl.ca/teams"):
        region = (t.get("region_label") or "").title().replace("Bc", "BC")
        nm = t.get("name") or ""
        if nm.isupper():
            nm = nm.title()
        ab = (t.get("abbreviation") or "").lower()
        out[t["ID"]] = {"name": f"{region} {nm}".strip(), "abbr": ab,
                        "logo": f"https://content.cfl.ca/logos/{'ssk' if ab == 'ssk' else ab}-primary.svg"}
    return out


KIND = {"preseason": "Preseason", "regularSeason": "", "postSeason": "Playoffs", "greyCup": "Grey Cup"}


def cfl_games(year, T):
    D = nuxt_payload(get(f"https://cfl.ca/schedule/{year}/"))
    out = []
    for i, v in enumerate(D):
        if not (isinstance(v, dict) and "home_team_id" in v and "start_at" in v):
            continue
        g = {k: nuxt_val(D, x) for k, x in v.items() if k in ("ID", "start_at", "home_team_id", "away_team_id",
                                                               "home_team_score", "away_team_score", "game_status",
                                                               "kind", "week", "season_id")}
        if not g.get("start_at"):
            continue
        kind = g.get("kind") or ""
        if kind == "preseason":
            continue
        h, a = T.get(g.get("home_team_id")) or {}, T.get(g.get("away_team_id")) or {}
        status = g.get("game_status")
        state = "post" if status == "Finished" else "pre" if not status else "in"
        hs = g.get("home_team_score") if state != "pre" else None
        as_ = g.get("away_team_score") if state != "pre" else None
        wk = g.get("week")
        comp = "CFL" + (f" · {KIND.get(kind)}" if KIND.get(kind) else (f" · Woche {wk}" if isinstance(wk, int) and wk > 0 else ""))
        out.append(game(f"cfl{g.get('ID') or i}", ms_iso(g["start_at"]), side(h.get("name") or "?", h.get("logo"), num(hs)),
                        side(a.get("name") or "?", a.get("logo"), num(as_)), state, "", "", comp))
    return out


def cfl_all():
    T = cfl_teams()
    seasons = get_json("https://api.stats.cfl.ca/seasons")
    y = max(seasons) if seasons else YEAR
    games = cfl_games(y, T)
    try:
        games += cfl_games(y + 1, T)   # Spielplan der naechsten Saison, sobald veroeffentlicht
    except Exception:
        pass
    st = get_json(f"https://api.stats.cfl.ca/standings/{y}").get("data") or {}
    tab = []
    for div in ("west", "east"):
        rows = []
        for s in ((st.get("divisions") or {}).get(div) or {}).get("standings") or []:
            t = T.get(s.get("team_id")) or {}
            rows.append(row(s.get("place"), t.get("name") or s.get("abbreviation"), t.get("logo"), s.get("games_played"),
                            s.get("wins"), s.get("losses"), s.get("ties"), s.get("points_for"), s.get("points_against"),
                            s.get("winning_percentage"), s.get("points")))
        if rows:
            tab.append({"name": f"{div.title()} Division", "rows": sorted(rows, key=lambda r: r["pos"] or 99)})
    return {"games": games, "table": tab, "season": y}


# ---------- AFL (Squiggle) ----------
SQ = "https://api.squiggle.com.au/"


def afl_all():
    logos = {t["id"]: "https://squiggle.com.au" + t["logo"] for t in get_json(SQ + "?q=teams", ua=UA_SQUIGGLE).get("teams") or []
             if t.get("logo")}
    games, played_year = [], YEAR
    for y in (YEAR, YEAR + 1):
        gs = get_json(SQ + f"?q=games;year={y}", ua=UA_SQUIGGLE).get("games") or []
        if any((g.get("complete") or 0) > 0 for g in gs):
            played_year = y
        for g in gs:
            c = g.get("complete") or 0
            state = "post" if c >= 100 else "in" if c > 0 else "pre"
            sc = lambda k: g.get(k) if state != "pre" else None
            rn = "Grand Final" if g.get("is_grand_final") else (g.get("roundname") or "")
            games.append(game(f"afl{g.get('id')}", int(g.get("unixtime") or 0) * 1000,
                              side(g.get("hteam"), logos.get(g.get("hteamid")), sc("hscore")),
                              side(g.get("ateam"), logos.get(g.get("ateamid")), sc("ascore")),
                              state, "", (g.get("timestr") or "") if state == "in" else "", f"AFL · {rn}" if rn else "AFL"))
    st = get_json(SQ + f"?q=standings;year={played_year}", ua=UA_SQUIGGLE).get("standings") or []
    rows = [row(s.get("rank"), s.get("name"), logos.get(s.get("id")), s.get("played"), s.get("wins"), s.get("losses"),
                s.get("draws"), s.get("for"), s.get("against"), s.get("percentage"), s.get("pts")) for s in st]
    rows.sort(key=lambda r: r["pos"] or 99)
    return {"games": games, "table": [{"name": f"Saison {played_year}", "rows": rows}] if rows else []}


# ---------- kicker.de: GFL, EFA, AFLE ----------
KICK = "https://www.kicker.de/"


def kick_logo(h):
    m = re.search(r"(https://mediadb\.kicker\.de/[^\s\"']+?\.(?:png|svg|jpg))", h or "")
    return m.group(1) if m else None


def kick_name(s):
    return re.sub(r"\s*\((?:M|N|A|P)\)\s*$", "", text(s)).strip()


def kick_games(slug, label):
    """Alle Spiele einer Saison (Spieltag -1 = komplette Saison). Neueste Saison zuerst versuchen."""
    page, year = None, None
    for y in (YEAR + 1, YEAR, YEAR - 1):
        p = get(KICK + f"{slug}/spieltag/{y}/-1")
        if get.last_url.rstrip("/").endswith(f"/{y}/-1") and "SportsEvent" in p:
            page, year = p, y
            break
    if not page:
        return [], None
    out = []
    for cell in re.split(r'<div class="kick__v100-gameCell kick__v100-gameCell--', page)[1:]:
        m = re.search(r'<script type="application/ld\+json">\s*(\{.*?\})\s*</script>', cell, re.S)
        if not m:
            continue
        try:
            ld = json.loads(html.unescape(m.group(1)))
        except Exception:
            continue
        names = [kick_name(x) for x in re.findall(r'gameCell__team__name">(.*?)<span', cell, re.S)]
        logos = [kick_logo(x) for x in re.findall(r'gameCell__team__logo">(.*?)</div>', cell, re.S)]
        sb = re.search(r'kick__v100-scoreBoard(.*?)</a>', cell, re.S)
        scores = [num(x) for x in re.findall(r'scoreHolder__score">\s*(\d+)\s*<', sb.group(1) if sb else "")]
        t = ms_iso(ld["startDate"]) if ld.get("startDate") else 0
        live = bool(sb and "--live" in sb.group(0)[:200])
        state = "in" if (live and len(scores) >= 2) else "post" if len(scores) >= 2 else "pre"
        hn = names[0] if names else kick_name(ld.get("homeTeam", {}).get("name", ""))
        an = names[1] if len(names) > 1 else kick_name(ld.get("awayTeam", {}).get("name", ""))
        gid = re.search(r"-(\d+)/", ld.get("url") or "")
        out.append(game(f"k{gid.group(1) if gid else len(out)}", t,
                        side(hn, logos[0] if logos else None, scores[0] if len(scores) >= 2 else None),
                        side(an, logos[1] if len(logos) > 1 else None, scores[1] if len(scores) >= 2 else None),
                        state, "", "", label))
    return out, year


def kick_table(path):
    page = get(KICK + path)
    out = []
    for m in re.finditer(r'(?:<h3[^>]*tableheadline[^>]*>(.*?)</h3>.*?)?<table class="kick__table[^"]*kick__table--ranking[^"]*">(.*?)</table>',
                         page, re.S):
        rows = []
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", m.group(2), re.S):
            if "<th" in tr:
                continue
            rank = re.search(r'kick__table--ranking__rank[^"]*">\s*(\d+)', tr)
            nm = re.search(r'kick__table--show-desktop">(.*?)</span>', tr, re.S) or \
                re.search(r'ranking__teamname[^>]*>(.*?)</td>', tr, re.S)
            nums = re.findall(r'kick__table--ranking__number[^"]*">\s*([\d,.\-]+)\s*<', tr)
            pct = re.search(r'kick__table--ranking__master[^"]*">\s*([\d,.]+)\s*<', tr)
            if not nm:
                continue
            n = [num(x) for x in nums] + [None] * 4
            rows.append(row(num(rank.group(1)) if rank else None, kick_name(nm.group(1)), kick_logo(tr),
                            n[0], n[1], n[2], n[3], None, None, fnum(pct.group(1)) if pct else None))
        # Plaetze fuer gleichplatzierte Teams auffuellen
        last = 0
        for r in rows:
            r["pos"] = r["pos"] or last
            last = r["pos"]
        if rows:
            out.append({"name": text(m.group(1) or ""), "rows": rows})
    return out


def kick_all(l):
    games, year = kick_games(l["slug"], l["name"])
    if l.get("playoffs"):
        try:
            pg, _ = kick_games(l["playoffs"], f"{l['name']} Playoffs")
            games += pg
        except Exception:
            pass
    return {"games": games, "table": kick_table(l["table"]), "season": year}


# ---------- gfl.info: Tabelle GFL 2 (Spiele laedt die Seite nur per Skript nach, daher nur Tabelle) ----------
def gflinfo_table(path):
    page = get("https://gfl.info/" + path)
    out = []
    parts = re.split(r'<h2 class="elementor-heading-title[^"]*">\s*(Gruppe[^<]*)</h2>', page)
    for name, chunk in zip(parts[1::2], parts[2::2]):
        m = re.search(r'<div class="tabelle">(.*?)(?:<h2 |$)', chunk, re.S)
        if not m:
            continue
        rows = []
        for it in re.findall(r'<div class="tbl-item"><div class="tbl-item-l">(.*?)</div></div>', m.group(1), re.S):
            rank = re.search(r'tbl-text rank">\s*(\d+)', it)
            nm = re.search(r'tbl-text team">(.*?)</p>', it, re.S)
            img = re.search(r'<img[^>]+src="([^"]+)"', it)
            rec = re.search(r'lgnd-record">\s*(\d+)-(\d+)(?:-(\d+))?', it)
            td = re.search(r'lgnd-td">\s*(\d+):(\d+)', it)
            if not nm:
                continue
            w, l, t = (num(rec.group(1)), num(rec.group(2)), num(rec.group(3)) or 0) if rec else (None, None, None)
            gp = (w or 0) + (l or 0) + (t or 0) if rec else None
            logo = img.group(1) if img else None
            if logo and logo.startswith("/"):
                logo = "https://gfl.info" + logo
            rows.append(row(num(rank.group(1)) if rank else None, text(nm.group(1)), logo, gp, w, l, t,
                            num(td.group(1)) if td else None, num(td.group(2)) if td else None,
                            round((w + t / 2) / gp, 3) if gp else None))
        rows.sort(key=lambda r: r["pos"] or 99)
        if rows:
            out.append({"name": text(name), "rows": rows})
    if not out:
        raise ValueError("Tabelle nicht gefunden (Seitenaufbau geändert?)")
    return out


# ---------- Abruf ----------
nfl_abbrs = sorted({t["espn"] for t in teams if t.get("espn")})
for lid, l in leagues.items():
    src = l.get("src")
    if src == "espn":
        attempt("nfl:table", "NFL-Tabelle", 60, nfl_standings)
        attempt("champ:nfl", "NFL-Meister", 12 * 60,
                lambda: espn_final("nfl/scoreboard?seasontype=3&week=5", lambda n: "Super Bowl" in n))
        for ab in nfl_abbrs:
            attempt(f"nfl:s:{ab}", f"NFL-Spielplan {ab.upper()}", 30, lambda ab=ab: nfl_schedule(ab))
    elif src == "ncaa":
        attempt("lg:ncaa", "College-Ranglisten", 6 * 60, lambda: {"games": [], "table": ncaa_rankings()})
        attempt("champ:ncaa", "College-Meister", 12 * 60,
                lambda: espn_final("college-football/scoreboard?seasontype=3&week=999&groups=80", lambda n: "National Championship" in n))
    elif src == "cfl":
        attempt("lg:cfl", "CFL", 60, cfl_all)
    elif src == "squiggle":
        attempt("lg:afl", "AFL", 60, afl_all)
    elif src == "kicker":
        attempt(f"lg:{lid}", l["name"], 60, lambda l=l: kick_all(l))
    elif src == "gflinfo":
        attempt(f"lg:{lid}", l["name"], 60, lambda l=l: {"games": [], "table": gflinfo_table(l["table"])})

for p in players:
    attempt(f"nfl:p:{p['espn']}", f"Spieler {p['name']}", 60, lambda p=p: nfl_player(p["espn"]))

# ---------- News (Google News RSS) ----------
_pn = cfg.get("playerNews")
for t in teams + ([{"key": "_players", "short": "Spieler", "news": _pn["query"], "lang": _pn.get("lang", "de-DE")}] if _pn else []):
    k = f"news:{t['key']}"
    if not t.get("news") or not due(k, 45):
        continue
    try:
        hl = t.get("lang", "de-DE")
        lang, gl = (hl.split("-") + [hl.upper()])[:2]
        url = (f"https://news.google.com/rss/search?q={urllib.parse.quote(t['news'])}"
               f"&hl={hl}&gl={gl}&ceid={gl}:{lang}")
        root = ET.fromstring(get(url))
        items = []
        for it in root.iter("item"):
            ts = 0
            try:
                ts = int(parsedate_to_datetime(it.findtext("pubDate")).timestamp() * 1000)
            except Exception:
                pass
            items.append({"h": it.findtext("title") or "", "u": it.findtext("link") or "", "t": ts,
                          "s": it.findtext("source") or ""})
            if len(items) >= 10:
                break
        S["news"][t["key"]] = items
        S["at"][k] = now_ms()
        S["err"].pop(k, None)
    except Exception as e:  # noqa: BLE001
        S["err"][k] = f"News {t['short']}: {e}"

# ---------- Zusammenbauen ----------
team_res = []
for t in teams:
    try:
        team_res.append((t, re.compile(t.get("match") or "^$", re.I)))
    except re.error:
        pass


def mine(g, lid):
    return any(lid in (t.get("leagues") or []) and (rx.search(g["home"]["name"] or "") or rx.search(g["away"]["name"] or ""))
               for t, rx in team_res)


def winner(g):
    h, a = g["home"], g["away"]
    if h["score"] is None or a["score"] is None or h["score"] == a["score"]:
        return None
    return h["name"] if h["score"] > a["score"] else a["name"]


def year_of(g):
    return datetime.fromtimestamp(g["t"] / 1000, timezone.utc).year


def champion(lid, l, d):
    """Meister automatisch bestimmen. None = (noch) nicht eindeutig, dann bleibt der zuletzt bekannte Meister."""
    src, games = l.get("src"), d.get("games") or []
    if src in ("espn", "ncaa"):
        return load(f"champ:{lid}")
    if src == "cfl":
        fin = [g for g in games if "Grey Cup" in (g.get("comp") or "") and g["state"] == "post"]
    elif src == "squiggle":
        fin = [g for g in games if "Grand Final" in (g.get("comp") or "") and g["state"] == "post"]
    elif src == "kicker":
        # Finale = letztes Spiel der Saison, allein an seinem Tag, und danach steht nichts mehr an
        done = sorted([g for g in games if g["state"] == "post"], key=lambda g: g["t"])
        if not done or any(g["state"] != "post" and g["t"] >= done[-1]["t"] - 864e5 for g in games):
            return None
        last = done[-1]
        if l.get("playoffs") and "Playoffs" not in (last.get("comp") or ""):
            return None
        same_day = [g for g in done if abs(g["t"] - last["t"]) < 12 * 36e5]
        fin = [last] if len(same_day) == 1 else []
    else:
        return None
    fin.sort(key=lambda g: g["t"])
    if not fin or not winner(fin[-1]):
        return None
    g = fin[-1]
    label = l.get("finalName") or {"cfl": "Grey Cup", "squiggle": "Grand Final"}.get(src, "Finale")
    return {"champ": winner(g), "champYear": f"{label} {year_of(g)}", "t": g["t"]}


S.setdefault("champ", {})
L = {}
for lid, l in leagues.items():
    d = {"games": [], "table": []}
    if l.get("src") == "espn":
        d["table"] = load("nfl:table") or []
        seen = {}
        for ab in nfl_abbrs:
            for g in load(f"nfl:s:{ab}") or []:
                seen[g["id"]] = g
        d["games"] = list(seen.values())
    elif l.get("src") != "none":
        d = load(f"lg:{lid}") or d
    found = champion(lid, l, d)
    if found and found.get("champ") and (found.get("t") or 0) >= (S["champ"].get(lid) or {}).get("t", 0):
        S["champ"][lid] = found
    # nur Spiele der eigenen Teams behalten (haelt data.js klein)
    d["games"] = [g for g in d.get("games") or [] if mine(g, lid)]
    ch = S["champ"].get(lid) or {}
    L[lid] = {**{k: l.get(k) for k in ("id", "name", "region", "champ", "champYear", "note", "cols", "filterMine")},
              **({"champ": ch["champ"], "champYear": ch.get("champYear"), "champAuto": True} if ch.get("champ") else {}),
              "games": d["games"], "table": d.get("table") or [], "season": d.get("season")}

P = []
for p in players:
    d = load(f"nfl:p:{p['espn']}")
    P.append({"id": p["espn"], "name": (d or {}).get("name") or p["name"], "note": p.get("note"),
              **({k: d.get(k) for k in ("team", "teamLogo", "pos", "status", "games")} if d else {"games": []})})

# ---------- Logos herunterladen (einmalig je Logo) ----------
urls = set()
for l in L.values():
    for g in l["games"]:
        for s in (g["home"], g["away"]):
            if s.get("logo"):
                urls.add(s["logo"])
    for grp in l["table"]:
        for r in grp["rows"]:
            if r.get("logo"):
                urls.add(r["logo"])
for p in P:
    for u in [p.get("teamLogo")] + [g.get("oppLogo") for g in p.get("games") or []]:
        if u:
            urls.add(u)
downloads = 0
for u in sorted(urls):
    have = S["logos"].get(u)
    if have == "" or (have and os.path.exists(os.path.join(PUBLIC, have))) or downloads >= 200:
        continue
    downloads += 1
    ext = ".svg" if ".svg" in u.lower() else ".png"
    rel = f"logos/{hashlib.md5(u.encode()).hexdigest()[:12]}{ext}"
    try:
        data = get(u, binary=True, ua=UA_SQUIGGLE if "squiggle" in u else UA)
        if len(data) < 60:
            raise ValueError("leer")
        with open(os.path.join(PUBLIC, rel), "wb") as f:
            f.write(data)
        S["logos"][u] = rel
    except Exception:
        S["logos"][u] = ""

# ---------- Ausgabe ----------
S["updated"] = now_ms()
pub = {"updated": S["updated"], "teams": teams, "leagues": L, "players": P,
       "news": S["news"], "err": S["err"], "logos": {k: v for k, v in S["logos"].items() if v}}
tmp = os.path.join(PUBLIC, "data.js.tmp")
with open(tmp, "w", encoding="utf-8") as f:
    f.write("window.KICK=" + json.dumps(pub, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/") + ";\n")
os.replace(tmp, os.path.join(PUBLIC, "data.js"))
with open(STATE_FILE, "w", encoding="utf-8") as f:
    json.dump(S, f, ensure_ascii=False)
print(f"fertig: {len(L)} Ligen, {len(P)} Spieler, {downloads} neue Logos, {len(S['err'])} Fehler")
for v in S["err"].values():
    print("  -", v)
