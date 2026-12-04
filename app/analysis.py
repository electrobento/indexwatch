import json, re
from collections import defaultdict
from datetime import timedelta
from . import config as cfg, db, store

def eligible(rejections, ignorable):
    """A candidate counts if every rejection is just about library state (queue, existing file...)."""
    return all(any(s in r.lower() for s in ignorable) for r in rejections)

def excluded_reason(rejections, is_pack, ignorable):
    """Short label for why a release is left out of the ranking (None when it counts)."""
    if is_pack:
        return "pack"
    bad = [r.lower() for r in rejections if not any(s in r.lower() for s in ignorable)]
    if not bad:
        return None
    for label, test in (("blocklisted", lambda t: "blocklist" in t), ("language", lambda t: "language" in t),
                        ("size limit", lambda t: "size" in t or "larger than" in t or "smaller than" in t),
                        ("age or retention", lambda t: bool(re.search(r"\bage\b|retention", t))),
                        ("custom format score", lambda t: "custom format" in t), ("quality rule", lambda t: "quality" in t)):
        if any(test(t) for t in bad):
            return label
    return "rejected by Radarr/Sonarr"

def tier_bases(cands):
    """Lowest quality weight seen for each quality name within one check.
    Radarr/Sonarr add a small bump to the weight of a PROPER/REPACK (e.g. 1301 -> 1302), whatever the
    "propers and repacks" setting says. Ranking on the raw weight would let a revision beat a release of the
    same quality that has a much higher custom format score, so releases of the same quality name share one tier."""
    base = {}
    for c in cands:
        q, w = c.get("quality"), c.get("quality_weight") or 0
        if q:
            base[q] = min(base.get(q, w), w)
    return base

def tier_of(c, base):
    return base.get(c.get("quality"), c.get("quality_weight") or 0)

def analyze(cands, ignorable=None):
    """Which indexer(s) offered the best-ranked eligible release?
    Rank = (quality tier, custom format score). A PROPER/REPACK is not a higher tier (see tier_bases)."""
    ignorable = cfg.IGNORABLE if ignorable is None else ignorable
    base = tier_bases(cands)
    best = {}
    for c in cands:
        rej = json.loads(c["rejections"]) if isinstance(c["rejections"], str) else (c["rejections"] or [])
        if c.get("is_pack") or not eligible(rej, ignorable) or not c.get("indexer"):
            continue  # packs / multi-episode releases are not compared against single episodes
        rank = (tier_of(c, base), c["cf_score"] or 0)
        if c["indexer"] not in best or rank > best[c["indexer"]]["rank"]:
            best[c["indexer"]] = {"rank": rank, "title": c["title"], "quality": c["quality"], "cf": rank[1]}
    if not best:
        return None
    order = sorted(best.items(), key=lambda kv: kv[1]["rank"], reverse=True)
    top_rank = order[0][1]["rank"]
    top = [ix for ix, b in order if b["rank"] == top_rank]
    others = [b for ix, b in order if b["rank"] != top_rank]
    gap, qgap, next_quality = None, False, None
    if len(top) == 1 and others:
        nxt = others[0]["rank"]
        if nxt[0] == top_rank[0]:
            gap = top_rank[1] - nxt[1]
        else:
            qgap, next_quality = True, others[0]["quality"]
    return {"best": dict(order), "present": [ix for ix, _ in order], "top": top,
            "decisive": len(top) == 1, "sole_source": len(best) == 1, "gap_cf": gap, "quality_gap": qgap, "next_quality": next_quality}

def _cands(probe_id):
    return db.rows("SELECT * FROM candidates WHERE probe_id=?", (probe_id,))

