"""The webhook token must never appear in the logs (people paste logs into bug reports)."""
import os, sys, tempfile, subprocess, time, socket, logging
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
ok = []
def check(c, msg):
    ok.append(bool(c)); print(("PASS " if c else "FAIL ") + msg)
import httpx
os.environ["DATA_DIR"] = tempfile.mkdtemp()
from app import main

f = main._HideSecrets()
def mk(msg, args): return logging.LogRecord("uvicorn.access", logging.INFO, "", 0, msg, args, None)
r = mk('%s - "%s %s HTTP/%s" %d', ("1.2.3.4:5", "POST", "/webhook/radarr?token=AbC_123-xyz&x=1", "1.1", 200)); f.filter(r)
check("token=***&x=1" in r.getMessage() and "AbC_123" not in r.getMessage(), "access-log line: token masked, other parameters kept")
r = mk('%s "%s"', ("a", "/webhook/sonarr?x=1&token=SECRET")); f.filter(r); check("SECRET" not in r.getMessage() and "token=***" in r.getMessage(), "token after another parameter is masked too")
r = mk("GET /grabs?q=token HTTP/1.1", ()); f.filter(r); check(r.getMessage() == "GET /grabs?q=token HTTP/1.1", "a search for the word 'token' is left alone")
r = mk("plain message", None); check(f.filter(r) and r.getMessage() == "plain message", "ordinary messages pass through untouched")

# a real server, a real request, the real log output
s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
log = tempfile.NamedTemporaryFile("w+", suffix=".log", delete=False)
env = {**os.environ, "DATA_DIR": tempfile.mkdtemp()}
srv = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)], cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
try:
    for _ in range(40):
        try: httpx.get(f"http://127.0.0.1:{port}/health"); break
        except Exception: time.sleep(0.25)
    httpx.post(f"http://127.0.0.1:{port}/webhook/radarr?token=LIVETOKEN987654", json={"eventType": "Test"})
    time.sleep(0.5)
finally:
    srv.terminate(); srv.wait(5)
out = open(log.name).read()
check("/webhook/radarr?token=***" in out and "LIVETOKEN987654" not in out, "live server: the access log shows the request with the token masked")
print(f"\n{sum(ok)}/{len(ok)} checks passed"); sys.exit(0 if all(ok) else 1)
