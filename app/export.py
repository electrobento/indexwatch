"""CSV export for offline / AI analysis.

Privacy rule: by default nothing that says WHAT was downloaded leaves the app (the person downloading can opt in to
names for a single download; see build_all(with_names=True)). No movie/show names, release titles, filenames,
GUIDs, download client ids or Radarr/Sonarr media ids. Rows are keyed by IndexWatch's own opaque grab_id.
Releases that appear on several indexers are linked with a salted one-way hash (release_key); the salt stays in the
database, so the hash can't be reversed or guessed from a title list.
"""
import csv, hashlib, hmac, io, json, re, secrets, zipfile
from . import analysis, config as cfg, db, store

def _salt():
    r = db.row("SELECT v FROM kv WHERE k='export_salt'")
    if r:
        return r["v"].encode()
    db.run("INSERT OR IGNORE INTO kv VALUES('export_salt',?)", (secrets.token_hex(16),))
    return db.row("SELECT v FROM kv WHERE k='export_salt'")["v"].encode()

def release_key(title, salt):
    norm = re.sub(r"[^a-z0-9]+", "", (title or "").lower())
    return hmac.new(salt, norm.encode(), hashlib.sha256).hexdigest()[:10] if norm else ""

def rejection_classes(rejections):
    """Coarse categories only. The raw rejection text is never exported (it can name the movie or file)."""
    out = set()
    for r in rejections:
        t = r.lower()
        if any(s in t for s in cfg.IGNORABLE):
            out.add("library_state")
        elif "blocklist" in t:
            out.add("blocklisted")
        elif "language" in t:
            out.add("language")
        elif "size" in t or "larger than" in t or "smaller than" in t:
            out.add("size")
        elif re.search(r"\bage\b|retention", t):
            out.add("age_or_retention")
        elif "custom format" in t:
            out.add("custom_format_score")
        elif "quality" in t:
            out.add("quality")
        else:
            out.add("other")
    return "|".join(sorted(out))

def _gib(n):
    return round(n / 1024 ** 3, 1) if n else ""

def _safe(v):
    if v is None:
        return ""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v          # stop spreadsheet formula injection from odd indexer names
    return v

def to_csv(header, rows):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(header)
    w.writerows([[_safe(x) for x in r] for r in rows])
    return buf.getvalue()

GRAB_COLS = ["grab_id", "app", "instance", "kind", "grabbed_at_utc", "indexer", "quality", "grabbed_cf_score",
             "size_gib", "outcome", "hours_to_outcome", "counts_in_dashboard_checks"]
CHECK_COLS = ["checked", "indexers_with_results", "top_indexers", "decisive", "sole_source", "score_lead",
              "quality_tier_lead", "grabbed_indexer_was_top"]
CAND_COLS = ["grab_id", "app", "instance", "check", "check_ran_at_utc", "indexer", "quality", "quality_weight",
             "cf_score", "size_gib", "age_hours", "is_pack", "eligible", "rejection_classes", "release_key",
             "is_grabbed_release"]

def _check_cells(a, grabbed_indexer, done):
    if not done:
        return [0, "", "", "", "", "", "", ""]
    if a is None:
        return [1, 0, "", "", "", "", "", ""]
    return [1, len(a["present"]), "|".join(a["top"]), int(a["decisive"]), int(a["sole_source"]),
            "" if a["gap_cf"] is None else a["gap_cf"], int(a["quality_gap"]), int(grabbed_indexer in a["top"])]

