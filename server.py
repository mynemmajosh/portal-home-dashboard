"""
Portal Dashboard server.

Serves a dashboard page for a Facebook Portal (or any browser) that shows:
  * a slideshow of photos from one or more Immich accounts
  * live snapshots from Frigate cameras
  * a live doorbell pop-up (video, listen and talk) when the Reolink doorbell is pressed
  * weather, calendars, bin days, missed visitors and a night mode

Setup: copy config.example.json to config.json and fill it in (see README.md).
Run:   python server.py      then open  http://<server-ip>:8090  on the Portal.
"""
import asyncio
import json
import logging
import random
import re
import time
from pathlib import Path

from aiohttp import ClientSession, ClientTimeout, CookieJar, TCPConnector, WSMsgType, web

BASE = Path(__file__).resolve().parent
# utf-8-sig: also accepts files saved by Windows Notepad (which adds a BOM)
CFG = json.loads((BASE / "config.json").read_text(encoding="utf-8-sig"))

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("portal")

UUID_RE = re.compile(r"^[0-9a-fA-F-]{36}$")

# Shared ring state: the page polls this and shows an alert when ring_id changes.
STATE = {"ring_id": 0, "ring_time": 0.0}

# Visitor snapshots taken when the doorbell rings (newest first, kept in memory)
VISITORS: list = []
MAX_VISITORS = 20
APP: dict = {}


def trigger_ring(source: str) -> None:
    # Ignore repeat presses within 5 seconds
    if time.time() - STATE["ring_time"] < 5:
        return
    STATE["ring_id"] += 1
    STATE["ring_time"] = time.time()
    log.info("Doorbell ring #%s (from %s)", STATE["ring_id"], source)
    try:
        asyncio.get_running_loop().create_task(save_visitor(STATE["ring_id"], STATE["ring_time"]))
    except RuntimeError:
        pass


def doorbell_camera() -> str:
    d = CFG.get("dashboard", {})
    return d.get("doorbell_camera") or (CFG["frigate"]["cameras"] or [""])[0]


async def save_visitor(ring_id: int, ring_time: float) -> None:
    """Grab a doorbell snapshot a moment after the press, for the 'missed visitors' list."""
    session = APP.get("http")
    if session is None:
        return
    await asyncio.sleep(1.5)  # give the person a moment to be in frame
    jpg = await fetch_frigate_jpg(session, doorbell_camera(), "720")
    if not jpg:
        log.warning("Couldn't save visitor snapshot from %s", doorbell_camera())
        return
    VISITORS.insert(0, {"id": ring_id, "time": ring_time, "jpg": jpg})
    del VISITORS[MAX_VISITORS:]


# ---------------------------------------------------------------- Immich

def immich_keys() -> list:
    """One API key per Immich user. Accepts "api_keys": [...] or the older single "api_key"."""
    im = CFG["immich"]
    keys = im.get("api_keys") or [im.get("api_key")]
    return [k for k in keys if k and not k.startswith("PASTE_")]


def _easter(y: int):
    import datetime as dt
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = (h + l - 7 * m + 114) % 31 + 1
    return dt.date(y, month, day)


def todays_birthdays(preview: bool = False) -> list:
    """Names from config "birthdays" whose birthday is today (or, for a preview, the first one)."""
    import datetime as dt
    from zoneinfo import ZoneInfo
    today = dt.datetime.now(ZoneInfo(CFG.get("timezone", "Europe/London"))).date()
    people = [b for b in CFG.get("birthdays", []) if b.get("name") and b.get("date")]
    names = [b["name"] for b in people if b["date"][5:] == today.strftime("%m-%d")]
    if not names and preview and people:
        names = [people[0]["name"]]
    return names


async def immich_person_ids(session: ClientSession, key: str, name: str) -> list:
    """Immich face-recognition people called `name` (in this account)."""
    try:
        async with session.get(f"{CFG['immich']['url'].rstrip('/')}/api/search/person",
                               params={"name": name, "withHidden": "false"},
                               headers={"x-api-key": key, "Accept": "application/json"}) as r:
            if r.status != 200:
                return []
            people = await r.json()
        exact = [p["id"] for p in people if (p.get("name") or "").strip().lower() == name.lower()]
        return exact or [p["id"] for p in people if (p.get("name") or "").lower().startswith(name.lower())][:1]
    except Exception:
        return []


def theme_windows(theme: str) -> list:
    """Date ranges in past years for a seasonal theme, e.g. Christmases gone by.
    Christmas uses a few random years (plenty of photos); one-day themes look through all of the last 20."""
    import datetime as dt
    this_year = dt.date.today().year
    years = 6 if theme == "christmas" else 20
    picks = random.sample(range(this_year - 20, this_year), years)
    out = []
    for y in picks:
        if theme == "christmas":
            out.append((dt.date(y, 12, 18), dt.date(y, 12, 27)))
        elif theme == "newyear":
            out.append((dt.date(y, 12, 31), dt.date(y + 1, 1, 1)))
        elif theme == "valentines":
            out.append((dt.date(y, 2, 14), dt.date(y, 2, 14)))
        elif theme == "easter":
            e = _easter(y)
            out.append((e - dt.timedelta(days=1), e + dt.timedelta(days=1)))
        elif theme == "halloween":
            out.append((dt.date(y, 10, 31), dt.date(y, 10, 31)))
        elif theme == "bonfire":
            out.append((dt.date(y, 11, 5), dt.date(y, 11, 5)))
        elif theme == "mayfourth":
            out.append((dt.date(y, 5, 4), dt.date(y, 5, 4)))
        elif theme == "pancakeday":
            p = _easter(y) - dt.timedelta(days=47)
            out.append((p, p))
        elif theme == "stpatricks":
            out.append((dt.date(y, 3, 17), dt.date(y, 3, 17)))
        elif theme == "mothersday":
            m = _easter(y) - dt.timedelta(days=21)
            out.append((m, m))
        elif theme == "fathersday":
            f = dt.date(y, 6, 15)
            f += dt.timedelta(days=(6 - f.weekday()) % 7)       # 3rd Sunday of June
            out.append((f, f))
    return out


async def immich_random_for(session: ClientSession, key: str, size: int, window=None, person_ids=None) -> list:
    im = CFG["immich"]
    body = {"size": size, "type": "IMAGE", "withExif": True}
    if person_ids:
        body["personIds"] = person_ids
    if window:
        body["takenAfter"] = f"{window[0].isoformat()}T00:00:00.000Z"
        body["takenBefore"] = f"{window[1].isoformat()}T23:59:59.999Z"
    if im.get("album_id"):
        body["albumIds"] = [im["album_id"]]
    if im.get("favorites_only"):
        body["isFavorite"] = True
    try:
        async with session.post(
            f"{im['url'].rstrip('/')}/api/search/random",
            json=body,
            headers={"x-api-key": key, "Accept": "application/json"},
        ) as r:
            if r.status != 200:
                text = await r.text()
                log.warning("Immich key ...%s returned %s: %s", key[-4:], r.status, text[:200])
                return []
            return await r.json()
    except Exception as e:
        log.warning("Immich key ...%s failed: %s", key[-4:], e)
        return []