def select_grabs(days, source="all", instance="all", excluded=False):
    """The grabs behind every statistic. Grabs the owner excluded are left out (excluded=True returns only those)."""
    since = store.iso(store.now() - timedelta(days=days))
    q, args = "SELECT * FROM grabs WHERE grabbed_at>=? AND excluded=%d" % (1 if excluded else 0), [since]
    if source in ("radarr", "sonarr"):
        q, args = q + " AND source=?", args + [source]
    if instance != "all":
        slots = [r["slot"] for r in db.rows("SELECT slot FROM instances WHERE name=?", (instance,))]
        if not slots:
            return []
        q, args = q + " AND instance IN (%s)" % ",".join("?" * len(slots)), args + slots
    return db.rows(q + " ORDER BY grabbed_at", args)

CREDITS = ("decisive_early", "decisive_final", "top_final", "seen_final")

def build_report(days, source="all", instance="all", collect=None):
    """collect: optional dict that is filled with {(column, indexer): [grab ids]} for the check-based columns, so the
    Grabs page can list exactly the grabs behind a number."""
    def credit(col, ix, gid):
        S[ix][col] += 1
        if collect is not None:
            collect.setdefault((col, ix), []).append(gid)
    grabs = select_grabs(days, source, instance)
    early_label, final_label = cfg.OFFSETS[0][0], cfg.OFFSETS[-1][0]
    S = defaultdict(lambda: defaultdict(int))
    gaps = defaultdict(list)
    n_early = n_final = 0
    n_checked, first_check, n_failed_excl = 0, None, 0
    for g in grabs:
        s = S[g["indexer"] or "(unknown)"]
        s["grabs"] += 1
        s["packs"] += g["kind"] == "pack"
        s[g["outcome"]] += 1
        had_check = False
        if g["outcome"] == "failed":
            # A failed download produced no file; its retry (a new grab) stands for the episode. Failed grabs stay in the
            # history columns (Grabs, Failed, Import rate) but earn no decisive / top-ranked credit.
            n_failed_excl += bool(db.row("SELECT 1 FROM probes WHERE grab_id=? AND status='done'", (g["id"],)))
            continue
        for p in db.rows("SELECT id,label,ran_at FROM probes WHERE grab_id=? AND status='done'", (g["id"],)):
            if p["label"] not in (early_label, final_label):
                continue
            had_check = True
            if p["ran_at"] and (first_check is None or p["ran_at"] < first_check):
                first_check = p["ran_at"]
            a = analyze(_cands(p["id"]))
            if not a:
                continue
            if p["label"] == early_label:
                n_early += 1
                if a["decisive"]:
                    credit("decisive_early", a["top"][0], g["id"])
            if p["label"] == final_label:
                n_final += 1
                for ix in a["present"]:
                    credit("seen_final", ix, g["id"])
                for ix in a["top"]:
                    credit("top_final", ix, g["id"])
                if a["decisive"]:
                    credit("decisive_final", a["top"][0], g["id"])
                    if a["gap_cf"] is not None:
                        gaps[a["top"][0]].append(a["gap_cf"])
                    if a["quality_gap"]:
                        S[a["top"][0]]["quality_wins"] += 1
        n_checked += had_check
    out = []
    for ix, s in S.items():
        for k in ("grabs", "packs", "imported", "failed", "pending", "decisive_early", "decisive_final",
                  "top_final", "seen_final", "quality_wins"):
            s[k]                                  # defaultdict: touching the key creates it as 0
        done = s["imported"] + s["failed"]
        if n_final < cfg.MIN_SAMPLE:
            verdict = "Not enough data"
        elif s["seen_final"] == 0:
            verdict = "No check data"      # never appeared in a final check (removed? returns nothing?)
        elif s["decisive_final"] == 0:
            verdict = "Drop candidate"
        elif s["decisive_final"] < cfg.MIN_DECISIVE:
            verdict = "Marginal"           # decisive, but fewer times than the owner asks for a Keep
        else:
            verdict = "Keep"
        out.append({"indexer": ix, **s, "import_rate": (s["imported"] / done * 100) if done else None,
                    "avg_gap": (sum(gaps[ix]) / len(gaps[ix])) if gaps[ix] else None, "verdict": verdict})
    out.sort(key=lambda r: (-r.get("decisive_final", 0), -r.get("top_final", 0), -r.get("grabs", 0)))
    return {"days": days, "source": source, "instance": instance, "n_early": n_early, "n_final": n_final, "early_label": early_label,
            "single": early_label == final_label, "final_label": final_label, "min_sample": cfg.MIN_SAMPLE,
            "min_decisive": cfg.MIN_DECISIVE, "indexers": out,
            "n_grabs": len(grabs), "n_checked": n_checked, "first_check": first_check,
            "n_failed_excluded": n_failed_excl, "n_excluded": len(select_grabs(days, source, instance, excluded=True))}