def build_all(days=90, source="all", instance="all", with_names=False):
    salt = _salt()
    names = store.instance_names()
    early, final = cfg.OFFSETS[0][0], cfg.OFFSETS[-1][0]
    g_rows, c_rows = [], []
    for g in analysis.select_grabs(days, source, instance):
        gkey = release_key(g["release_title"], salt)
        hrs = ""
        if g["outcome_at"] and g["outcome"] not in ("pending", "removed"):   # removed: only when it was noticed
            hrs = round((store.parse(g["outcome_at"]) - store.parse(g["grabbed_at"])).total_seconds() / 3600, 1)
        probes = {p["label"]: p for p in db.rows("SELECT * FROM probes WHERE grab_id=? AND status='done'", (g["id"],))}
        results = {}
        for label, p in probes.items():
            cands = db.rows("SELECT * FROM candidates WHERE probe_id=?", (p["id"],))
            results[label] = analysis.analyze(cands)
            for c in cands:
                rej = json.loads(c["rejections"] or "[]")
                ck = release_key(c["title"], salt)
                crow = [g["id"], g["source"], names.get(g["instance"], g["instance"]), label, p["ran_at"], c["indexer"], c["quality"],
                        c["quality_weight"], c["cf_score"], _gib(c["size"]),
                        "" if c["age_hours"] is None else round(c["age_hours"], 1), c["is_pack"],
                        int(not c["is_pack"] and analysis.eligible(rej, cfg.IGNORABLE)),
                        rejection_classes(rej), ck, int(bool(gkey) and ck == gkey)]
                if with_names:
                    crow[1:1] = [c["title"]]                  # release_title, right after grab_id
                    crow.append(" | ".join(rej))              # rejections: the full text
                c_rows.append(crow)
        row = [g["id"], g["source"], names.get(g["instance"], g["instance"]), g["kind"], g["grabbed_at"], g["indexer"], g["quality"],
               g["cf_score"], _gib(g["size"]), g["outcome"], hrs,
               int(g["outcome"] != "failed" and g["kind"] != "pack")]
        if with_names:
            row[1:1] = [g["media_title"], g["release_title"]]   # media_title, release_title, right after grab_id
        for label in (early, final):
            row += _check_cells(results.get(label), g["indexer"], label in probes)
        g_rows.append(row)
    gcols, ccols = list(GRAB_COLS), list(CAND_COLS)
    if with_names:
        gcols[1:1] = ["media_title", "release_title"]
        ccols[1:1] = ["release_title"]
        ccols.append("rejections")
    grabs_csv = to_csv(gcols + [f"early_{c}" for c in CHECK_COLS] + [f"final_{c}" for c in CHECK_COLS], g_rows)
    cands_csv = to_csv(ccols, c_rows)

    r = analysis.build_report(days, source, instance)
    i_rows = []
    for i in r["indexers"]:
        g = lambda k: i.get(k, 0)
        i_rows.append([i["indexer"], g("grabs"), g("packs"), g("imported"), g("failed"), g("pending"),
                       "" if i["import_rate"] is None else round(i["import_rate"], 1), g("decisive_early"),
                       g("decisive_final"), g("top_final"), g("seen_final"), g("quality_wins"),
                       "" if i["avg_gap"] is None else round(i["avg_gap"], 1), i["verdict"],
                       days, source, instance, r["early_label"], r["final_label"], r["n_early"], r["n_final"],
                       r["min_sample"], r["n_grabs"], r["n_checked"], r["first_check"] or "", r["n_failed_excluded"]])
    idx_csv = to_csv(["indexer", "grabs", "pack_grabs", "imported", "failed", "pending", "import_rate_pct",
                      "decisive_early", "decisive_final", "top_ranked_final", "offered_results_final",
                      "wins_by_quality_tier", "avg_score_lead_when_decisive", "verdict", "window_days", "app_filter",
                      "client_filter", "early_check", "final_check", "grabs_checked_early", "grabs_checked_final",
                      "min_sample_for_verdict", "grabs_in_window_all", "grabs_with_any_check",
                      "first_check_utc", "failed_grabs_excluded_from_checks"], i_rows)
    return {"grabs.csv": grabs_csv, "candidates.csv": cands_csv, "indexers.csv": idx_csv,
            "dictionary.txt": DICTIONARY.format(early=early, final=final, **(_NAMED if with_names else _ANON))}

