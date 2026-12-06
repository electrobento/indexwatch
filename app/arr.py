import re
import httpx
from . import config as cfg

TRANSPORT = None   # tests inject an httpx transport here

def normalize_url(u):
    """'http://host:7878/' and 'http://host:7878/api/v3' both become 'http://host:7878'. Returns None if it is not an http(s) address."""
    u = (u or "").strip()
    u = re.sub(r"/api(/v\d+)?/?$", "", u.rstrip("/"), flags=re.I).rstrip("/")
    return u if re.match(r"^https?://[^\s/]+", u, re.I) and not re.search(r"\s", u) else None

def clean_key(k):
    k = (k or "").strip()
    return k if k and re.fullmatch(r"[\x21-\x7e]+", k) else None   # printable ASCII only: it goes into an HTTP header

def test_connection(app, url, key, transport=None):
    """Ask the instance who it is. Returns {ok, message, version}. Never raises."""
    nice = app.capitalize()
    if cfg.DEMO:
        return {"ok": False, "version": None, "message": "Connections are turned off in the demo."}
    transport = transport or TRANSPORT
    try:
        with httpx.Client(base_url=url.rstrip("/") + "/api/v3", headers={"X-Api-Key": key},
                          timeout=httpx.Timeout(10.0), transport=transport) as c:
            r = c.get("/system/status")
    except httpx.ConnectTimeout:
        return {"ok": False, "version": None, "message": "No answer within 10 seconds. Check the address and that the container can reach it."}
    except httpx.TimeoutException:
        return {"ok": False, "version": None, "message": "The server answered too slowly (over 10 seconds)."}
    except httpx.ConnectError:
        return {"ok": False, "version": None, "message": "Could not connect. Inside this container, 'localhost' means IndexWatch itself: use the host's IP address or a container name on a shared Docker network."}
    except (httpx.InvalidURL, httpx.UnsupportedProtocol):
        return {"ok": False, "version": None, "message": "That does not look like a valid address."}
    except Exception as e:
        return {"ok": False, "version": None, "message": f"Connection failed ({type(e).__name__})."}
    if r.status_code in (401, 403):
        return {"ok": False, "version": None, "message": f"The API key was rejected. Copy it from {nice}: Settings, General, API Key."}
    if r.status_code == 404:
        return {"ok": False, "version": None, "message": f"Nothing answered at that address. Check the port and any URL base (for example /{app})."}
    if r.status_code != 200:
        return {"ok": False, "version": None, "message": f"{nice} answered with HTTP {r.status_code}."}
    try:
        d = r.json()
        name, version = str(d.get("appName") or "").lower(), str(d.get("version") or "")
    except ValueError:
        return {"ok": False, "version": None, "message": "That address answered, but not like Radarr or Sonarr. Check the address."}
    other = "sonarr" if app == "radarr" else "radarr"
    if other in name:
        return {"ok": False, "version": version, "message": f"That address is a {other.capitalize()}, not a {nice}."}
    return {"ok": True, "version": version, "message": f"{nice} {version} connected." if version else f"{nice} connected."}

class Arr:
    """Client for Radarr or Sonarr (same v3 API shape, different ids)."""
    def __init__(self, app, name, url, key):
        if cfg.DEMO:
            raise RuntimeError("outside connections are turned off in demo mode")
        self.app = app    # "radarr" | "sonarr"
        self.name = name  # the instance's slot (its permanent id)
        self.url, self.key = url, key
        self.c = httpx.Client(base_url=url.rstrip("/") + "/api/v3", headers={"X-Api-Key": key},
                              timeout=httpx.Timeout(300.0, connect=15.0))

    def close(self):
        try:
            self.c.close()
        except Exception:
            pass

    def history(self, page, page_size=200):
        params = {"page": page, "pageSize": page_size, "sortKey": "date", "sortDirection": "descending"}
        if self.app == "radarr":
            params["includeMovie"] = "true"
        else:
            params.update({"includeSeries": "true", "includeEpisode": "true"})
        r = self.c.get("/history", params=params)
        r.raise_for_status()
        return r.json()

    def releases(self, media_id):
        # Same call Interactive Search uses: queries every indexer and scores the results.
        key = "movieId" if self.app == "radarr" else "episodeId"
        r = self.c.get("/release", params={key: media_id})
        r.raise_for_status()
        return r.json()

    def indexers(self):
        """The indexers configured in this instance: [{id, name, enable flags...}]. Used for rename hints, the active/removed
        states and the list stored with each check."""
        r = self.c.get("/indexer")
        r.raise_for_status()
        return r.json()

    def queue(self, page, page_size=200):
        """The download queue (what Radarr/Sonarr are still tracking). Used to notice a grab whose download was removed
        from the queue by hand: Radarr/Sonarr write no history event for that unless it is blocklisted."""
        params = {"page": page, "pageSize": page_size}
        params["includeUnknownMovieItems" if self.app == "radarr" else "includeUnknownSeriesItems"] = "true"
        r = self.c.get("/queue", params=params)
        r.raise_for_status()
        return r.json()

    def quality_profiles(self):
        """[{id, name, ...}]: to show which profile a grab was made under."""
        r = self.c.get("/qualityprofile")
        r.raise_for_status()
        return r.json()

    def health(self):
        """Radarr/Sonarr's health messages. Used only to notice indexers they have put in backoff after failures."""
        r = self.c.get("/health")
        r.raise_for_status()
        return r.json()