def credited_ids(days, source, instance, column, indexer):
    """The ids of the grabs behind one count on the Indexers page (column is one of CREDITS)."""
    got = {}
    build_report(days, source, instance, collect=got)
    return got.get((column, indexer), [])

# ---------------------------------------------------------------------------------------------------------------------
# Joint redundancy: what would be lost by dropping SEVERAL indexers together?
# Uses the final (last-offset) check of each grab. A check is a map {indexer: best eligible rank (quality, cf score)}.
# Dropping a set loses a grab's best release when no remaining indexer offers a release of the same rank.
# ---------------------------------------------------------------------------------------------------------------------
def _final_checks(days, source, instance):
    final = cfg.OFFSETS[-1][0]
    checks = []
    for g in select_grabs(days, source, instance):
        if g["outcome"] == "failed":
            continue                      # failed downloads earn no credit; the retry stands for the episode
        p = db.row("SELECT id FROM probes WHERE grab_id=? AND label=? AND status='done'", (g["id"], final))
        if not p:
            continue
        a = analyze(_cands(p["id"]))
        if a:
            checks.append({ix: b["rank"] for ix, b in a["best"].items()})
    return checks

def cost_of_dropping(checks, removed):
    removed = set(removed)
    affected = lost = qdrop = 0
    pts = []
    for ranks in checks:
        top = max(ranks.values())
        left = [r for ix, r in ranks.items() if ix not in removed]
        if not left:
            affected += 1
            lost += 1                     # nothing usable would be left at all
            continue
        new = max(left)
        if new < top:
            affected += 1
            if new[0] < top[0]:
                qdrop += 1                # best remaining release is in a lower quality tier
            else:
                pts.append(top[1] - new[1])   # same tier: custom format points lost
    return {"affected": affected, "lost": lost, "qdrop": qdrop, "pts_total": sum(pts),
            "avg_pts": (sum(pts) / len(pts)) if pts else None, "n_pts": len(pts)}

def explain_drop(checks, removed):
    """For the grabs that would lose their best release: which dropped indexers had offered it, and in how many of
    those grabs two or more dropped indexers offered the same top release (each alone would have been covered)."""
    removed = set(removed)
    holders, tied = {}, 0
    for ranks in checks:
        top = max(ranks.values())
        left = [r for ix, r in ranks.items() if ix not in removed]
        if left and max(left) >= top:
            continue
        who = [ix for ix, r in ranks.items() if r == top and ix in removed]
        tied += len(who) > 1
        for ix in who:
            holders[ix] = holders.get(ix, 0) + 1
    return {"holders": dict(sorted(holders.items(), key=lambda kv: (-kv[1], kv[0].lower()))), "tied": tied}