async def immich_random(request: web.Request) -> web.Response:
    keys = immich_keys()
    if not keys:
        return web.json_response({"error": "No Immich API key configured"}, status=502)
    per_user = max(10, 40 // len(keys))
    session = request.app["http"]
    results = await asyncio.gather(*(immich_random_for(session, k, per_user) for k in keys))

    # Seasonal theme: mix in photos taken around the same date in past years (Christmases, Halloweens…)
    theme = request.query.get("theme", "")
    windows = theme_windows(theme) if re.fullmatch(r"[a-z]{3,12}", theme or "") else []
    seasonal = []
    if theme == "birthday":
        # Birthday: photos of the birthday person (Immich face recognition), through the years
        known = {b.get("name", "").lower(): b.get("name") for b in CFG.get("birthdays", [])}
        asked = [known[n.strip().lower()] for n in request.query.get("names", "").split(",")
                 if n.strip().lower() in known]
        names = asked or todays_birthdays(preview=True)
        births = {b.get("name"): b.get("date", "") for b in CFG.get("birthdays", [])}
        jobs = []
        import datetime as dt
        for idx, k in enumerate(keys):
            for n in names:
                ids = await immich_person_ids(session, k, n)
                for pid in ids[:1]:
                    jobs.append((idx, immich_random_for(session, k, per_user, person_ids=[pid])))
                if not ids and re.fullmatch(r"\d{4}-\d\d-\d\d", births.get(n, "")):
                    # Face not named in Immich: use photos taken on their birthday in past years instead
                    born, mm, dd = int(births[n][:4]), int(births[n][5:7]), int(births[n][8:10])
                    for y in range(max(born, dt.date.today().year - 20), dt.date.today().year):
                        try:
                            day = dt.date(y, mm, dd)
                        except ValueError:          # 29 February
                            continue
                        jobs.append((idx, immich_random_for(session, k, 8, window=(day, day))))
        found = await asyncio.gather(*(j for _, j in jobs)) if jobs else []
        for (idx, _), assets in zip(jobs, found):
            seasonal.extend((idx, a) for a in assets)
        random.shuffle(seasonal)
        seasonal = seasonal[:per_user * len(keys) // 2]
    elif windows:
        jobs = [(idx, immich_random_for(session, k, 8, w)) for idx, k in enumerate(keys) for w in windows]
        found = await asyncio.gather(*(j for _, j in jobs))
        for (idx, _), assets in zip(jobs, found):
            seasonal.extend((idx, a) for a in assets)
        random.shuffle(seasonal)
        seasonal = seasonal[:per_user * len(keys) // 2]   # about half the slideshow

    photos, seen = [], set()
    tagged = [(idx, a) for idx, assets in enumerate(results) for a in assets]
    if seasonal:
        random.shuffle(tagged)
        tagged = seasonal + tagged[:max(0, per_user * len(keys) - len(seasonal))]
    for idx, a in tagged:
        if a["id"] in seen:          # same photo shared between users
            continue
        seen.add(a["id"])
        exif = a.get("exifInfo") or {}
        place = ", ".join(p for p in (exif.get("city"), exif.get("country")) if p)
        photos.append({"a": idx, "id": a["id"],
                       "date": a.get("localDateTime") or a.get("fileCreatedAt"), "place": place})
    if not photos:
        return web.json_response({"error": "Immich returned no photos"}, status=502)
    random.shuffle(photos)
    return web.json_response(photos)


async def immich_photo(request: web.Request) -> web.StreamResponse:
    asset_id = request.match_info["id"]
    acct = request.match_info.get("acct", "0")
    keys = immich_keys()
    if not UUID_RE.match(asset_id) or not acct.isdigit() or int(acct) >= len(keys):
        raise web.HTTPBadRequest()
    im = CFG["immich"]
    async with request.app["http"].get(
        f"{im['url'].rstrip('/')}/api/assets/{asset_id}/thumbnail",
        params={"size": "preview"},
        headers={"x-api-key": keys[int(acct)]},
    ) as r:
        if r.status != 200:
            raise web.HTTPBadGateway()
        data = await r.read()
        return web.Response(body=data, content_type=r.content_type or "image/jpeg",
                            headers={"Cache-Control": "max-age=3600"})


# ---------------------------------------------------------------- Frigate

async def frigate_login(session: ClientSession) -> None:
    fr = CFG["frigate"]
    if not fr.get("username"):
        return
    try:
        async with session.post(f"{fr['url'].rstrip('/')}/api/login",
                                json={"user": fr["username"], "password": fr["password"]}) as r:
            if r.status != 200:
                log.warning("Frigate login failed (%s)", r.status)
    except Exception as e:  # Frigate down or still starting: we'll log in again on the next request
        log.warning("Frigate not reachable for login: %s", e)


async def fetch_frigate_jpg(session: ClientSession, cam: str, height: str):
    fr = CFG["frigate"]
    url = f"{fr['url'].rstrip('/')}/api/{cam}/latest.jpg"
    try:
        for attempt in range(2):
            async with session.get(url, params={"h": height}) as r:
                if r.status == 401 and attempt == 0:
                    await frigate_login(session)
                    continue
                if r.status != 200:
                    return None
                return await r.read()
    except Exception as e:
        log.warning("Frigate %s failed: %s", cam, e)
    return None


async def frigate_snapshot(request: web.Request) -> web.Response:
    cam = request.match_info["camera"]
    if cam not in CFG["frigate"]["cameras"]:
        raise web.HTTPNotFound()
    height = request.query.get("h", "720")
    if not height.isdigit():
        height = "720"
    jpg = await fetch_frigate_jpg(request.app["http"], cam, height)
    if jpg is None:
        raise web.HTTPBadGateway()
    return web.Response(body=jpg, content_type="image/jpeg", headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------- Camera activity (Frigate websocket)

# Per camera: motion now, labels of objects being tracked now, and when it was last active.
ACTIVITY: dict = {}
# Objects Frigate is tracking right now, by Frigate's object id
TRACKED: dict = {}
# A new object counts for this long even if it stands still (e.g. someone waiting at the door)
NEW_OBJECT_SECONDS = 60


def _cam(cam: str):
    if cam not in CFG["frigate"]["cameras"]:
        return None
    return ACTIVITY.setdefault(cam, {"motion": False, "objects": [], "last": 0.0, "seen": {}})


def _start_time(obj: dict) -> float:
    try:
        return float(obj.get("start_time") or str(obj.get("id", "")).split("-")[0])
    except ValueError:
        return time.time()


def _track(obj: dict, ended: bool = False) -> None:
    oid = obj.get("id")
    if not oid or not _cam(obj.get("camera", "")):
        return
    _ptz_target(obj, ended)
    if ended or obj.get("end_time") or obj.get("false_positive"):
        TRACKED.pop(oid, None)
        return
    TRACKED[oid] = {"camera": obj["camera"], "label": obj.get("label", ""), "start": _start_time(obj),
                    "moving": not obj.get("stationary"), "updated": time.time()}


def _refresh_activity() -> float:
    """Work out which objects count on each camera right now."""
    now = time.time()
    labels: dict = {}
    for oid, t in list(TRACKED.items()):
        if now - t["updated"] > 600:          # no news for 10 minutes: Frigate must have dropped it
            TRACKED.pop(oid, None)
            continue
        if t["moving"] or now - t["start"] < NEW_OBJECT_SECONDS:
            labels.setdefault(t["camera"], set()).add(t["label"])
    for cam, a in ACTIVITY.items():
        a["objects"] = sorted(labels.get(cam, ()))
        if a["motion"] or a["objects"]:
            a["last"] = now
        for label in a["objects"]:
            a["seen"][label] = now            # when each kind of object (person, car…) was last here
    return now


def _handle_frigate_message(topic: str, payload) -> None:
    if topic == "events":
        # Sent for every tracked object as it appears, changes and leaves
        data = json.loads(payload) if isinstance(payload, str) else payload
        _track(data.get("after") or {}, ended=(data.get("type") == "end"))
    elif topic == "camera_activity":
        # Full picture, sent once when we connect
        data = json.loads(payload) if isinstance(payload, str) else payload
        TRACKED.clear()
        for cam, info in (data or {}).items():
            a = _cam(cam)
            if a is None:
                continue
            a["motion"] = bool(info.get("motion"))
            for o in info.get("objects", []):
                _track(dict(o, camera=cam))
    elif topic.endswith("/motion") and topic.count("/") == 1:
        a = _cam(topic.split("/")[0])
        if a is not None:
            a["motion"] = (payload == "ON")
            if a["motion"]:
                a["last"] = time.time()


async def frigate_activity_listener(app: web.Application) -> None:
    """Follow Frigate's live websocket (the same feed its own web page uses) for motion and objects."""
    fr = CFG["frigate"]
    ws_url = re.sub(r"^http", "ws", fr["url"].rstrip("/")) + "/ws"
    session = app["http"]
    while True:
        try:
            async with session.ws_connect(ws_url, heartbeat=30) as ws:
                APP["frigate_ws"] = ws      # also used to send PTZ moves for the tracker
                await ws.send_str(json.dumps({"topic": "onConnect", "payload": ""}))
                log.info("Following Frigate camera activity")
                async for msg in ws:
                    if msg.type != WSMsgType.TEXT:
                        break
                    try:
                        d = json.loads(msg.data)
                        _handle_frigate_message(d.get("topic", ""), d.get("payload"))
                    except Exception:
                        pass
        except asyncio.CancelledError:
            raise
        except Exception as e:
            if "401" in str(e):
                await frigate_login(session)
            else:
                log.warning("Frigate activity feed: %s", e or type(e).__name__)
        # Connection dropped: mark everything quiet, then reconnect
        TRACKED.clear()
        for a in ACTIVITY.values():
            a["motion"], a["objects"] = False, []
        await asyncio.sleep(10)


# ---------------------------------------------------------------- PTZ person tracking
#
# Frigate's own autotracker needs cameras that support "move by this much" (relative FOV moves).
# These PTZ cameras only do "start moving … stop", so this follows a person with short nudges instead:
# when a tracked person is off-centre, pan/tilt towards them for a fraction of a second, wait for the
# picture to settle, look again. After nobody's been seen for a while it goes back to the home preset.

PTZ_TARGET: dict = {}      # camera -> latest person box seen
PTZ_STATE: dict = {}       # camera -> {"settle_until", "moved", "last_seen", "nudges": [...]}
PTZ_DETECT: dict = {}      # camera -> (detect width, detect height)


def _ptz_cfg() -> dict:
    return CFG.get("ptz_tracking") or {}


def _ptz_target(obj: dict, ended: bool) -> None:
    cam = obj.get("camera")
    pc = _ptz_cfg()
    if not pc.get("enabled") or cam not in pc.get("cameras", []) or obj.get("label") != "person":
        return
    cur = PTZ_TARGET.get(cam)
    if ended or obj.get("end_time") or obj.get("false_positive") or not obj.get("box"):
        if cur and cur["id"] == obj.get("id"):
            PTZ_TARGET.pop(cam, None)
        return
    if obj.get("stationary") and not (cur and cur["id"] == obj.get("id")):
        return      # don't chase someone standing still in the background
    PTZ_TARGET[cam] = {"id": obj.get("id"), "box": obj["box"], "frame_time": obj.get("frame_time") or time.time(),
                       "at": time.time()}


async def _http_digest(session: ClientSession, method: str, url: str, user: str, password: str, data: str = ""):
    """HTTP request with Digest login (what Hikvision cameras use). Returns (status, text)."""
    import hashlib as _h
    import os as _os
    from urllib.parse import urlparse
    hdrs = {"Content-Type": "application/xml"} if data else {}
    async with session.request(method, url, data=data, headers=hdrs) as r:
        if r.status != 401:
            return r.status, await r.text()
        chal = r.headers.get("WWW-Authenticate", "")
    p = dict(re.findall(r'(\w+)="?([^",]+)"?', chal))
    realm, nonce, qop = p.get("realm", ""), p.get("nonce", ""), p.get("qop", "")
    path = urlparse(url).path
    md5 = lambda s: _h.md5(s.encode()).hexdigest()
    ha1, ha2 = md5(f"{user}:{realm}:{password}"), md5(f"{method}:{path}")
    nc, cnonce = "00000001", _os.urandom(8).hex()
    if "auth" in qop:
        resp = md5(f"{ha1}:{nonce}:{nc}:{cnonce}:auth:{ha2}")
        auth = (f'Digest username="{user}", realm="{realm}", nonce="{nonce}", uri="{path}", '
                f'response="{resp}", qop=auth, nc={nc}, cnonce="{cnonce}"')
    else:
        resp = md5(f"{ha1}:{nonce}:{ha2}")
        auth = f'Digest username="{user}", realm="{realm}", nonce="{nonce}", uri="{path}", response="{resp}"'
    if p.get("opaque"):
        auth += f', opaque="{p["opaque"]}"'
    async with session.request(method, url, data=data, headers=dict(hdrs, Authorization=auth)) as r:
        return r.status, await r.text()


async def ptz_save_home(cam: str) -> str:
    """Save the camera's current position as its home preset (Hikvision ISAPI). "" if OK, else what went wrong."""
    login = (_ptz_cfg().get("logins") or {}).get(cam) or {}
    if not (login.get("host") and login.get("username") and login.get("password")):
        return "enter and save this camera's login first"
    n = int(login.get("preset", 1))
    url = (f"http://{login['host']}:{int(login.get('port', 80))}/ISAPI/PTZCtrl/channels/"
           f"{int(login.get('channel', 1))}/presets/{n}")
    body = ('<?xml version="1.0" encoding="UTF-8"?>'
            '<PTZPreset version="2.0" xmlns="http://www.hikvision.com/ver20/XMLSchema">'
            f'<enabled>true</enabled><id>{n}</id><presetName>home</presetName></PTZPreset>')
    try:
        status, text = await _http_digest(APP["http"], "PUT", url, login["username"], login["password"], body)
    except Exception as e:
        return f"couldn't reach the camera ({e.__class__.__name__})"
    if status == 200:
        return ""
    if status == 401:
        return "the camera rejected the username or password"
    return f"the camera said {status}: {' '.join(re.sub(r'<[^>]+>', ' ', text).split()[:12])}"


async def ptz_go_home(cam: str) -> str:
    """Send a PTZ camera to its home preset. Returns "" if OK, or what went wrong."""
    pc = _ptz_cfg()
    login = (pc.get("logins") or {}).get(cam) or {}
    if login.get("host") and login.get("username") and login.get("password"):
        # Straight to the camera (Hikvision ISAPI) – works even when the camera doesn't tell Frigate its presets
        url = (f"http://{login['host']}:{int(login.get('port', 80))}/ISAPI/PTZCtrl/channels/"
               f"{int(login.get('channel', 1))}/presets/{int(login.get('preset', 1))}/goto")
        try:
            status, text = await _http_digest(APP["http"], "PUT", url, login["username"], login["password"])
        except Exception as e:
            return f"couldn't reach the camera ({e.__class__.__name__})"
        if status == 200:
            return ""
        if status == 401:
            return "the camera rejected the username or password"
        return f"the camera said {status}: {re.sub(r'<[^>]+>', ' ', text).split()[:12]}"
    if pc.get("home_preset"):
        return "" if await _ptz_send(cam, f"preset_{pc['home_preset']}") else "not connected to Frigate"
    return "no home position set"


async def _ptz_send(cam: str, command: str) -> bool:
    ws = APP.get("frigate_ws")
    if ws is None or ws.closed:
        return False
    await ws.send_str(json.dumps({"topic": f"{cam}/ptz", "payload": command}))
    return True


async def ptz_tracker(app: web.Application) -> None:
    session = app["http"]
    # Frigate's detect size per camera, to turn boxes into "how far off centre"
    for attempt in range(30):
        try:
            async with session.get(f"{CFG['frigate']['url'].rstrip('/')}/api/config") as r:
                if r.status == 200:
                    for cam, cc in (await r.json()).get("cameras", {}).items():
                        PTZ_DETECT[cam] = (cc["detect"]["width"], cc["detect"]["height"])
                    break
                if r.status == 401:
                    await frigate_login(session)
        except Exception:
            pass
        await asyncio.sleep(10)
    while True:
        await asyncio.sleep(0.3)
        pc = _ptz_cfg()
        if not pc.get("enabled"):
            continue
        now = time.time()
        for cam in pc.get("cameras", []):
            st = PTZ_STATE.setdefault(cam, {"settle_until": 0.0, "moved": False, "last_seen": 0.0, "nudges": []})
            t = PTZ_TARGET.get(cam)
            if t and now - t["at"] < 2.5:
                st["last_seen"] = now
            # Back to the usual view once nobody's been seen for a while
            if (st["moved"] and now - st["last_seen"] > int(pc.get("return_after", 30))
                    and now > st["settle_until"]):
                problem = await ptz_go_home(cam)
                if problem:
                    log.warning("PTZ %s: couldn't go home – %s", cam, problem)
                else:
                    log.info("PTZ %s: nobody seen – back to its home position", cam)
                    st["settle_until"] = time.time() + 5
                st["moved"] = False
                continue
            if not t or now - t["at"] > 2.5 or now < st["settle_until"]:
                continue
            if t["frame_time"] < st.get("last_move_end", 0) + 0.4:
                continue        # this box is from before/while the camera moved
            w, h = PTZ_DETECT.get(cam, (640, 360))
            x1, y1, x2, y2 = t["box"]
            ex = ((x1 + x2) / 2) / w - 0.5                    # + = person is right of centre
            ey = ((y1 + y2) / 2) / h - 0.5                    # + = person is below centre
            dead_x, dead_y = 0.14, 0.12
            moves = []
            if abs(ex) >= dead_x:
                moves.append(("MOVE_RIGHT" if ex > 0 else "MOVE_LEFT", abs(ex), 1.0))
            if pc.get("tilt") and abs(ey) >= dead_y:      # up/down is unreliable on some cameras: off unless ticked
                moves.append(("MOVE_DOWN" if ey > 0 else "MOVE_UP", abs(ey), 1.8))   # tilting is slower than panning
            if not moves:
                continue
            # No more than ~40 nudges a minute per camera, in case something goes wrong
            st["nudges"] = [n for n in st["nudges"] if now - n < 60]
            if len(st["nudges"]) >= 40:
                continue
            speed = float(pc.get("speed", 1.6))
            for cmd, err, axis in moves:
                # The cameras ignore very short moves (they take ~0.3 s to get going), so every nudge is at least 0.35 s
                pulse = min(0.9, 0.3 + err * speed * axis * 0.6)
                if not await _ptz_send(cam, cmd):
                    break
                await asyncio.sleep(pulse)
                await _ptz_send(cam, "STOP")
                # These cameras mix up commands that arrive too soon after a stop: give them a moment
                await asyncio.sleep(0.7)
                log.info("PTZ %s: %s for %.2fs (off by %.2f)", cam, cmd, pulse, err)
            st["nudges"].append(now)
            st["moved"] = True
            st["last_move_end"] = time.time()
            st["settle_until"] = time.time() + 0.8


async def ptz_info(request: web.Request) -> web.Response:
    """For the settings page: which cameras can pan/tilt, and their presets."""
    if not _token_ok(request):
        raise web.HTTPUnauthorized()
    session, out = request.app["http"], []
    try:   # camera addresses from Frigate's ONVIF settings, to fill in the login boxes
        async with session.get(f"{CFG['frigate']['url'].rstrip('/')}/api/config") as r:
            fcams = (await r.json()).get("cameras", {}) if r.status == 200 else {}
    except Exception:
        fcams = {}
    logins = _ptz_cfg().get("logins") or {}
    for cam in CFG["frigate"].get("cameras", []):
        try:
            async with session.get(f"{CFG['frigate']['url'].rstrip('/')}/api/{cam}/ptz/info") as r:
                info = await r.json() if r.status == 200 else {}
        except Exception:
            info = {}
        if "pt" in (info.get("features") or []):
            lg = logins.get(cam) or {}
            out.append({"camera": cam, "presets": info.get("presets") or [],
                        "login": {"host": lg.get("host") or ((fcams.get(cam) or {}).get("onvif") or {}).get("host", ""),
                                  "port": lg.get("port", 80), "username": lg.get("username", ""),
                                  "has_password": bool(lg.get("password")),
                                  "channel": lg.get("channel", 1), "preset": lg.get("preset", 1)}})
    return web.json_response(out, headers={"Cache-Control": "no-store"})


async def ptz_home_now(request: web.Request) -> web.Response:
    """Settings page buttons: "Go home now" (checks the login and preset work) and "Save current view as home"."""
    if not _token_ok(request):
        raise web.HTTPUnauthorized()
    body = await request.json()
    cam = body.get("camera", "")
    if cam not in CFG["frigate"].get("cameras", []):
        raise web.HTTPNotFound()
    if body.get("save"):
        problem = await ptz_save_home(cam)
        if not problem:
            log.info("PTZ %s: current view saved as its home position", cam)
        return web.json_response({"ok": not problem, "error": problem})
    problem = await ptz_go_home(cam)
    PTZ_STATE.setdefault(cam, {"settle_until": 0.0, "moved": False, "last_seen": 0.0, "nudges": []})["moved"] = False
    return web.json_response({"ok": not problem, "error": problem})


async def camera_activity(request: web.Request) -> web.Response:
    now = _refresh_activity()
    return web.json_response({"now": now, "cameras": ACTIVITY}, headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------- Live camera tiles (Frigate's MJPEG feed)

LIVE_STREAMS = {"open": 0}
MAX_LIVE_STREAMS = 12   # across all screens, so a busy moment can't swamp the server


async def camera_live(request: web.Request) -> web.StreamResponse:
    """Live picture for a camera tile: Frigate's MJPEG feed at its detect rate (5 fps), which every
    browser can show (most cameras here are H.265, which browsers can't play as WebRTC video)."""
    cam = request.match_info["camera"]
    if cam not in CFG["frigate"]["cameras"]:
        raise web.HTTPNotFound()
    if LIVE_STREAMS["open"] >= MAX_LIVE_STREAMS:
        raise web.HTTPServiceUnavailable()
    fps = request.query.get("fps", "5")
    height = request.query.get("h", "360")
    if not fps.isdigit() or not height.isdigit():
        raise web.HTTPBadRequest()
    url = f"{CFG['frigate']['url'].rstrip('/')}/api/{cam}"
    session = request.app["http"]
    LIVE_STREAMS["open"] += 1
    try:
        for attempt in range(2):
            async with session.get(url, params={"fps": fps, "height": height},
                                   timeout=ClientTimeout(total=None, sock_connect=10, sock_read=30)) as r:
                if r.status == 401 and attempt == 0:
                    await frigate_login(session)
                    continue
                if r.status != 200:
                    raise web.HTTPBadGateway()
                resp = web.StreamResponse(headers={
                    "Content-Type": r.headers.get("Content-Type", "multipart/x-mixed-replace;boundary=frame"),
                    "Cache-Control": "no-store"})
                await resp.prepare(request)
                try:
                    async for chunk in r.content.iter_chunked(65536):
                        await resp.write(chunk)
                except (ConnectionResetError, asyncio.CancelledError):
                    pass   # the screen stopped watching
                return resp
        raise web.HTTPBadGateway()
    finally:
        LIVE_STREAMS["open"] -= 1


# ---------------------------------------------------------------- Live doorbell (WebRTC via Frigate's go2rtc)

async def doorbell_webrtc(request: web.Request) -> web.Response:
    """Pass the browser's WebRTC offer to Frigate and return the answer.
    Video/audio then flows directly between the Portal and Frigate (port 8555)."""
    offer = await request.text()
    if not offer.startswith("v=0") or len(offer) > 20000:
        raise web.HTTPBadRequest()
    d = CFG.get("dashboard", {})
    stream = d.get("doorbell_stream") or doorbell_camera()
    url = f"{CFG['frigate']['url'].rstrip('/')}/api/go2rtc/webrtc"
    session = request.app["http"]
    for attempt in range(2):
        async with session.post(url, params={"src": stream}, data=offer,
                                headers={"Content-Type": "application/sdp"}) as r:
            if r.status == 401 and attempt == 0:
                await frigate_login(session)
                continue
            text = await r.text()
            if r.status not in (200, 201):
                log.warning("Doorbell live view failed (%s): %s", r.status, text[:200])
                raise web.HTTPBadGateway()
            return web.Response(text=text, content_type="application/sdp")
    raise web.HTTPBadGateway()


# ---------------------------------------------------------------- Missed visitors

async def visitors_list(request: web.Request) -> web.Response:
    return web.json_response([{"id": v["id"], "time": v["time"]} for v in VISITORS],
                             headers={"Cache-Control": "no-store"})


async def visitor_photo(request: web.Request) -> web.Response:
    vid = request.match_info["id"]
    for v in VISITORS:
        if str(v["id"]) == vid:
            return web.Response(body=v["jpg"], content_type="image/jpeg",
                                headers={"Cache-Control": "max-age=86400"})
    raise web.HTTPNotFound()


async def visitors_clear(request: web.Request) -> web.Response:
    VISITORS.clear()
    return web.json_response({"ok": True})


# ---------------------------------------------------------------- Weather (Open-Meteo, free, no key)

WEATHER = {"t": 0.0, "data": None, "coords": None}


async def weather(request: web.Request) -> web.Response:
    w = CFG.get("weather") or {}
    town = (w.get("town") or "").strip()
    if not town:
        return web.json_response({"enabled": False})
    if WEATHER["data"] and time.time() - WEATHER["t"] < 900:
        return web.json_response(WEATHER["data"])
    s = request.app["web"]
    try:
        if not WEATHER["coords"]:
            params = {"name": town, "count": 1, "language": "en", "format": "json"}
            if w.get("country"):
                params["countryCode"] = w["country"]
            async with s.get("https://geocoding-api.open-meteo.com/v1/search", params=params) as r:
                g = await r.json()
            res = (g.get("results") or [None])[0]
            if not res:
                log.warning("Weather: couldn't find town %r", town)
                return web.json_response({"enabled": False})
            WEATHER["coords"] = (res["latitude"], res["longitude"])
            log.info("Weather location: %s, %s", res.get("name"), res.get("country"))
        lat, lon = WEATHER["coords"]
        params = {
            "latitude": lat, "longitude": lon,
            "current": "temperature_2m,weather_code,is_day",
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
            "timezone": "auto", "forecast_days": 1,
        }
        if (w.get("units") or "c").lower().startswith("f"):
            params["temperature_unit"] = "fahrenheit"
        async with s.get("https://api.open-meteo.com/v1/forecast", params=params) as r:
            f = await r.json()
        cur, day = f["current"], f["daily"]
        WEATHER["data"] = {
            "enabled": True,
            "temp": round(cur["temperature_2m"]),
            "code": cur["weather_code"],
            "is_day": cur.get("is_day", 1),
            "high": round(day["temperature_2m_max"][0]),
            "low": round(day["temperature_2m_min"][0]),
            "rain": day["precipitation_probability_max"][0],
        }
        WEATHER["t"] = time.time()
    except Exception as e:
        log.warning("Weather fetch failed: %s", e)
        if not WEATHER["data"]:
            return web.json_response({"enabled": False})
    return web.json_response(WEATHER["data"])


# ---------------------------------------------------------------- Reolink doorbell

async def reolink_listener(app: web.Application) -> None:
    rl = CFG.get("reolink") or {}
    if not rl.get("host"):
        log.info("Reolink not configured; doorbell alerts only via /api/ring")
        return
    from reolink_aio.api import Host

    channel = int(rl.get("channel", 0))
    while True:
        host = Host(rl["host"], rl["username"], rl["password"])
        try:
            await host.get_host_data()
            pressed = {"last": False}

            def on_event() -> None:
                now = bool(host.visitor_detected(channel))
                if now and not pressed["last"]:
                    trigger_ring("reolink")
                pressed["last"] = now

            host.baichuan.register_callback("portal_dashboard", on_event)
            await host.baichuan.subscribe_events()
            log.info("Listening for doorbell presses on %s (%s)", rl["host"], host.camera_name(channel))
            while True:
                await asyncio.sleep(3600)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # network drop, bad password, etc.
            log.warning("Reolink connection problem: %s - retrying in 30s", e)
        finally:
            try:
                await host.logout()
            except Exception:
                pass
        await asyncio.sleep(30)


async def ring_webhook(request: web.Request) -> web.Response:
    """Manual trigger: /api/ring?token=...  (for testing or from Home Assistant)."""
    token = CFG.get("ring_token") or ""
    if token and request.query.get("token") != token:
        raise web.HTTPForbidden()
    STATE["ring_time"] = 0  # always allow manual tests
    trigger_ring("webhook")
    return web.json_response({"ok": True, "ring_id": STATE["ring_id"]})


# ---------------------------------------------------------------- page + state

# ---------------------------------------------------------------- Calendar (iCal / .ics links)

CAL = {"t": 0.0, "data": None}


def _cal_events(ics_text: str, name: str, tz, start, end, now) -> list:
    import datetime as dt
    import recurring_ical_events
    from icalendar import Calendar

    cal = Calendar.from_ical(ics_text)
    out = []
    for ev in recurring_ical_events.of(cal).between(start, end):
        s = ev.get("DTSTART").dt
        e = ev.get("DTEND").dt if ev.get("DTEND") else None
        title = str(ev.get("SUMMARY") or "").strip() or "(no title)"
        if isinstance(s, dt.datetime):
            s = s.replace(tzinfo=tz) if s.tzinfo is None else s.astimezone(tz)
            if isinstance(e, dt.datetime):
                e = e.replace(tzinfo=tz) if e.tzinfo is None else e.astimezone(tz)
                if e < now:  # already finished today
                    continue
            out.append({"title": title, "date": s.date().isoformat(), "time": s.strftime("%H:%M"),
                        "sort": s.isoformat(), "cal": name})
        else:  # all-day event
            out.append({"title": title, "date": s.isoformat(), "time": None,
                        "sort": s.isoformat() + "T00:00", "cal": name})
    return out


async def calendar(request: web.Request) -> web.Response:
    import datetime as dt
    from zoneinfo import ZoneInfo

    cals = [c for c in (CFG.get("calendars") or []) if c.get("url")]
    if not cals:
        return web.json_response({"enabled": False, "events": []})
    if CAL["data"] and time.time() - CAL["t"] < 900:
        return web.json_response(CAL["data"])

    tz = ZoneInfo(CFG.get("timezone") or "Europe/London")
    now = dt.datetime.now(tz)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + dt.timedelta(days=int((CFG.get("dashboard") or {}).get("calendar_days", 7)))
    events = []
    for c in cals:
        url = c["url"].strip()
        if url.startswith("webcal://"):
            url = "https://" + url[len("webcal://"):]
        try:
            async with request.app["web"].get(url) as r:
                if r.status != 200:
                    log.warning("Calendar %r returned %s", c.get("name"), r.status)
                    continue
                text = await r.text()
            events += await asyncio.to_thread(_cal_events, text, c.get("name", ""), tz, start, end, now)
        except Exception as e:
            log.warning("Calendar %r failed: %s", c.get("name"), e)

    events.sort(key=lambda x: x["sort"])
    CAL["data"] = {"enabled": True, "today": now.date().isoformat(), "events": events[:8]}
    CAL["t"] = time.time()
    return web.json_response(CAL["data"])


async def state(request: web.Request) -> web.Response:
    # "now" lets screens tell a fresh ring from a counter that was reset by a restart
    if TALK["on"] and time.time() - TALK["at"] > 120:       # talking from the TV switches itself off
        TALK.update(on=False, id=TALK["id"] + 1, at=time.time())
    return web.json_response(dict(STATE, now=time.time(), talk=TALK, guest_wifi=bool(_guest_wifi())),
                             headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------- Talk from the TV (OK button → Portal mic)

TALK = {"on": False, "id": 0, "at": 0.0}


async def doorbell_talk(request: web.Request) -> web.Response:
    """A TV asks the Portal to open the doorbell call with its microphone on (or off)."""
    body = await request.json()
    TALK.update(on=bool(body.get("on")), id=TALK["id"] + 1, at=time.time())
    log.info("Talk through the Portal %s (from %s)", "ON" if TALK["on"] else "off", request.remote)
    return web.json_response(TALK)


# ---------------------------------------------------------------- Guest Wi-Fi QR code

def _guest_wifi() -> dict:
    g = CFG.get("guest_wifi") or {}
    return g if g.get("ssid") else {}


async def guest_wifi_qr(request: web.Request) -> web.Response:
    """QR code that joins the guest Wi-Fi when scanned with a phone camera."""
    g = _guest_wifi()
    if not g:
        raise web.HTTPNotFound()
    import io
    import segno
    from segno import helpers
    security = g.get("security", "WPA")
    qr = helpers.make_wifi(ssid=g["ssid"], password=g.get("password") or None,
                           security=None if security == "nopass" else security, hidden=bool(g.get("hidden")))
    buf = io.BytesIO()
    qr.save(buf, kind="svg", scale=8, border=2, dark="#111111", light="#ffffff")
    return web.Response(body=buf.getvalue(), content_type="image/svg+xml", headers={"Cache-Control": "no-store"})


async def guest_wifi_info(request: web.Request) -> web.Response:
    g = _guest_wifi()
    return web.json_response({"ssid": g.get("ssid", ""), "minutes": int(g.get("show_minutes", 60))} if g else {},
                             headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------- Now playing (reported by the Google TV app)

NOW_PLAYING: dict = {}


async def now_playing_post(request: web.Request) -> web.Response:
    body = await request.json()
    clip = lambda v, n: str(v or "").strip()[:n]
    device = clip(body.get("device"), 60) or request.remote
    if len(NOW_PLAYING) > 20 and device not in NOW_PLAYING:
        raise web.HTTPTooManyRequests()
    if body.get("playing"):
        NOW_PLAYING[device] = {"device": device, "app": clip(body.get("app"), 60),
                               "title": clip(body.get("title"), 150), "artist": clip(body.get("artist"), 150),
                               "at": time.time()}
    else:
        NOW_PLAYING.pop(device, None)
    return web.json_response({"ok": True})


async def now_playing_get(request: web.Request) -> web.Response:
    now = time.time()
    for k in [k for k, v in NOW_PLAYING.items() if now - v["at"] > 90]:   # TV went quiet / switched off
        NOW_PLAYING.pop(k, None)
    return web.json_response(sorted(NOW_PLAYING.values(), key=lambda v: v["device"]),
                             headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------- Settings page (/settings)
#
# PIN-protected. Passwords and API keys are never sent to the browser: blank means "keep the current one".
# Saving validates everything, keeps a backup in ./backups, writes config.json and restarts the server
# (Docker's restart policy brings it straight back with the new settings).

import datetime as _dt
import hashlib
import hmac
import os
import secrets as _secrets

THEME_NAMES = ["auto", "off", "christmas", "newyear", "valentines", "easter", "mayfourth",
               "halloween", "bonfire", "pancakeday", "stpatricks", "mothersday", "fathersday",
               "pirateday", "remembrance", "snowday", "birthday"]
OBJECT_LABELS = ["person", "car", "dog", "cat", "bicycle", "motorcycle", "bird"]
LOGIN_FAILS = {"count": 0, "until": 0.0}


def _pin_hash(pin: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", pin.encode(), salt.encode(), 200_000).hex()


def _token_key() -> bytes:
    # Tokens are signed with the stored PIN hash, so they survive a restart and die when the PIN changes
    return (CFG.get("settings_pin_hash") or "").encode()


def _make_token(hours: int = 12) -> str:
    exp = str(int(time.time()) + hours * 3600)
    sig = hmac.new(_token_key(), exp.encode(), hashlib.sha256).hexdigest()
    return f"{exp}.{sig}"


def _token_ok(request: web.Request) -> bool:
    tok = request.headers.get("X-Settings-Token", "")
    if not CFG.get("settings_pin_hash") or "." not in tok:
        return False
    exp, sig = tok.split(".", 1)
    good = hmac.new(_token_key(), exp.encode(), hashlib.sha256).hexdigest()
    return exp.isdigit() and int(exp) > time.time() and hmac.compare_digest(sig, good)


def _config_writable() -> bool:
    return os.access(BASE / "config.json", os.W_OK)


async def settings_page(request: web.Request) -> web.FileResponse:
    return web.FileResponse(BASE / "static" / "settings.html", headers={"Cache-Control": "no-store"})


async def settings_status(request: web.Request) -> web.Response:
    return web.json_response({"pin_set": bool(CFG.get("settings_pin_hash")), "writable": _config_writable()},
                             headers={"Cache-Control": "no-store"})


async def settings_login(request: web.Request) -> web.Response:
    if time.time() < LOGIN_FAILS["until"]:
        return web.json_response({"error": "Too many tries – wait a minute"}, status=429)
    body = await request.json()
    pin = str(body.get("pin", ""))
    if not CFG.get("settings_pin_hash"):
        # First visit: this PIN becomes the settings PIN
        if not re.fullmatch(r"\d{4,8}", pin):
            return web.json_response({"error": "Choose a PIN of 4 to 8 digits"}, status=400)
        if not _config_writable():
            return web.json_response({"error": "config.json is read-only – see the note on this page"}, status=409)
        salt = _secrets.token_hex(8)
        new = dict(CFG, settings_pin_hash=f"{salt}${_pin_hash(pin, salt)}")
        _write_config(new)
        CFG["settings_pin_hash"] = new["settings_pin_hash"]
        return web.json_response({"token": _make_token(), "created": True})
    salt, want = CFG["settings_pin_hash"].split("$", 1)
    if hmac.compare_digest(_pin_hash(pin, salt), want):
        LOGIN_FAILS["count"] = 0
        return web.json_response({"token": _make_token()})
    LOGIN_FAILS["count"] += 1
    if LOGIN_FAILS["count"] >= 5:
        LOGIN_FAILS.update(count=0, until=time.time() + 60)
    return web.json_response({"error": "Wrong PIN"}, status=403)


async def _frigate_camera_names(session: ClientSession, retry: bool = True) -> list:
    try:
        async with session.get(f"{CFG['frigate']['url'].rstrip('/')}/api/config") as r:
            if r.status == 401 and retry:
                await frigate_login(session)
                return await _frigate_camera_names(session, False)
            if r.status == 200:
                return sorted((await r.json()).get("cameras", {}).keys(), key=str.lower)
    except Exception:
        pass
    return []


async def settings_get(request: web.Request) -> web.Response:
    if not _token_ok(request):
        raise web.HTTPUnauthorized()
    im, fr, rl = CFG.get("immich", {}), CFG.get("frigate", {}), CFG.get("reolink", {})
    keys = im.get("api_keys") or ([im["api_key"]] if im.get("api_key") else [])
    d = CFG.get("dashboard", {})
    return web.json_response({
        "writable": _config_writable(),
        "frigate_cameras": await _frigate_camera_names(request.app["http"]),
        "themes": THEME_NAMES, "labels": OBJECT_LABELS,
        "dashboard": {
            "title": d.get("title", "Home"), "slide_seconds": d.get("slide_seconds", 20),
            "camera_refresh_seconds": d.get("camera_refresh_seconds", 2), "alert_seconds": d.get("alert_seconds", 60),
            "night_start": d.get("night_start", ""), "night_end": d.get("night_end", ""),
            "doorbell_camera": doorbell_camera(), "theme": d.get("theme", "auto"),
            "sort_cameras_by_activity": d.get("sort_cameras_by_activity", True),
            "sort_labels": d.get("sort_labels", ["person"]), "sort_on_motion": d.get("sort_on_motion", False),
            "live_on_activity": d.get("live_on_activity", True), "max_live_tiles": d.get("max_live_tiles", 3)},
        "cameras": fr.get("cameras", []),
        "birthdays": CFG.get("birthdays", []),
        "weather": CFG.get("weather", {}), "calendars": CFG.get("calendars", []),
        "immich": {"url": im.get("url", ""), "album_id": im.get("album_id", ""),
                   "favorites_only": bool(im.get("favorites_only")),
                   "api_keys": ["…" + k[-4:] for k in keys]},
        "frigate": {"url": fr.get("url", ""), "username": fr.get("username", ""), "has_password": bool(fr.get("password"))},
        "reolink": {"host": rl.get("host", ""), "username": rl.get("username", ""),
                    "has_password": bool(rl.get("password")), "channel": rl.get("channel", 0)},
        "ptz_tracking": {"enabled": bool(_ptz_cfg().get("enabled")), "cameras": _ptz_cfg().get("cameras", []),
                         "home_preset": _ptz_cfg().get("home_preset", ""),
                         "return_after": _ptz_cfg().get("return_after", 30), "speed": _ptz_cfg().get("speed", 1.6),
                         "tilt": bool(_ptz_cfg().get("tilt"))},
        "guest_wifi": {"ssid": (CFG.get("guest_wifi") or {}).get("ssid", ""),
                       "security": (CFG.get("guest_wifi") or {}).get("security", "WPA"),
                       "has_password": bool((CFG.get("guest_wifi") or {}).get("password")),
                       "show_minutes": (CFG.get("guest_wifi") or {}).get("show_minutes", 60)},
    }, headers={"Cache-Control": "no-store"})


class _Bad(Exception):
    pass


def _s(v, field, maxlen=200, allow_empty=True) -> str:
    v = "" if v is None else str(v).strip()
    if not v and not allow_empty:
        raise _Bad(f"{field} can't be empty")
    if len(v) > maxlen:
        raise _Bad(f"{field} is too long")
    return v


def _n(v, field, lo, hi) -> int:
    try:
        v = int(v)
    except (TypeError, ValueError):
        raise _Bad(f"{field} must be a number")
    if not lo <= v <= hi:
        raise _Bad(f"{field} must be between {lo} and {hi}")
    return v


def _url(v, field, allow_empty=False) -> str:
    v = _s(v, field, 600, allow_empty)
    if v and not re.match(r"^https?://\S+$", v):
        raise _Bad(f"{field} must start with http:// or https://")
    return v


def _hhmm(v, field) -> str:
    v = _s(v, field, 5)
    if v and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v):
        raise _Bad(f"{field} must look like 23:00 (or be blank)")
    return v


def _build_config(form: dict, known_cams: list) -> dict:
    """Merge the form onto the current config. Anything the form doesn't cover is kept as it is."""
    new = json.loads(json.dumps(CFG))   # deep copy
    d = form.get("dashboard", {})
    nd = new.setdefault("dashboard", {})
    nd.update({
        "title": _s(d.get("title"), "Title", 40, False),
        "slide_seconds": _n(d.get("slide_seconds"), "Photo time", 5, 600),
        "camera_refresh_seconds": _n(d.get("camera_refresh_seconds"), "Camera refresh", 1, 60),
        "alert_seconds": _n(d.get("alert_seconds"), "Doorbell pop-up time", 10, 600),
        "night_start": _hhmm(d.get("night_start"), "Night starts"),
        "night_end": _hhmm(d.get("night_end"), "Night ends"),
        "sort_cameras_by_activity": bool(d.get("sort_cameras_by_activity")),
        "sort_on_motion": bool(d.get("sort_on_motion")),
        "live_on_activity": bool(d.get("live_on_activity")),
        "max_live_tiles": _n(d.get("max_live_tiles"), "Live tiles", 0, 10),
    })
    theme = d.get("theme", "auto")
    if theme not in THEME_NAMES:
        raise _Bad("Unknown theme")
    nd["theme"] = theme
    labels = [x for x in d.get("sort_labels", []) if x in OBJECT_LABELS]
    nd["sort_labels"] = labels or ["person"]

    allowed = set(known_cams) | set(CFG.get("frigate", {}).get("cameras", []))
    cams = [c for c in form.get("cameras", []) if c in allowed]
    if not cams:
        raise _Bad("Pick at least one camera")
    new.setdefault("frigate", {})["cameras"] = cams
    door = d.get("doorbell_camera", "")
    if door and door not in allowed:
        raise _Bad("Unknown doorbell camera")
    nd["doorbell_camera"] = door

    bdays = []
    for b in form.get("birthdays", []):
        name = _s(b.get("name"), "Birthday name", 30)
        date = _s(b.get("date"), "Birthday date", 10)
        if not name and not date:
            continue
        try:
            _dt.date.fromisoformat(date)
        except ValueError:
            raise _Bad(f"Birthday date for {name or '?'} must be a real date")
        if not name:
            raise _Bad("Every birthday needs a name")
        bdays.append({"name": name, "date": date})
    new["birthdays"] = bdays

    w = form.get("weather", {})
    units = w.get("units", "c")
    if units not in ("c", "f"):
        raise _Bad("Weather units must be °C or °F")
    country = _s(w.get("country"), "Country", 2).upper()
    if country and not re.fullmatch(r"[A-Z]{2}", country):
        raise _Bad("Country must be a 2-letter code like GB")
    new["weather"] = dict(new.get("weather", {}), town=_s(w.get("town"), "Town", 60), country=country, units=units)

    cals = []
    for c in form.get("calendars", []):
        name, url = _s(c.get("name"), "Calendar name", 40), _url(c.get("url"), "Calendar link", True)
        if url:
            cals.append({"name": name or "Calendar", "url": url})
    new["calendars"] = cals

    i = form.get("immich", {})
    old_keys = CFG.get("immich", {}).get("api_keys") or (
        [CFG["immich"]["api_key"]] if CFG.get("immich", {}).get("api_key") else [])
    keys = []
    for k in i.get("api_keys", []):
        if isinstance(k, dict) and isinstance(k.get("keep"), int) and 0 <= k["keep"] < len(old_keys):
            keys.append(old_keys[k["keep"]])
        elif isinstance(k, dict) and k.get("value"):
            val = _s(k["value"], "Immich API key", 200)
            if not re.fullmatch(r"[A-Za-z0-9_\-]{20,200}", val):
                raise _Bad("That Immich API key doesn't look right")
            keys.append(val)
    if not keys:
        raise _Bad("Keep at least one Immich API key")
    album = _s(i.get("album_id"), "Album ID", 40)
    if album and not UUID_RE.match(album):
        raise _Bad("Album ID must be blank or an Immich album ID")
    ni = new.setdefault("immich", {})
    ni.update(url=_url(i.get("url"), "Immich address"), album_id=album,
              favorites_only=bool(i.get("favorites_only")), api_keys=keys)
    ni.pop("api_key", None)

    f = form.get("frigate", {})
    nf = new["frigate"]
    nf.update(url=_url(f.get("url"), "Frigate address"), username=_s(f.get("username"), "Frigate username", 60))
    if f.get("password"):
        nf["password"] = _s(f["password"], "Frigate password", 200)

    r = form.get("reolink", {})
    nr = new.setdefault("reolink", {})
    nr.update(host=_s(r.get("host"), "Doorbell address", 100), username=_s(r.get("username"), "Doorbell username", 60),
              channel=_n(r.get("channel", 0), "Doorbell channel", 0, 16))
    if r.get("password"):
        pw = _s(r["password"], "Doorbell password", 200)
        if "#" in pw:
            raise _Bad("The doorbell password can't contain # (Reolink doesn't allow it)")
        nr["password"] = pw

    pt = form.get("ptz_tracking") or {}
    pcams = [c for c in pt.get("cameras", []) if c in allowed]
    preset = _s(pt.get("home_preset"), "Home position", 60)
    if preset and not re.fullmatch(r"[\w .-]{1,60}", preset):
        raise _Bad("Home position name has odd characters")
    try:
        speed = float(pt.get("speed", 1.6))
    except (TypeError, ValueError):
        raise _Bad("Tracking speed must be a number")
    if not 0.5 <= speed <= 4:
        raise _Bad("Tracking speed must be between 0.5 and 4")
    old_logins = _ptz_cfg().get("logins") or {}
    logins = {}
    for lg in pt.get("logins", []):
        cam = lg.get("camera")
        if cam not in allowed:
            continue
        host = _s(lg.get("host"), f"{cam} address", 100)
        user = _s(lg.get("username"), f"{cam} username", 60)
        if not user:
            continue        # no login entered for this camera (the address is filled in for you)
        if not host:
            raise _Bad(f"{cam}: enter the camera's address")
        if not re.fullmatch(r"[A-Za-z0-9.\-]+", host or "-"):
            raise _Bad(f"{cam}: the camera address should look like 192.168.1.50")
        pw = lg.get("password") or (old_logins.get(cam) or {}).get("password", "")
        if not pw:
            raise _Bad(f"{cam}: enter the camera's password")
        logins[cam] = {"host": host, "port": _n(lg.get("port", 80), f"{cam} port", 1, 65535), "username": user,
                       "password": _s(pw, f"{cam} password", 200), "channel": _n(lg.get("channel", 1), f"{cam} channel", 1, 32),
                       "preset": _n(lg.get("preset", 1), f"{cam} preset", 1, 300)}
    new["ptz_tracking"] = {"enabled": bool(pt.get("enabled")) and bool(pcams), "cameras": pcams,
                           "home_preset": preset, "speed": speed, "logins": logins, "tilt": bool(pt.get("tilt")),
                           "return_after": _n(pt.get("return_after", 30), "Return after", 5, 600)}

    gw = form.get("guest_wifi") or {}
    ssid = _s(gw.get("ssid"), "Guest Wi-Fi name", 32)
    if ssid:
        sec = gw.get("security", "WPA")
        if sec not in ("WPA", "WEP", "nopass"):
            raise _Bad("Unknown Wi-Fi security type")
        ng = dict(new.get("guest_wifi") or {}, ssid=ssid, security=sec,
                  show_minutes=_n(gw.get("show_minutes", 60), "QR code shows for", 5, 1440))
        if gw.get("password"):
            ng["password"] = _s(gw["password"], "Guest Wi-Fi password", 63)
        if sec == "nopass":
            ng.pop("password", None)
        elif not ng.get("password"):
            raise _Bad("Enter the guest Wi-Fi password")
        new["guest_wifi"] = ng
    else:
        new.pop("guest_wifi", None)

    pin = str(form.get("new_pin") or "")
    if pin:
        if not re.fullmatch(r"\d{4,8}", pin):
            raise _Bad("New PIN must be 4 to 8 digits")
        salt = _secrets.token_hex(8)
        new["settings_pin_hash"] = f"{salt}${_pin_hash(pin, salt)}"
    return new


def _write_config(new: dict) -> None:
    path = BASE / "config.json"
    backups = BASE / "backups"
    try:
        backups.mkdir(exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        (backups / f"config-{stamp}.json").write_text(path.read_text(encoding="utf-8-sig"), encoding="utf-8")
        for old in sorted(backups.glob("config-*.json"))[:-10]:   # keep the last 10
            old.unlink()
    except OSError as e:
        log.warning("Couldn't back up config.json: %s", e)
    # Written in place: config.json is a single bind-mounted file, which can't be swapped by rename
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(new, fh, indent=2, ensure_ascii=False)
        fh.write("\n")


async def settings_save(request: web.Request) -> web.Response:
    if not _token_ok(request):
        raise web.HTTPUnauthorized()
    if not _config_writable():
        return web.json_response({"error": "config.json is read-only – see the note on this page"}, status=409)
    try:
        form = await request.json()
        new = _build_config(form, await _frigate_camera_names(request.app["http"]))
    except _Bad as e:
        return web.json_response({"error": str(e)}, status=400)
    except Exception:
        return web.json_response({"error": "Couldn't read the form"}, status=400)
    _write_config(new)
    log.info("Settings saved from %s – restarting to apply them", request.remote)
    # Exit shortly after replying; Docker's restart policy starts the dashboard again with the new config
    asyncio.get_running_loop().call_later(1.0, os._exit, 0)
    return web.json_response({"ok": True, "restarting": True})


async def page_config(request: web.Request) -> web.Response:
    d = CFG.get("dashboard", {})
    return web.json_response({
        "cameras": CFG["frigate"]["cameras"],
        "doorbell_camera": doorbell_camera(),
        "night_start": d.get("night_start", ""),
        "night_end": d.get("night_end", ""),
        "slide_seconds": d.get("slide_seconds", 20),
        "camera_refresh_seconds": d.get("camera_refresh_seconds", 2),
        "alert_seconds": d.get("alert_seconds", 60),
        # Move cameras that Frigate sees a person on to the top of the list
        "sort_cameras_by_activity": d.get("sort_cameras_by_activity", True),
        # Which Frigate objects move a camera up, e.g. ["person"] or ["person", "car", "dog"]
        "sort_labels": d.get("sort_labels", ["person"]),
        # True = plain motion (trees, rain, headlights) also moves a camera up
        "sort_on_motion": d.get("sort_on_motion", False),
        # Cameras that see a person play live (5 fps) instead of snapshots; how many at once per screen
        "live_on_activity": d.get("live_on_activity", True),
        "max_live_tiles": d.get("max_live_tiles", 3),
        # Seasonal themes: "auto" (by date), "off", or one theme to force, e.g. "christmas"
        "theme": d.get("theme", "auto"),
        # Birthdays: [{"name": "Alex", "date": "1990-06-01"}, …] – "Happy Birthday" theme on the day
        "birthdays": [{"name": b["name"], "date": b["date"]} for b in CFG.get("birthdays", [])
                      if b.get("name") and re.fullmatch(r"\d{4}-\d\d-\d\d", str(b.get("date", "")))],
        "title": d.get("title", "Home"),
        # Changes only when the page file is updated, so open dashboards reload themselves.
        # (Not on server restarts: a reload drops full screen until someone taps the Portal.)
        "version": str(int((BASE / "static" / "index.html").stat().st_mtime)),
    })


APP_FILES = {"manifest.webmanifest": "application/manifest+json", "icon-192.png": "image/png", "icon-512.png": "image/png"}


async def app_file(request: web.Request) -> web.FileResponse:
    """Home-screen app files: lets the Portal's browser run the dashboard full screen from a home-screen icon."""
    name = request.match_info["name"]
    if name not in APP_FILES or not (BASE / "static" / name).exists():
        raise web.HTTPNotFound()
    return web.FileResponse(BASE / "static" / name, headers={"Content-Type": APP_FILES[name]})


CHARACTER_TYPES = {".png": "image/png", ".gif": "image/gif", ".webp": "image/webp", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}


def _character_dir(theme: str):
    d = BASE / "static" / "characters" / theme
    return d if re.fullmatch(r"[a-z]{3,12}", theme) and d.is_dir() else None


async def characters_list(request: web.Request) -> web.Response:
    """Your own pictures that pop up during a theme: put them in static/characters/<theme>/ (e.g. christmas)."""
    d = _character_dir(request.match_info["theme"])
    files = sorted(f.name for f in d.iterdir() if f.suffix.lower() in CHARACTER_TYPES and f.is_file()) if d else []
    return web.json_response(files, headers={"Cache-Control": "no-store"})


async def character_file(request: web.Request) -> web.FileResponse:
    d, name = _character_dir(request.match_info["theme"]), request.match_info["name"]
    p = (d / name) if d else None
    if not p or "/" in name or "\\" in name or name.startswith(".") or p.suffix.lower() not in CHARACTER_TYPES or not p.is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(p, headers={"Content-Type": CHARACTER_TYPES[p.suffix.lower()], "Cache-Control": "max-age=3600"})


async def index(request: web.Request) -> web.FileResponse:
    return web.FileResponse(BASE / "static" / "index.html", headers={"Cache-Control": "no-store"})


async def on_startup(app: web.Application) -> None:
    # ssl=False: Frigate's port 8971 uses a self-signed certificate on the home LAN
    # unsafe=True: keep Frigate's login cookie even though it's addressed by IP
    app["http"] = ClientSession(timeout=ClientTimeout(total=15), connector=TCPConnector(ssl=False),
                                cookie_jar=CookieJar(unsafe=True))
    # Separate session for internet services (weather) with normal certificate checks
    app["web"] = ClientSession(timeout=ClientTimeout(total=15))
    APP["http"] = app["http"]
    # Log in to Frigate in the background so the dashboard starts even if Frigate is still booting
    app["frigate_login"] = asyncio.create_task(frigate_login(app["http"]))
    app["reolink"] = asyncio.create_task(reolink_listener(app))
    app["activity"] = asyncio.create_task(frigate_activity_listener(app))
    app["ptz"] = asyncio.create_task(ptz_tracker(app))


async def on_cleanup(app: web.Application) -> None:
    app["reolink"].cancel()
    app["activity"].cancel()
    app["ptz"].cancel()
    await app["http"].close()
    await app["web"].close()


def main() -> None:
    app = web.Application()
    app.router.add_get("/", index)
    app.router.add_post("/api/doorbell/talk", doorbell_talk)
    app.router.add_get("/api/guest-wifi.svg", guest_wifi_qr)
    app.router.add_get("/api/guest-wifi", guest_wifi_info)
    app.router.add_get("/api/nowplaying", now_playing_get)
    app.router.add_post("/api/nowplaying", now_playing_post)
    app.router.add_get("/settings", settings_page)
    app.router.add_get(r"/{name:(manifest\.webmanifest|icon-192\.png|icon-512\.png)}", app_file)
    app.router.add_get("/api/settings/status", settings_status)
    app.router.add_post("/api/settings/login", settings_login)
    app.router.add_get("/api/settings", settings_get)
    app.router.add_get("/api/settings/ptz", ptz_info)
    app.router.add_post("/api/settings/ptz/home", ptz_home_now)
    app.router.add_post("/api/settings", settings_save)
    app.router.add_get("/api/characters/{theme}", characters_list)
    app.router.add_get("/characters/{theme}/{name}", character_file)
    app.router.add_get("/api/config", page_config)
    app.router.add_get("/api/state", state)
    app.router.add_route("*", "/api/ring", ring_webhook)
    app.router.add_get("/api/photos", immich_random)
    app.router.add_get("/api/photo/{id}", immich_photo)
    app.router.add_get("/api/photo/{acct}/{id}", immich_photo)
    app.router.add_get("/api/camera/{camera}.jpg", frigate_snapshot)
    app.router.add_get("/api/activity", camera_activity)
    app.router.add_get("/api/camera/{camera}/live", camera_live)
    app.router.add_get("/api/visitors", visitors_list)
    app.router.add_get("/api/visitor/{id}.jpg", visitor_photo)
    app.router.add_post("/api/visitors/clear", visitors_clear)
    app.router.add_get("/api/weather", weather)
    app.router.add_get("/api/calendar", calendar)
    app.router.add_post("/api/doorbell/webrtc", doorbell_webrtc)
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    port = int(CFG.get("port", 8090))
    log.info("Dashboard on http://0.0.0.0:%s", port)
    web.run_app(app, host="0.0.0.0", port=port, print=None)


if __name__ == "__main__":
    main()
