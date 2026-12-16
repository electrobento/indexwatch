# Using IndexWatch

A tour of the pages. For installation, see the [README](../README.md). Every setting is described in [Settings](settings.md).

## First start, login and where settings live

- **Password:** the first time you open the dashboard it asks you to choose one (at least 8 characters, no username). After that every page, the JSON endpoints and the exports need it. `/health` and the webhooks do not (webhooks use their own token). `/health` reports whether the database can be read, whether the background worker runs and when the last sync finished, and answers 503 when something has failed (Docker then marks the container unhealthy). It names no instances or indexers. After five wrong guesses in a row, logins are locked for 30 seconds, doubling each time up to 15 minutes.
- **Forgot it?** `docker exec -it indexwatch python -m app.reset_password` sets a new one and signs everyone out.
- **Settings live in the database**, edited on the Settings page, and take effect at once. A brand-new install starts with no instances and a random webhook token.


## The Indexers page (reading the dashboard)

Hover, tap or keyboard-focus any column heading for an explanation of it. On phones each indexer appears as a card.

The Apps, Client and Window choices are remembered in your browser and shared with the Redundancy page, so they stay as you picked them while you move around. The Window goes from 7 days to **All time**. When the filters differ from your default, two small icons appear next to them: **Save as default** makes them the filters both pages open with (in every browser), and **Reset** goes back to the default. The default is 90 days, all apps and all clients until you save your own.

- **Decisive (final):** this indexer alone offered the top-ranked release. Zero over many grabs suggests it's redundant.
- **Verdict:** Keep (decisive at least the "minimum decisive grabs" number of times, 1 by default), Marginal (decisive, but fewer times than that), Drop candidate (never decisive), No check data, or Not enough data (fewer final checks than the minimum).
- **Decisive (early) but not final:** the indexer was fast, not unique. Other indexers caught up.
- **Top-ranked:** offered the best release, possibly sharing it with others.
- **Avg score lead:** how many custom format points it beat the next-best indexer by when decisive.
- **Two time spans:** Grabs, Packs, Imported, Failed and Import rate cover every grab in the window, including history read when the app was set up. The check-based columns (Decisive, Top-ranked, Offered results, Avg score lead) only exist for grabs made while IndexWatch was running, because old search results can't be re-run.
- **Grab page:** the top shows the result of every check (5m, 24h) in one place; the full result tables follow.
- **Click a number** (Grabs, Imported, Failed, Decisive, Top-ranked, Offered results) to see exactly the grabs behind it, in the same window and filters. A decisive grab is credited to the indexer that was the only source of the best release, which can differ from the one the grab actually came from; the Indexer column shows where it came from.
- Verdicts are a prompt to look, not a command. Check the Grabs pages before dropping anything.


## Instances (Radarr and Sonarr, one or many)

The **Instances** page lists every Radarr and Sonarr IndexWatch watches. For each one you can:

- **Add:** choose Radarr or Sonarr, give it a name (any text, just a label), its address (`http://host:7878`) and API key. *Test connection* asks the instance who it is and shows its version; it also catches a Sonarr address entered as Radarr, a rejected key, or a wrong port. Saving requires a passing test (with a *Save anyway* button if you know better). The instance starts working at once and its recent history is read straight away (90 days by default; the setup guide asks, and it is under Settings, Syncing).
- **Edit:** change the name, address or key (leave the key blank to keep it). History stays attached.
- **Disable / enable:** a disabled instance stops syncing and checking, and nothing is lost. Checks that fell due while it was off are skipped when it comes back, because running them hours late would record them wrongly as "5m" checks.
- **Remove:** forgets the address and key. The history and the name stay in your data and exports. Adding the same Radarr again creates a new instance.
- **Sync now:** reads that instance's history and indexer list right away instead of at the next scheduled sync (**Sync all** at the top does every instance). It costs your indexers no API calls.
- **Webhook address:** shown for each instance with a *Copy* button. It is built from the address saved in **Settings, Webhooks** (blank means the address from your browser). If Radarr/Sonarr reach IndexWatch differently from your browser (usually `http://indexwatch:8080` on a shared Docker network), set that address there.

In Radarr/Sonarr add the webhook under Settings, Connect, +, Webhook, method POST, trigger **On Grab** only, and use Test to confirm. Without the webhook, grabs are found by polling history every sync interval, which still works but can miss the early check.