def affected_grabs(days, source, instance, drop):
    """The grabs that would have gotten a worse release if `drop` had been gone: each with the best release that was on
    offer at the final check and the best one that would have been left (or nothing). Worst losses first."""
    drop, rows = set(drop), []
    final = cfg.OFFSETS[-1][0]
    for g in select_grabs(days, source, instance):
        if g["outcome"] == "failed":
            continue                      # same rule as the numbers above: a failed grab earns no credit
        p = db.row("SELECT id FROM probes WHERE grab_id=? AND label=? AND status='done'", (g["id"], final))
        a = analyze(_cands(p["id"])) if p else None
        if not a:
            continue
        best = a["best"]
        top = max(b["rank"] for b in best.values())
        left = {ix: b for ix, b in best.items() if ix not in drop}
        new = max(b["rank"] for b in left.values()) if left else None
        if new is not None and new >= top:
            continue
        def pick(group, rank):
            ixs = sorted((ix for ix, b in group.items() if b["rank"] == rank), key=str.lower)
            b = group[ixs[0]]
            return {"title": b["title"], "quality": b["quality"], "score": b["cf"], "indexers": ixs}
        row = {"grab_id": g["id"], "grabbed_at": g["grabbed_at"], "media_title": g["media_title"], "instance": g["instance"],
               "best": pick(best, top), "instead": pick(left, new) if left else None}
        if new is None:
            row["kind"], key = "none", (0, 0, 0)
        elif new[0] < top[0]:
            row["kind"], key = "quality", (1, new[0] - top[0], new[1] - top[1])
        else:
            row["kind"], key = "score", (2, 0, new[1] - top[1])
        rows.append((key, g["grabbed_at"], row))
    rows.sort(key=lambda t: t[1], reverse=True)       # newest first within a severity
    rows.sort(key=lambda t: t[0])                      # then worst loss first (stable)
    return [r for _k, _t, r in rows]

def drop_order(checks, names, kept=()):
    """Backward elimination: repeatedly drop the indexer whose removal (on top of those already dropped) costs least.
    A good guide, not a proof; the last indexer is never dropped. `kept` are indexers that stay whatever happens (lifetime
    subscriptions): they are never dropped, but their results still cover the grabs, so every name in `names` may go."""
    removed, remaining, steps, prev = set(), sorted((n for n in names if n not in set(kept)), key=str.lower), [], 0
    floor = 0 if set(kept) & {ix for c in checks for ix in c} else 1
    while len(remaining) > floor:
        best = None
        for x in remaining:
            c = cost_of_dropping(checks, removed | {x})
            key = (c["affected"], c["lost"], c["qdrop"], c["pts_total"], x.lower())
            if best is None or key < best[0]:
                best = (key, x, c)
        _, x, c = best
        removed.add(x)
        remaining.remove(x)
        steps.append({"indexer": x, "kept": len(remaining), "added": c["affected"] - prev, **c})
        prev = c["affected"]
    return steps

def redundancy(days=90, source="all", instance="all", drop=(), kept=()):
    """kept: indexers that are never dropped (lifetime subscriptions, when pricing is on). They still cover grabs."""
    checks = _final_checks(days, source, instance)
    names = sorted({ix for c in checks for ix in c}, key=str.lower)
    kept = sorted(set(kept) & set(names), key=str.lower)
    grabbed = {g["indexer"] for g in select_grabs(days, source, instance) if g["indexer"]}
    out = {"days": days, "source": source, "instance": instance, "final_label": cfg.OFFSETS[-1][0], "n": len(checks),
           "min_sample": cfg.MIN_SAMPLE, "indexers": names, "no_data": sorted(grabbed - set(names), key=str.lower),
           "order": drop_order(checks, names, kept) if checks else [], "custom": None, "kept_always": kept}
    drop = [d for d in dict.fromkeys(drop) if d in names and d not in kept]
    safe = []
    for st in out["order"]:
        if st["affected"]:
            break
        safe.append(st["indexer"])        # every step so far cost nothing, so this whole set is safe together
    out["safe"] = sorted(safe, key=str.lower)
    out["n_failed_excluded"] = sum(
        1 for g in select_grabs(days, source, instance) if g["outcome"] == "failed" and db.row(
            "SELECT 1 FROM probes WHERE grab_id=? AND label=? AND status='done'", (g["id"], out["final_label"])))
    if drop and checks:
        out["custom"] = {"dropped": drop, "kept": [n for n in names if n not in drop],
                         **cost_of_dropping(checks, drop), **explain_drop(checks, drop),
                         "grabs": affected_grabs(days, source, instance, drop)}
    return out
