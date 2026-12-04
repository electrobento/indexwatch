"""Fake Sonarr: uvicorn tests.mock_sonarr:app --port 7879"""
from datetime import datetime, timedelta, timezone
from fastapi import FastAPI

app = FastAPI()
def ts(m): return (datetime.now(timezone.utc) - timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%S.1234567Z")
Q = {"quality": {"name": "WEBDL-1080p"}}

def grab(eid, ep, dl, title, ix, cf, m):
    return {"eventType": "grabbed", "episodeId": eid, "downloadId": dl, "sourceTitle": title, "date": ts(m),
            "customFormatScore": cf, "quality": Q, "series": {"title": "Show"},
            "episode": {"seasonNumber": 1, "episodeNumber": ep}, "data": {"indexer": ix, "size": "1000000000"}}

def rel(ix, title, cf, full=False, eps=(1,), rej=None):
    return {"guid": f"{ix}-{title}", "indexer": ix, "title": title, "qualityWeight": 15, "customFormatScore": cf,
            "quality": Q, "size": 1_000_000_000, "ageHours": 1.0, "rejections": rej or [],
            "fullSeason": full, "episodeNumbers": list(eps)}

@app.get("/api/v3/system/status")
def status():
    return {"appName": "Sonarr", "version": "9.9.9.9"}

@app.get("/api/v3/indexer")
def indexer_list():
    return [{"id": 1, "name": "IdxA", "enableRss": True, "enableAutomaticSearch": True, "enableInteractiveSearch": True},
            {"id": 2, "name": "IdxB", "enableRss": True, "enableAutomaticSearch": True, "enableInteractiveSearch": True}]

@app.get("/api/v3/health")
def health():
    return []        # nothing failing

@app.get("/api/v3/history")
def history(page: int = 1, pageSize: int = 200, sortKey: str = "", sortDirection: str = "",
            includeSeries: bool = False, includeEpisode: bool = False):
    recs = [
        grab(10, 1, "S1", "Show.S01E01.1080p", "IdxA", 3000, 4),
        {"eventType": "downloadFolderImported", "episodeId": 10, "downloadId": "S1", "date": ts(1)},
        grab(20, 1, "P1", "Show.S02.1080p.Pack", "IdxB", 2000, 5),   # one history row per episode
        grab(21, 2, "P1", "Show.S02.1080p.Pack", "IdxB", 2000, 5),
        {"eventType": "downloadFailed", "episodeId": 20, "downloadId": "P1", "date": ts(2)},
        {"eventType": "downloadFailed", "episodeId": 21, "downloadId": "P1", "date": ts(2)},
    ]
    return {"page": 1, "pageSize": 200, "totalRecords": len(recs), "records": recs}

@app.get("/api/v3/release")
def release(episodeId: int):
    # A alone at 3000; B lower; C is highest but a full-season pack, D a multi-episode release (both excluded)
    return [rel("IdxA", "Show.S01E01.1080p.A", 3000, rej=["Release in queue already"]),
            rel("IdxB", "Show.S01E01.1080p.B", 1500),
            rel("IdxC", "Show.S01.1080p.Pack", 9000, full=True, eps=(1, 2, 3)),
            rel("IdxD", "Show.S01E01-E02.1080p", 8000, eps=(1, 2))]