Single-episode Sonarr grabs get the same re-search and comparison as movies. **Season packs and multi-episode releases are recorded** (outcome and import rate, shown under *Packs*) **but not compared**, and pack results in the search are excluded when comparing single episodes.

Each instance has an **ID** (`radarr`, `radarr2`, `sonarr`, ...), its permanent identity, and a **name**, which is only a label.

- **History and webhook addresses belong to the ID.** Renaming changes only the label: nothing is re-imported or split.
- **IDs are never reused,** not even after a removal, so old history can never be attributed to a different client.
- **Client filter.** Instances that share a name are grouped, so naming a client's Radarr and Sonarr the same lets the dropdown show both together.
- The older webhook form `/webhook/radarr/NAME` still works (it matches the ID or the name).

Per-indexer numbers pool all instances by default; use the dropdowns to filter by app or client. Indexer names must match across instances to pool, which they do when the same Prowlarr or NZBHydra feeds all of them.

**Merging indexers.** IndexWatch identifies an indexer by its name. If you rename one, or the same indexer appears under two names, open **Merge two indexers** (the note under the table on the Indexers page): pick the old and the new name, check the numbers on the next screen and confirm, and everything recorded under the old name moves to the new one (a merge can't be undone automatically, and **Stop mapping** only affects what arrives later). IndexWatch also remembers the id Radarr and Sonarr give each indexer. When an id comes back under a new name, the Indexers page offers a prefilled merge. It is only a suggestion, never an automatic merge, because ids can be reused (for example after restoring a backup or reinstalling) and two different indexers must not be combined by accident. NZBHydra2 gives a renamed indexer a new id, so a rename there is always a manual merge.

**Removed and disabled indexers.** IndexWatch reads each instance's indexer list. An indexer that is no longer in Radarr/Sonarr (deleted, or disabled in NZBHydra2, which removes it) is **Removed**. One that is still listed but has interactive search switched off, which is what Prowlarr does when you disable an indexer, is **Disabled**. Neither gets new check results. After three days like that, the Indexers page hides the row and says how many are hidden, with a link to show them (shown rows carry the badge instead of a verdict). The wait means a short outage hides nothing, and an indexer that comes back, or is added again under the same name, reappears with its history at once. If you removed or disabled one on purpose, **Confirm removal** next to its badge skips the wait: the row hides and the checks waiting on it settle at once (nothing is deleted, and **Undo confirm** in the hidden list reverses it; if it comes back it is tracked again by itself). Their grabs stay in the totals and on the Redundancy page. Nothing is judged until every enabled instance's list has been read, or when no name in the history matches a name in the lists.


## Grabs page

Every grab IndexWatch has recorded, newest first, in pages of 50 (or 100 / 250). Search by title, release name or indexer (every word must match); open **Filters** for outcome, indexer, instance and date range (days follow your timezone setting); sort by any column heading, or with the Sort by / Order boxes on a phone. Everything is in the page address, so a filtered view can be bookmarked. To keep views inside IndexWatch, use the bookmark icon next to the page title: save the filters on screen under a name, pick a saved view to apply it, and rename or delete views from the same menu. "Entire history" means what IndexWatch has stored: an instance's older history is only read back as far as the "days of history" setting when it was added.

**Outcomes.** A grab is **Pending** until Radarr/Sonarr report what happened to the download: **Imported**, **Failed** or **Ignored**. A download you remove from the Radarr/Sonarr queue without blocklisting it leaves no trace in their history, so IndexWatch also reads the queue at every sync: a grab more than an hour old whose download is no longer in the queue, and that has no other outcome, becomes **Removed**. Its checks still count, because they measure what the indexers offered. If the download reappears in the queue it goes back to Pending, and an import or failure reported later always wins. (Removing with a blocklist is reported by Radarr/Sonarr as Failed.)

**Excluding a grab.** If something went wrong at the time of a grab, for example an indexer was unreachable during a check so the search came back incomplete, open the grab and choose **Exclude from statistics**. An excluded grab stays in the Grabs list (tagged, and filterable under Filters, Statistics) but is left out of every count, the Redundancy page and exports. Nothing is deleted, and **Include in statistics again** on the same page undoes it. The Indexers page says how many grabs are excluded and links to them. When the indexer a grab came from returned nothing at a check, the grab page says so in a note, as a hint that the search may have failed. The check still counts unless you exclude the grab, because IndexWatch cannot tell an unreachable indexer from one that removed the release.

**Grab page.** Shows the release, the indexer it came from, its score, the quality profile it was grabbed under (recorded for grabs from 0.8.0 on) and the custom formats it matched in Radarr/Sonarr (from 0.8.2 on). Each result in a check also shows the custom formats it matched. Formats are shown on this page only, not in the Grabs list or exports. In each check the Top-ranked results come first, with a trophy on a decisive one, then the first 5 other results, with **Show all** for the rest.

**Run check again.** If a final check looks wrong (say, a network problem made most indexers fail), the grab's page can run it again: the circular-arrow button next to the check in the Check summary at the top (hover it for a reminder of what it does), after a confirmation. The new results replace the old ones, which are kept if the new search fails. The early check can also be run again, but only within 15 minutes of its time (its button disappears after that), because a later search would show who caught up rather than who was fast. Checks are also held for 2 minutes after the computer wakes from sleep, and an early check that is more than 15 minutes late is skipped.

**Incomplete checks.** Right before every check IndexWatch reads the instance's indexer list and health messages (no indexer API calls) and stores the list with the check. NZBHydra2 removes an indexer from Radarr/Sonarr when it disables it, also after errors, and Prowlarr switches its search off, so at first an outage looks like a deliberate change. If an indexer that was missing or switched off at a check is active again within 3 days, the check is flagged **incomplete**; until then it is **waiting to settle**, and if the indexer stays away nothing is flagged. An indexer Radarr/Sonarr report as unavailable because of failures flags the check at once, unless it returned results in that check. Nothing is excluded for you: the grab page explains the flag, Filters, **Checks** lists flagged or waiting grabs (and, separately, grabs with a check still to run), and **Exclude flagged checks** on the flagged list excludes them all (each can be included again on its own page). If you have looked at an incomplete check and it is fine as it is, choose **Mark as reviewed** on the grab page: it keeps counting, its chip turns grey, it moves to the **Incomplete, reviewed** filter, and Exclude flagged checks leaves it alone. **Undo reviewed** flags it again; running the check again clears the mark.


## Joint redundancy

The **Redundancy** page answers "what would I lose if I dropped these indexers *together*?". The Indexers page judges each indexer alone, so two indexers that always offer the same release both look unnecessary, yet dropping both loses it.

Tick the indexers you are thinking of **dropping** and click *Show what I would lose*. The result is in plain language: how many grabs would still have had their best release, how many would get a worse one (and how much worse), which dropped indexers had offered the lost releases, and whether the loss comes from ties among the dropped ones (each alone covered, the combination not). A line above the picker lists a set that can be dropped together with no measured loss.

It uses each grab's final check and the same filters as the dashboard (apps, client, window), which are remembered between the two pages. Season packs and failed downloads are not included: a failed grab earns no credit, and the retry (a new grab) stands for the episode. Failed grabs stay in the Grabs, Failed and Import rate columns, and in the export with their outcome. Below the summary, **the grabs that would have gotten a worse release are listed** with the best release that was offered and the one you would get instead, each with its quality and score, worst losses first. A JSON version is at `/api/redundancy.json` (it includes the list without titles or release names, like the exports) (repeat `drop=NAME` for each indexer). As with the verdicts, treat small samples (under the minimum-checks setting) as rough.


## Exporting data for analysis

**Export** in the menu downloads `grabs.csv`, `candidates.csv`, `indexers.csv`, a plain-language `dictionary.txt`, or everything as one `.zip`. The same app, client and window filters apply. By default nothing that says what was downloaded is exported: no movie or show names, release names, filenames, GUIDs, download ids or Radarr/Sonarr ids. Rows use an anonymous `grab_id`. Releases offered by several indexers are linked by a salted one-way `release_key`, and raw rejection text is reduced to categories. If you want names (for your own analysis), tick **Include show/movie and release names** on the Export page: that download then also has the show or movie title, the release names and the full rejection text. The box is never remembered, so every download is anonymous unless you tick it, and the files are named `...-with-names-...` so you can tell them apart. GUIDs, download ids and Radarr/Sonarr ids are never exported. Instance names are exported as you named them, so use neutral names if client identity matters. API keys are never exported. Give an AI the `.zip` (or the CSVs plus `dictionary.txt`) for a second opinion.


## Look and feel

The pages use a calm "ledger" style with a light and a dark theme. IndexWatch follows your browser or system setting; the moon/sun button in the top bar switches it, and the choice is remembered in that browser. Everything is self-contained: the fonts and icons are bundled and no page loads anything from the internet.
