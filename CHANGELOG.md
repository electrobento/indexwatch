# Changelog

All notable changes are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/), and versions follow [Semantic Versioning](https://semver.org/).

## [0.8.3] - 2026-12-16

### Added
- **Save as default and Reset on the Indexers and Redundancy pages.** When the Apps, Client or Window filters differ from your default, two small icons appear next to them: **Save as default** makes the current filters the ones both pages open with (in every browser), and **Reset** goes back to the default. Hover or tap an icon to see what it does. Until you save one, the default is 90 days, all apps and all clients, as before. On the Redundancy page Reset keeps the indexers you ticked. ([#26](https://github.com/electrobento/indexwatch/issues/26))
- **Saved views on the Grabs page.** A small bookmark icon next to the page title opens your saved views. Save the filters on screen under a name, pick a view to apply it, and rename or delete views from the same menu. A view stores the search, filters and sort order, not the page number. The icon only shows once you have saved a view or have filters to save. ([#25](https://github.com/electrobento/indexwatch/issues/25))
- **"Check still to run" filter.** Filters, **Checks** on the Grabs page can list the grabs that still have a check waiting to run. ([#25](https://github.com/electrobento/indexwatch/issues/25))
- **All time** at the end of the Window menu on the Indexers and Redundancy pages, like on the Export page. With pricing on, the Cost column then spreads the price over the time since the first grab in view, not over ten years.

### Changed
- **Richer demo.** Pricing is on, with an invented price for each indexer (one Lifetime, one ending soon), so the Cost column and the Pricing tab show what they do. The sample history now goes back about 14 months, so the longer windows and All time tell a different story from the last 90 days. A few grabs were removed from the queue by hand, two are excluded from the statistics, and the Grabs page has three saved views.

## [0.8.2] - 2026-12-06

### Added
- **Custom formats on the grab page.** A grab's page shows the Radarr/Sonarr custom formats the grabbed release matched, next to its score, and each result in a check shows the formats it matched. They are shown on the grab page only: not in the Grabs list, and not in exports. Recorded for grabs and checks from this version on; older ones show none.

- **Mark an incomplete check as reviewed.** On the grab page, an incomplete check has a **Mark as reviewed** button for when you have looked at it and it is fine as it is. It keeps counting, as before. In the Grabs list its chip turns grey ("incomplete, reviewed"), the **Flagged incomplete** filter no longer lists it (the new **Incomplete, reviewed** option does), and **Exclude flagged checks** leaves it alone. **Undo reviewed** flags it again, and running the check again clears the mark. ([#24](https://github.com/electrobento/indexwatch/issues/24))
- **Run again for the early check.** Like the final check, the early check can now be run again from the Check summary, but only within 15 minutes of its time. After that a new search would show who caught up, not who was fast, so the button goes away.

### Changed
- **The Indexers and Redundancy pages remember your filters.** The Apps, Client and Window you picked last stay picked as you move around, and the two pages share them. They are remembered per browser. Until you pick something, the window is 90 days as before.
- **Two Drop candidates in the demo**, and they sometimes offer a release no other indexer has, so dropping both together on the Redundancy page shows a real loss.
- **The demo no longer shows "returned nothing" notes.** When another indexer wins at the final check, it now does so with a better release, and the indexer that won the early check still offers its own.
- **README screenshots** are one per row at full width, each with its caption in a box. The new grab page screenshot shows an early win by one indexer and a better release from another at the final check. The phone screenshot is gone.
- **CONTRIBUTING:** integrations with other apps on your own network are welcome; anything that needs the internet needs a very good reason.

## [0.8.1] - 2026-12-06

### Changed
- **Pricing has its own Settings tab.** It is no longer experimental: Settings, **Pricing**. It works as before and is still off until you turn it on. Experimental now holds only Check limits.
- **One Run again button on the grab page.** The final check's Run again button in the Check summary is now an icon (hover it for what it does), so the rows of the summary line up again. The second button under the check itself is gone.
- The trophy on a decisive result is smaller, to match the Top tag next to it.
- The demo banner says that some features are hidden in the demo.
- The note about hidden indexers on the Indexers page is clearer: "1 indexer that is removed or disabled in Radarr/Sonarr is hidden from this table. Its grab counts are still included in the column headings."
- **Shorter README.** The front page now covers what IndexWatch does, what you need and how to install it. The details moved to the `docs` folder: `guide.md`, `settings.md` and `security-and-backups.md`.

### Fixed
- **A download removed from the queue stayed Pending forever.** Radarr/Sonarr record nothing in their history when you remove a download from the queue without blocklisting it. IndexWatch now also reads the queue at each sync: a grab more than an hour old whose download has left the queue, with no other outcome, shows as **Removed** (also a filter on the Grabs page and an outcome in the export). Its checks still count. If the download comes back to the queue it is Pending again, and an import or failure reported later wins. ([#23](https://github.com/electrobento/indexwatch/issues/23))

## [0.8.0] - 2026-12-05

### Added
- **Start page** (Settings, Display). Choose whether IndexWatch opens on Indexers (the default, as before), Grabs or Redundancy. The Indexers page is now also at `/indexers`, and links with filters still open it. ([#20](https://github.com/electrobento/indexwatch/issues/20))
- **12-hour time** (Settings, Display). Times on the pages can show as 8:50 PM instead of 20:50. The default is 24-hour, as before. Exports and the log always use 24-hour time.
- **Quality profile on the grab page.** The grab page shows which Radarr/Sonarr quality profile the grab was made under, next to the score. It is recorded from history sync for grabs made from this version on; older grabs show none, because Radarr/Sonarr can only say which profile is set today. ([#22](https://github.com/electrobento/indexwatch/issues/22))
- **Confirm removal** (Indexers page). An indexer you removed or disabled on purpose no longer has to wait out the 3-day grace period: **Confirm removal** next to its Removed or Disabled badge hides the row at once, settles the checks that were waiting on it, and new checks stop listing it as missing. Checks already flagged incomplete stay flagged. Nothing is deleted: its grabs, check results and history stay, and exports and the Redundancy page are unchanged. **Undo confirm** in the list of hidden indexers puts it back, and if the indexer comes back in Radarr/Sonarr it is tracked again by itself, without flagging the checks it was away from.
- **Sync now** (Instances page). Each instance has a **Sync now** button and the page has **Sync all**, to read history and the indexer list right away instead of at the next scheduled sync. A sync costs your indexers no API calls.
- **Run again from the Check summary.** The final check's row in the Check summary at the top of a grab's page has its own Run again button, and both buttons now ask for confirmation first. ([#17](https://github.com/electrobento/indexwatch/issues/17))

### Changed
- **Grab page results are easier to read.** In each check, the Top-ranked results come first and always show, and a decisive result also gets a trophy next to its Top tag. Below them, the first 5 other results show, with **Show all** for the rest.

### Fixed
- **A retry from another indexer was lost.** When a download failed and Sonarr/Radarr then grabbed the same release from another indexer within 15 minutes, IndexWatch merged the second grab into the failed one, so the successful grab and its import never showed. Grabs are now matched by name only when one of them has no download id. A retry that the next sync still sees (within its lookback) is picked up after the update.
- **Indexers that answered were flagged as failing.** An incomplete check could name an indexer as "unavailable because of failures" even though it returned results in that same check, because Radarr/Sonarr's health message can lag behind. An indexer that returned results is no longer counted as failing, and the upgrade clears those marks from earlier checks. ([#18](https://github.com/electrobento/indexwatch/issues/18))
- The note under a check that was run again now says "Ran again on" instead of "Run again on". ([#19](https://github.com/electrobento/indexwatch/issues/19))

## [0.7.0] - 2026-12-03

### Added
- **Incomplete checks are flagged.** Right before every check, IndexWatch now reads the instance's indexer list (and its health messages) and stores it with the check. This costs no indexer API calls. NZBHydra2 removes an indexer from Radarr/Sonarr when it disables it, also after errors, and Prowlarr switches its search off, so an outage looks like a deliberate change at first. The difference is that the indexer comes back: if an indexer that was missing or switched off at a check is active again within 3 days, that check is flagged **incomplete**. Until then it is **waiting to settle**. An indexer that Radarr/Sonarr themselves report as unavailable because of failures flags the check straight away. Nothing is excluded automatically: the grab page shows the flag and which indexer it was, the Grabs page has a **Checks** filter (Flagged incomplete, Waiting to settle), and **Exclude flagged checks** excludes all flagged grabs in one go.
- **Run check again.** A grab's page has this button on its final check, for a check that went wrong (for example a network problem). It searches again and replaces that check's results, and the page says when it was run again. If the new search fails, the earlier results stay. The early check cannot be rerun, because a later search cannot show what was on offer just after the grab. ([#15](https://github.com/electrobento/indexwatch/issues/15))
- **Checks wait after sleep.** When the computer wakes from sleep, or a paused VM resumes, checks are held for 2 minutes so the network and indexers can recover.
- A failure that the search itself runs into now flags the check too: Radarr/Sonarr's health messages are read before and after each search, including "All indexers are unavailable".
- **Experimental: check limits.** Settings, **Experimental**, Check limits sets how many checks a day each indexer may be searched by (default: no limit), and shows how many it had in the last 24 hours. Each check searches every active indexer of its instance, so it counts against each of them. A check that would take an indexer over its limit is skipped, and the grab page says why.
- **Minimum decisive grabs for Keep** (Settings, Checks). The default, 1, is the rule so far, so nothing changes on upgrade. Raise it (for example to 3) and an indexer that was decisive fewer times is marked **Marginal** instead of Keep. One that was never decisive is still a Drop candidate.
- **Experimental: cost per decisive grab** (Settings, **Experimental**, Pricing; off by default). Enter what you paid for each indexer and how many months that covers (any number; add sale extensions together), or tick Lifetime, plus an optional end date (YYYY-MM-DD). The Indexers page then shows a **Cost per decisive** column: the price spread over the selected window, divided by that indexer's decisive grabs. Lifetime indexers show ∞ in that column and next to their name, and the Redundancy page always keeps them: they still cover grabs, but are never offered for dropping. When it is off, nothing about pricing shows anywhere, and turning it off keeps what you entered. Merging two indexers carries the price over. Exports do not include prices.
- **`/health` says more.** It now reports whether the database can be read, whether the background worker is running, and when the last history sync finished, and answers 503 when the database or the worker has failed, so Docker marks the container unhealthy.
- An early check that could not run within 15 minutes of its time (sleep, IndexWatch stopped) is now skipped instead of running late under the early label.
- The explanation under the "Indexer value" heading moved below the table, into "About these numbers".
- Local builds now show the version they are built from, for example "0.7.0 (dev build)", at the bottom of every page.

## [0.6.1] - 2026-12-02

### Added
- **Removed and disabled indexers are hidden on the Indexers page.** An indexer that is no longer in Radarr/Sonarr (deleted, or disabled in NZBHydra2) is marked **Removed**, and one that is still listed with interactive search switched off (what Prowlarr does when you disable an indexer) is marked **Disabled**. After three days like that, the row is hidden, with a line under the table saying how many are hidden and a link to show them. An indexer that comes back reappears with its history. Their grabs still count in the totals.
- The grab page note about an indexer that returned nothing at a check now says when that indexer is currently removed or disabled.

### Fixed
- **Failed downloads are no longer searched for.** A failed grab earns no credit in any check-based number (its retry stands for the episode), but its remaining checks still ran and used up your indexers' API calls. Checks that have not run yet are now skipped once the history shows the download failed, and the grab page says so. The early check usually still runs, because the failure often arrives after it. If a grab stops being failed, its checks go back to waiting.
- **Deleted indexers are no longer offered on the Merge page.** IndexWatch remembered every indexer id it had seen and never forgot one, so an indexer you had deleted still appeared as a target. It now drops indexers that leave the list. An indexer with history is still offered, because its history is real.

## [0.6.0] - 2026-12-02

### Added
- **Merge two indexers.** When one indexer shows up under two names, for example after you renamed it in Radarr, Sonarr, Prowlarr or NZBHydra2, open **Merge two indexers** (a note under the table on the Indexers page), pick the old and the new name, and confirm on the next screen. Everything recorded under the old name moves to the new one, so its history is one row, and anything still reported under the old name is recorded under the new one from then on. The merge page lists merged names, and **Stop mapping** ends a mapping (it does not split what was already merged).
- **Rename hints.** IndexWatch now remembers each indexer's id and name in Radarr and Sonarr. If an id comes back under a different name, the Indexers page shows a note with a link to a prefilled merge (straight to the confirm screen), and a **Not a rename** button. A hint never changes any data by itself: ids are not guaranteed to be unique forever (restoring a backup or reinstalling can reuse them), so the merge is always your decision.

### Changed
- **Settings, Checks:** the single box of check times is now two fields, **Early check** (optional, default 5m) and **Final check** (default 24h). Only those two ever fed the verdicts; the middle times of a longer list just cost your indexers extra searches. Leave the early check empty to search once. The stored setting and `PROBE_OFFSETS` are unchanged, so existing installs keep working. If you saved more than two times, the page shows them and says that saving keeps only the first and the last. Grabs already made keep all their checks.

## [0.5.0] - 2026-12-01

### Added
- **Exclude a grab from the statistics.** On a grab's page, **Exclude from statistics** leaves that grab out of every count, the Redundancy page and exports (nothing is deleted, and **Include in statistics again** undoes it). The Grabs list tags excluded grabs and has a Statistics filter; the Indexers page says how many are excluded. Use it when a check went wrong, for example an indexer was unreachable during the search.
- **A note when a grab's own indexer returned nothing at a check**, since that can mean the search was incomplete. It is only a note: the check still counts, because a removed release looks the same as an unreachable indexer.
- A favicon that matches the logo, plus a touch icon for phones.
- The setup guide and the README point to the TRaSH Guides for quality profiles and custom formats.

### Fixed
- **Changing the check times no longer adds checks to existing grabs.** Every sync re-scheduled checks for grabs it already knew, so a grab that was only minutes old when you changed the times picked up an extra check. A grab now keeps the checks it was created with, and only new grabs use the new times, as the Settings page says.

## [0.4.0] - 2026-11-30

### Added
- **Update notice.** About once a day IndexWatch checks GitHub for the latest release and, when yours is older, shows a notice at the top of every page with a link to what's new and the update command. You can hide it for that version, and turn the check off under Settings, Updates (which also has a Check now button). The version is shown at the bottom of every page.
- **Exports with names, on request.** The Export page has a box, **Include show/movie and release names**, that adds the show or movie title, the release names and the full rejection text to that download. It is never remembered: every download is anonymous unless you tick it.
- README: how IndexWatch differs from the statistics in Prowlarr and NZBHydra2.
- Dependabot: weekly pull requests for Python packages, the Docker base image and GitHub Actions.

### Fixed
- **Grab page:** the **Top** badge now appears only on releases that count in the ranking. Releases that Radarr/Sonarr rejected for a real reason (for example a size limit) used to get it when their score matched, and now say **Not counted** with the reason (size limit, blocklisted, language, pack and so on). The verdicts themselves were already right.

## [0.3.1] - 2026-11-30

### Fixed
- **A PROPER or REPACK no longer outranks a release of the same quality.** Radarr and Sonarr add a small bump to the quality weight of a revision (for example 1301 to 1302), whatever the "propers and repacks" setting says. IndexWatch ranked on that weight first, so a PROPER with a custom format score of 5 could beat a release of the same quality scoring 1650 and be marked decisive. Releases with the same quality name are now one tier and the custom format score decides. Existing grabs are re-scored automatically, because verdicts are computed from the stored checks.
- When a grab's check says an indexer won on quality, it now names the two qualities (for example "Bluray-1080p Remux over WEBDL-1080p") instead of "ahead on quality tier".

## [0.3.0] - 2026-11-30

### Fixed
- **Test connection no longer wipes the API key.** In the setup guide and on the Instances page, the key you typed stays in the field after a test or an error (and the page is not cached).
- The Settings menu now has the **Setup guide** item that the README described.

### Added
- **Redundancy:** a paged list of the grabs that would have gotten a worse release, with the best release offered and the one you would get instead (quality and score), worst losses first. Also in `/api/redundancy.json`, without titles or release names, like the exports.
- **Indexers page:** the Grabs, Imported, Failed, Decisive, Top-ranked and Offered numbers are links to exactly the grabs behind them. The Grabs page shows which grabs it is listing and keeps that scope while you search, sort and page.
- **Setup guide:** asks how many days of history to read when you add the first instance.
- README: how the checks work (Radarr and Sonarr make the indexer API calls, not IndexWatch) and how that affects indexer API limits.

## [0.2.0] - 2026-11-29

### Added
- Demo mode (`DEMO_MODE=1`): invented sample data, read-only, no login, closed webhooks/setup/exports, no outside connections, and it refuses to start on a real database. Includes `docker-compose.demo.yml` and a hosting guide (Render free tier, Google Cloud Run) in `docs/DEMO.md`.

## [0.1.0] - 2026-11-29

First public release.

### Added
- Dashboard that rates each Usenet indexer from your Radarr and Sonarr grabs: decisive, top-ranked, import and failure rates, and a Keep / Drop candidate verdict.
- Re-search after each grab (default 5 minutes and 24 hours later) to record what every indexer offered.
- Joint redundancy page: what you would lose by dropping several indexers together.
- Grabs page with search, filters (outcome, indexer, instance, date range), sorting and pages.
- Any number of Radarr and Sonarr instances, added and tested in the browser.
- First-start setup guide: password, indexer setup check, connect, webhooks with a live check, timezone.
- Anonymised CSV and zip export for asking an AI or a friend for a second opinion.
- Light and dark themes, phone layout, bundled fonts and icons (no outside requests).
- Docker image for `amd64` and `arm64` on `ghcr.io`.

### Security
- A database that cannot be read at start (for example when the disk is full) is never renamed or replaced; IndexWatch stops with a clear error instead.
- Password sign-in with a growing lockout, and the webhook token is masked in logs.
- IndexWatch is for home networks only; do not expose it to the internet (see SECURITY.md).