def build_zip(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in files.items():
            z.writestr(name, text)
    return buf.getvalue()

_ANON = {
    "privacy": ("These files contain NO titles, filenames, release names, GUIDs, download-client ids or Radarr/Sonarr ids.\n"
                "Rows are keyed by grab_id, an opaque number created by IndexWatch. All times are UTC (ISO 8601).\n"
                "Instance names are labels chosen by the owner (for example one per client)."),
    "rawrej": " - raw rejection text is deliberately not exported",
    "named_cols": "",
}
_NAMED = {
    "privacy": ("NAMES ARE INCLUDED in these files: the show/movie titles and release names of the downloads, plus the full\n"
                "rejection text. The person who exported chose this for this download only. Do not share them publicly.\n"
                "There are still no GUIDs, download-client ids or Radarr/Sonarr ids. Rows are keyed by grab_id, an opaque number\n"
                "created by IndexWatch. All times are UTC (ISO 8601). Instance names are labels chosen by the owner."),
    "rawrej": "; the full text is in the rejections column",
    "named_cols": ("\nExtra columns in this export: grabs.csv has media_title (the show or movie, with the episode for a series) and\n"
                   "release_title (the release that was grabbed) right after grab_id. candidates.csv has release_title (the release\n"
                   "that indexer offered) right after grab_id, and rejections (the full rejection text, | separated) as the last column."),
}

DICTIONARY = """IndexWatch export - data dictionary
====================================

PURPOSE
IndexWatch measures how useful each Usenet indexer is to a Radarr/Sonarr setup. After every grab it re-runs the
search and records what every indexer offered, so you can judge which indexers are redundant.

PRIVACY
{privacy}

FILES
grabs.csv       One row per grab (a download Radarr/Sonarr started). Joins to candidates.csv on grab_id.
candidates.csv  One row per release offered by an indexer at each re-check of a grab.
indexers.csv    Per-indexer summary for the same filters (what the dashboard table shows).
Grabs that the owner excluded from the statistics in the app are not in any of these files.

CONCEPTS
- Check: a re-search after a grab. The first offset is the "early" check ({early}), the last is the "final" check
  ({final}). Early = what was visible soon after the grab; final = after slower indexers had time to catch up.
- Ranking: a release is ranked by (quality tier, then custom-format score). Releases with the same quality name share a tier, so a PROPER/REPACK is not ranked above another release of that quality.
- Eligible: a candidate counts unless it was rejected for a real reason (blocklisted, wrong language, below minimum
  score...). Rejections that only describe the library (already in queue, existing file, not an upgrade) do not
  disqualify it. Packs (season packs / multi-episode releases) are never compared with single episodes.
- Top indexers: the indexer(s) offering the highest-ranked eligible release.
- Decisive: exactly one indexer offered the top-ranked release. If two or more tie, the grab is redundant.
- Score lead: custom-format points the decisive indexer led the next-best indexer by (same quality tier only).

grabs.csv columns
grab_id; app (radarr|sonarr); instance; kind (single|pack); grabbed_at_utc; indexer (the one grabbed from); quality;
grabbed_cf_score; size_gib (1 decimal); outcome (imported|failed|ignored|removed|pending; removed = taken out of
the queue by hand, without blocklisting; pending also covers downloads blocked by "not an upgrade"); hours_to_outcome
(empty for removed and pending); counts_in_dashboard_checks (1 if the grab counts toward the
decisive / top-ranked / redundancy numbers; 0 for failed downloads and packs. To reproduce the dashboard, use only
rows with 1).
Then two groups of 8 columns, prefixed early_ and final_:
  checked (1 if that check ran, else 0); indexers_with_results (indexers with an eligible release);
  top_indexers (| separated); decisive (1/0); sole_source (1 if only one indexer returned any eligible release);
  score_lead (blank if not decisive or different quality tiers); quality_tier_lead (1 if the decisive indexer won on
  quality tier rather than score); grabbed_indexer_was_top (1 if the indexer actually grabbed from was among the top).
  Packs have no checks, so their check columns are 0.

candidates.csv columns
grab_id; app; instance; check (label of the re-check, e.g. 5m or 24h); check_ran_at_utc; indexer; quality;
quality_weight (as reported by Radarr/Sonarr; higher = better tier; includes a small bump for PROPER/REPACK that IndexWatch ignores when ranking); cf_score; size_gib; age_hours (age of the release when seen); is_pack;
eligible (1/0, as defined above); rejection_classes (| separated categories: library_state, blocklisted, language,
size, age_or_retention, custom_format_score, quality, other{rawrej});
release_key (salted one-way hash of the release name: the same release offered by several indexers shares a key, and
it is stable across exports; it cannot be reversed to a name); is_grabbed_release (1 if this candidate is the release
that was grabbed).{named_cols}

indexers.csv columns
indexer; grabs; pack_grabs; imported; failed; pending; import_rate_pct (imported / (imported + failed));
decisive_early; decisive_final; top_ranked_final; offered_results_final (final checks where the indexer returned an
eligible release); wins_by_quality_tier; avg_score_lead_when_decisive; verdict (Keep | Marginal | Drop
candidate | Not enough data | No check data; Marginal only appears when "Minimum decisive grabs for Keep" is above 1); then the filter and sample metadata: window_days, app_filter, client_filter,
early_check, final_check, grabs_checked_early, grabs_checked_final, min_sample_for_verdict, grabs_in_window_all
(all grabs in the window, across all indexers), grabs_with_any_check (how many of those had a re-check),
first_check_utc (when re-checks began; no grab before this has check data); failed_grabs_excluded_from_checks.

TWO TIME SPANS IN indexers.csv (read this before comparing columns)
- History columns (grabs, pack_grabs, imported, failed, pending, import_rate_pct) cover EVERY grab in the window,
  including history that was read from Radarr/Sonarr when IndexWatch was first set up (up to the backfill setting).
- Check columns (decisive_*, top_ranked_final, offered_results_final, wins_by_quality_tier, avg_score_lead_*) only
  exist for grabs that were re-checked, i.e. grabs made after IndexWatch was running. Backfilled history cannot be
  re-checked, because the search results of that day are gone.
  So grabs (history) is often much larger than grabs_checked_final. Compare check columns against
  grabs_checked_final, not against grabs. Verdicts use only the check columns.

DESIGN DECISIONS (why the data looks the way it does)
- Failed downloads earn no check credit. When a download fails, Radarr/Sonarr usually grabs another release for the same
  episode or movie, which is a new grab with its own checks. Counting both would credit one episode several times, so
  grabs with outcome=failed are left out of decisive / top-ranked / redundancy numbers (counts_in_dashboard_checks = 0).
  They still count in grabs, failed and import_rate_pct. Their check rows stay in candidates.csv: the failed release is
  usually blocklisted by then, so those checks show a different top release than the original grab did.
- IndexWatch defers to Radarr/Sonarr. It does not judge releases itself: no size, quality or "is this a fake" rules of
  its own. A candidate is ineligible only if Radarr/Sonarr rejected it for a real reason (that includes their size
  limits and wrong-episode rejections, shown in rejection_classes). Small or odd-sized listings are normally already
  rejected that way (rejection_classes contains "size", eligible = 0). Do not exclude more than the app already does.
- Same release name at different sizes is normal: one indexer can list a release name more than once (different
  uploads), and different indexers can carry different reposts. release_key only links identical names, not
  identical files. Several rows with the same indexer and release_key in one check are expected.
- Every grab is treated as an independent decision of the owner's setup, even several from the same show or batch.
  The question answered is "what would this setup's own history have lost without indexer X", not a forecast for
  unknown future shows.
- Manual grabs are not flagged and grabbed_indexer_was_top is informational only; it is not used for verdicts.
- The search is re-run through Radarr/Sonarr (which queries NZBHydra), so results may come from Hydra's 15-minute
  cache; the early check can therefore resemble the grab-time search.

CAVEATS FOR ANALYSIS
- Verdicts need roughly 30+ final checks; small samples are noise.
- Failed downloads can come from the Usenet provider (retention, missing articles), not the indexer.
- Manual grabs are not distinguished from automatic ones.
- An indexer can look decisive simply because it is the only one carrying a niche, not because it is better.
- Indexers must keep the same name across instances for numbers to pool.
"""
