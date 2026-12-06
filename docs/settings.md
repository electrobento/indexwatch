# Settings

Settings live in the database and are edited on the Settings page. They take effect at once, with no restart.


The list on the left switches between sections (Checks, Syncing, Display, Updates, Rejections to ignore, Webhooks, Webhook token, Pricing, Experimental, Restore defaults); **All settings** at the bottom shows them all on one page. Each section has its own Save button and saves independently.

| Setting | Default | Meaning |
|---|---|---|
| Early check | `5m` | Optional. When to search the first time after a grab (m/h/d), to see how fast each indexer is. Leave empty to skip it. |
| Final check | `24h` | The second search, and the one the verdicts use. Must be longer than the early check. Only new grabs use new times: a grab keeps the checks it was created with. |
| Minimum checks | `30` | Final checks needed before verdicts show |
| Minimum decisive grabs for Keep | `1` | Decisive grabs an indexer needs to be marked Keep. Fewer (but at least one) is **Marginal**; none is still Drop candidate. With 1 there is no Marginal. |
| Sync interval | `5` min | How often Radarr/Sonarr history is read |
| Backfill days | `90` | History read when an instance is first added |
| Timezone | `UTC` | Times on the pages and in the log (the database always stays UTC) |
| Time format | 24-hour | 24-hour (20:50) or 12-hour (8:50 PM) on the pages. Exports and the log always use 24-hour time. |
| Start page | Indexers | The page that opens at IndexWatch's address: Indexers, Grabs or Redundancy |
| Update notice | on | About once a day, asks GitHub whether a newer version exists and shows a notice at the top of every page. Off means IndexWatch makes no internet connections at all. |
| Rejections to ignore | library-state phrases | Rejections that only describe your library (already in the queue, file already on disk) and don't disqualify a result. Leave these alone unless you understand the impact. |
| Address for webhooks | browser address | Used to build the webhook addresses on the Instances page |
| Webhook token | random | Sent with every webhook; can be regenerated (then update the webhook in each Radarr/Sonarr) |
| Pricing | off | Cost per decisive grab (see below) |
| Experimental, Check limits | none | Per indexer: the most checks a day it may be searched by. Each check searches every active indexer of its instance. A check that would go over is skipped, and the grab page says so. Searches Radarr/Sonarr make on their own are not counted. |

*Restore defaults* resets the check times, minimum checks, minimum decisive grabs, sync interval, backfill days and rejections to ignore, and leaves everything else alone.

## Pricing

Off by default, and while it is off nothing about pricing shows anywhere. For each indexer enter the total you paid and how many months it covers (any number: add sale extensions together, so $12 for 12 months plus $8 for 6 more is $20 for 18 months), or tick **Lifetime**, plus an optional end date (YYYY-MM-DD). The Indexers page then has a **Cost per decisive** column: the price spread over the selected window, divided by that indexer's decisive grabs (an end date within 30 days is shown under it). Lifetime indexers get an ∞ next to their name and an ∞ in that column, and the Redundancy page always keeps them: they still cover grabs, but are never offered for dropping. Turning pricing off keeps what you entered, and merging two indexers carries the price to the surviving name. Exports do not include prices.
