"""Tiny fake Radarr for local testing: uvicorn tests.mock_radarr:app --port 7878"""
from datetime import datetime, timedelta, timezone
from fastapi import FastAPI

app = FastAPI()
def ts(m): return (datetime.now(timezone.utc) - timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%S.1234567Z")

def rel(ix, title, cf, qw=20, rej=None):
    return {"guid": f"{ix}-{title}", "indexer": ix, "title": title, "qualityWeight": qw, "customFormatScore": cf,
            "quality": {"quality": {"name": "WEBDL-2160p"}}, "size": 18_000_000_000, "ageHours": 1.0,
            "rejections": rej or []}

@app.get("/api/v3/system/status")
def status():
    return {"appName": "Radarr", "version": "9.9.9.9"}

@app.get("/api/v3/indexer")
def indexer_list():
    return [{"id": 1, "name": "IdxA", "enableRss": True, "enableAutomaticSearch": True, "enableInteractiveSearch": True},
            {"id": 2, "name": "IdxB", "enableRss": True, "enableAutomaticSearch": True, "enableInteractiveSearch": True}]

@app.get("/api/v3/health")
def health():
    return []        # nothing failing

@app.get("/api/v3/history")
def history(page: int = 1, pageSize: int = 200, sortKey: str = '', sortDirection: str = '', includeMovie: bool = False):
    recs = [
        {"eventType": "downloadFolderImported", "movieId": 1, "downloadId": "D1", "date": ts(1)},
        {"eventType": "grabbed", "movieId": 1, "downloadId": "D1", "sourceTitle": "Movie.One.2026.2160p",
         "date": ts(3), "customFormatScore": 6200, "quality": {"quality": {"name": "WEBDL-2160p"}},
         "movie": {"title": "Movie One", "year": 2026}, "data": {"indexer": "IdxA", "size": "18000000000"}},
        {"eventType": "downloadFailed", "movieId": 3, "downloadId": "D3", "date": ts(2)},
        {"eventType": "grabbed", "movieId": 3, "downloadId": "D3", "sourceTitle": "Movie.Three.2026.2160p",
         "date": ts(4), "customFormatScore": 4500, "quality": {"quality": {"name": "WEBDL-2160p"}},
         "movie": {"title": "Movie Three", "year": 2026}, "data": {"indexer": "IdxC", "size": "9000000000"}},
    ]
    return {"page": 1, "pageSize": 200, "totalRecords": len(recs), "records": recs}

@app.get("/api/v3/release")
def release(movieId: int):
    if movieId == 1:   # tie at the top: A and B both offer 6200
        return [rel("IdxA", "Movie.One.2160p.Kitsune", 6200, rej=["Existing file meets cutoff"]),
                rel("IdxB", "Movie.One.2160p.Kitsune", 6200), rel("IdxC", "Movie.One.2160p.Other", 4705)]
    if movieId == 2:   # A alone at 6200; C is higher but blocklisted (ineligible)
        return [rel("IdxA", "Movie.Two.2160p", 6200, rej=["Release in queue already"]),
                rel("IdxB", "Movie.Two.2160p.x", 4500), rel("IdxC", "Movie.Two.Bad", 9000, rej=["Blocklisted"])]
    return [rel("IdxC", "Movie.Three.2160p", 4500)]
