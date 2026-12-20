# Diagnostics — answering questions about the running engine

Indexed by **question**, not by subsystem. When something looks wrong, the entry here names the
instrument that answers it and how to read the answer — so an investigation reads a measurement
instead of reasoning from indirect evidence.

The other docs describe how the engine is *built*; this one describes how to *interrogate* it.
For raw SQL access and the corpus-side queries, see [database inspection](database_inspection.md).

Every instrument below is free (no API spend) and reads the store. None of them needs the engine
to be stopped.

---

## Is a feed slow, or is it dead?

```bash
python -m finiexragengine.cli.sources_cli --since 7d
```

The **latency** section keeps successful and failed polls apart on purpose — averaging them
together would drag `p99` to the timeout value and make a fast feed look like it is failing.

```
latency (last 7d) — successful polls; failures kept separate
----------------------------------------------------------------------------------------
source               polls     p50     p95     p99     max  fails   fail p50  why
----------------------------------------------------------------------------------------
cryptonews           14021    0.4s    1.1s    2.3s    9.8s      0          —
ecb_press            11455    0.5s    1.2s    1.8s    2.1s     16      10.0s  timeout
cryptoslate              5       —       —       —       —      5       0.1s  refused
----------------------------------------------------------------------------------------
```

Read the **`why`** column first — it is the answer:

- **`timeout`** — the failures burned the full deadline. The feed accepted the connection and then
  went quiet. A longer `timeout_seconds` might have worked; this is the feed to consider raising.
- **`refused`** — the failures returned in milliseconds. The feed said no (403, DNS, connection
  refused). A longer timeout would change nothing; the problem is the feed or the credential.
- **`⚠`** — `p99` sits within `diagnostics.timeout_warn_ratio` of the configured deadline. Nothing
  has failed yet, but there is no headroom left for a slow day.

Note what the two columns say together: `ecb_press` above has a **fast p99 (1.8s)** and failures
that sat at **10.0s**. Those are not the same feed being slow — that is a feed that is normally
quick and occasionally stops answering entirely. A raised timeout would only make the outage
longer, not fix it.

The deadline each feed is judged against is its own `timeout_seconds` if set, otherwise its set's
`fetch_timeout_seconds` (`configs/source_sets/*.json`).

## What did an outage actually cost?

The **poll gaps** section of the same command. A gap in a feed's poll series *is* an outage, and
it is measured against that feed's **own** cadence — so a feed polled every 40s and one polled
every 10 minutes are both judged by their own normal.

```
poll gaps (last 7d) — outages measured against each feed's own cadence
----------------------------------------------------------------------------------------
source             cadence   gaps    longest   polls missed
----------------------------------------------------------------------------------------
ecb_press              40s      1     23h58m           2014
----------------------------------------------------------------------------------------
```

`polls missed` is the price in the unit that matters. It is what turns *"quarantined for 24h after
3m42s of failure"* into a number you can weigh against `source_health.quarantine_hours`.

Because it reads gaps rather than quarantine records, it also catches a feed that stopped being
polled for reasons that have nothing to do with quarantine — a dead worker, a config change, a
raised poll floor.

## Was that quarantine proportionate? Did we do it to ourselves?

`sources_cli --history <source_id>` (ISSUE_84). The gaps section above says a feed was gone; this
says **why, for how long, on whose decision, and what it cost**.

```
quarantine history — ecb_press (30d, forex_news)
------------------------------------------------------------------------------------------------
started (UTC)        rung  cool-off  trigger                      ended (UTC)          outcome   missed
------------------------------------------------------------------------------------------------
2026-07-29 15:04:51   —    5m        ⚠ host 12/12                 2026-07-29 20:54:31  resumed    4310
                                     no quarantine, no rung advance
2026-08-15 05:04:04  1/3   1h        UNREACHABLE 10.0s            2026-08-15 06:04:07  probe ok      79
------------------------------------------------------------------------------------------------
2 events (1 quarantines, 1 host) · rung now 1/3, resets 2026-08-22 05:04 · escalations to max: 0
polls missed:  79 to policy · 4310 to the outage
```

The last line is the one to read first: **`to policy` is what our own reaction cost, `to the
outage` is what the world cost.** Before ISSUE_84 both were the same undifferentiated "the feed was
gone", which is precisely why a 3m42s wobble could cost a day of ingest for three weeks before
anyone noticed.

The other columns answer the follow-ups without a second query:

- **rung** — `1/3` is an hour, `3/3` is a day. A feed climbing the ladder is getting worse; one
  sitting at `1/3` is having bad afternoons.
- **trigger** — the failure *and its duration*. `UNREACHABLE 10.0s` burned the deadline (went
  quiet → short rung); `HTTP_ERROR 403 0.04s` was refused (durable → long rung). Same taxonomy,
  different verdict, and this column is where that becomes visible.
- **a `⚠ host` row** — the correlated guard fired: the whole set failed at once, so *nothing* was
  quarantined. It appears in a feed's history because it explains a gap the feed did not cause.
- **recurrence** — the summary's reset date plus the interval between rows. Two episodes 41 hours
  apart are noise; two ninety minutes apart are a feed on its way out. Same count, opposite
  diagnosis.

For one decision in full, add `--episode`:

```
sources_cli --history ecb_press --episode 2026-08-15T05:04:04
```

That prints the run-up poll by poll with the decision next to its evidence — including why the
correlated guard did *not* fire — plus what the old flat policy would have charged. Poll detail
comes from `source_poll_log` while inside its 14-day window; past that it falls back to the
snapshot frozen into the episode when the decision was taken, which is the reason that snapshot
exists.

## Is the relevance floor cutting real news — or cutting nothing?

`coverage_cli --floor-profile` (ISSUE_55 groundwork). `retrieval.floor_distance` is **one absolute
cut applied to per-query distance distributions that are not comparable**, so the same number can
starve one symbol and wave everything through for another. Both failures are silent: a starved
symbol produces a mechanical `no_data` HOLD that reads exactly like "no news".

```
Retrieval Floor Profile — crypto_sentiment · floor 0.700 · window 1440min/24h · 312 articles
--------------------------------------------------------------------------------------------
query                   nearest     p10  median  <=floor  foreign    knee  mech.HOLD  symbols
--------------------------------------------------------------------------------------------
Bitcoin BTC               0.483   0.559   0.702      128       11   0.612      0.0 %  BTCUSD
Dash cryptocurrency       0.612   0.633   0.688       47       19   0.530 ⚠    0.0 %  DASHUSD
Cardano ADA               0.706   0.741   0.798        0        0   0.712 ✗   38.1 %  ADAUSD
--------------------------------------------------------------------------------------------
```

Read the two markers, both threshold-free:

- **`✗` starved** — the *nearest* article in the window is already beyond the floor, so the query
  is scored on nothing. Measured 2026-08-19: ADAUSD lost **410 of 1075 passes** this way, with its
  nearest candidate at 0.706 against a floor of 0.700 — six thousandths.
- **`⚠` indiscriminate** — the window *median* is inside the floor, i.e. more than half the corpus
  counts as relevant to one symbol. For a symbol-specific query that is implausible, and it is the
  direction ISSUE_55 does not consider: a floor too *low* for a generic query feeds a symbol
  articles that are not about it, which is what ISSUE_24 exists to prevent.

`foreign` is the corroboration: the corpus is shared across pipelines and `pgvector_store.query`
applies no source-set filter, so this counts in-floor articles coming from another pipeline's
feeds. `knee` is the largest gap in the below-median part of the distance curve — the floor the
corpus itself suggests, computed without an LLM (ISSUE_55's cross-check, step 7).

`--floor 0.72` re-reads the whole profile at a candidate value without touching config, and
`--archive-since 30d` widens the mech.HOLD column.

## Is a feed worth the weight it was given?

`sources_cli --contribution [source_set_id]` (ISSUE_82 finding 9). Health says a feed is reachable
and latency says it is quick; neither says whether what it publishes ever reaches a prompt.

```
Source Contribution — crypto_news · last 7d
--------------------------------------------------------------------------------------------
source              weight  articles   cited  citation%  breaking  note
--------------------------------------------------------------------------------------------
cryptonews            0.80       136      20     14.7 %         7
cointelegraph         1.00       234       9      3.8 %         2  ⚠ high volume, rarely cited
decrypt               1.00       174       2      1.1 %         0  ⚠ high volume, rarely cited
--------------------------------------------------------------------------------------------
```

`cited` counts **distinct** articles that appeared in at least one envelope's `sources[]` — the
question is whether an article reached a prompt at all, not how often it was reused, or a feed's
rank would become a function of pass cadence.

The point of the table is the first two columns read together: `source_weight` has two hand-set
levels with 10 of 14 feeds at 1.0, and it has never been checked against anything. This is that
check. It **ranks**, it does not judge — a low citation rate can mean a feed is off-topic for these
symbols, syndicated (dedup drops it), or genuinely less useful, and the table does not distinguish
them.

## Why is a pipeline `partial` instead of `success`?

`partial` means the analysis ran but not every configured source was reachable — the engine
preferred a degraded answer over no answer (the envelope contract). The count is in the envelope:

```sql
SELECT pipeline_id, status,
       (envelope->'metadata'->>'sources_configured')::int AS configured,
       (envelope->'metadata'->>'sources_reached')::int    AS reached,
       count(*)
FROM outcomes WHERE ts > now() - interval '2 days'
GROUP BY 1,2,3,4 ORDER BY 1,2;
```

`reached < configured` names the degradation; `sources_cli` then names *which* feed and why.

Worth knowing for consumers: a quarantined feed marks every envelope of its pipeline `partial` for
as long as the quarantine lasts. A downstream filter on `status = 'success'` would silently drop
those signals even though the analysis itself was sound.

## Where did the time go in a pass?

```bash
python -m finiexragengine.cli.perf_cli --since 7d
```

Per-section API latency (avg / p95 / max / summed) from the billing log — the *paid* calls. Its
unpaid twin is the latency section above: `perf_cli` covers OpenAI, `sources_cli` covers the feeds.

## Did we lose articles?

Three separate questions, three instruments:

- **Never fetched** — a gap in `sources_cli`'s poll-gap section: nobody asked the feed.
- **Fetched but not stored** — the ingest pass line (`fetched N · embedded N · stored N`); a
  `rejected` count means the embedding provider refused an article outright.
- **Stored but trimmed** — the per-article token columns (ISSUE_79):

```sql
SELECT source_id, count(*) AS articles,
       round(avg(embed_input_tokens))                               AS avg_tok,
       max(embed_input_tokens + coalesce(embed_truncated_tokens,0)) AS longest_original,
       count(embed_truncated_tokens)                                AS truncated
FROM articles WHERE embed_input_tokens IS NOT NULL
GROUP BY source_id ORDER BY longest_original DESC;
```

## Is the process growing?

The question that had no answer on 2026-08-01. The frozen process showed **5 sockets in
`CLOSE_WAIT`** and **1,191 MB resident memory**, both read off a live process with `py-spy` and
`netstat`, both recorded nowhere — and the restart took the measurement with it.

Nothing is leaking that we know of (the one real leak, `report_cli --send` never closing its
Telegram client, is fixed; the server path was always correct). The point is the design target:
an unattended run of **weeks**. 5 sockets in nine days is nothing; 5 per day for six weeks is a
file-descriptor ceiling whose failure mode looks exactly like twelve unreachable feeds.

**Right now** — `GET /health`, served from the gauge's live sample, never from the table:

```json
"resources": {"enabled": true, "rss_mb": 412.3, "private_mb": 431.8, "open_sockets": 24,
              "threads": 31, "sampled_at": "2026-08-19T10:23:04+00:00", "ceiling_mb": 0,
              "over_ceiling": false}
```

**On Windows `rss_mb` is the working set, and it lies under pressure.** The OS trims it when RAM runs
short, so on 2026-09-30 it read 5.2 GB while the process held 7.2 GB committed. `private_mb` (private
bytes, Windows only — `null` elsewhere) is the committed size; **when the two drift apart, the
machine is paging the engine out.** The ceiling compares against `private_mb` where it exists.

**Over time** — the weekly report's Storage section:

```
resources — rss 412 MB (min 388 · max 447) · sockets 24 · threads 31 · vs last week +6 MB rss
```

**Read the delta, not the value.** A single reading never meant anything — 1,191 MB was alarming
only because there was nothing to compare it to. A steadily climbing weekly mean is the signal.
On the first week the line says `first week` rather than inventing a delta against zero, which
would read as exactly the leak it is meant to detect.

Three ways the line can say it has nothing:

- `not sampled in this window` — the gauge is off (`diagnostics.resource_gauge_enabled`), `psutil`
  is missing, or migration 008 has not been applied. The gauge **disables itself** rather than
  blocking boot when `psutil` is absent, so a `git pull` without `pip install` degrades quietly:
  look for `[RESOURCE] gauge disabled` in the log.
- `sockets n/a` — the platform refused the count. `psutil.Process().net_connections()` needs
  privileges Windows does not always grant, and the live host is Windows. Memory and threads still
  report; `n/a` and `0` are deliberately different.
- `first week` — no prior window to compare against yet.

Raw series, when a week is not the right window:

```sql
SELECT date_trunc('hour', ts) AS hour, round(avg(rss_mb)) AS rss_mb,
       round(max(private_mb)) AS private_mb,        -- migration 018; null before it / off Windows
       max(open_sockets) AS sockets, max(threads) AS threads
  FROM resource_samples WHERE ts > now() - interval '3 days'
 GROUP BY 1 ORDER BY 1;
```

Sampled on the stall-watchdog tick (60s) — ~1.4k rows/day, retention
`diagnostics.resource_retention_days` (14), pruned once per UTC day by the writer.
`diagnostics.resource_rss_warn_mb` warns **once** when crossed and marks the live header;
it ships at `0` (off) on purpose — the weekly line is what produces a real number to set it from.

## What is the process holding — and did a collection just freeze it?

The gauge says *whether* the engine grows. The memory census says **what** it holds and **what the
garbage collector costs it** — the instrument that was missing on 2026-09-27..30, when the engine
grew to 7.2 GB and froze for 10–18 minutes every ~6 hours, and the cause had to be found by reading
code. It was two things at once: CPython 3.14.2's incremental garbage collector (reverted in 3.14.5)
leaving cyclic garbage lying around, and feedparser building a fresh urllib opener per poll whose
HTTPS handler created a new TLS context — ~0.5–0.9 MB of native memory per poll, invisible to the
collector's object counts. A smaller, genuine leak sat beside it: pgvector registering its types on
every connection, which psycopg keeps forever. All three are fixed; these are the instruments that
would name the next one in minutes.

**In the log, on the gauge's tick** — one line every `diagnostics.memory_log_minutes` (10):

```
[MEMORY] private 412 MB · rss 380 MB · blocks 2,210,456 · gc runs 9120/829/14 · longest pause 0.31 s · pg adapter classes 391 · threads 11
```

Read it as a pair of slopes over a few hours: **`blocks` rising with `private`** means Python objects
accumulate (look at the census below); **`private` rising while `blocks` stays flat** means native
memory does — what the TLS contexts were. `pg adapter classes` must stay flat; it grew by 8 per
database connection while pgvector was registered per connection.

**A frozen process now says so afterwards.** A collection holds the GIL, so nothing runs during it —
the log used to show 18 minutes of silence. When one takes at least
`diagnostics.gc_pause_warn_seconds` (5), the next tick logs:

```
[GC] generation 2 collection froze the process for 1020.0 s (collected 48213 objects) — every thread, the workers included, stood still for that long
```

A pause of seconds means the heap is being paged back in: look at `private_mb` against the
machine's RAM. At boot, `[RUNTIME] python 3.14.x carries the incremental garbage collector …` warns
on the releases that shipped it, and `/v1/build` reports `python_version`.

**On request** — `GET /v1/diagnose/memory` (grant `diagnose:memory`):

```json
{"name": "memory", "generated_at": "2026-09-30T10:12:03Z", "diagnosis": {
  "rss_mb": 380.1, "private_mb": 412.3, "gc_tracked_objects": 1204311, "census_ms": 412.7,
  "live": {"ssl.SSLContext": 2, "urllib.request.OpenerDirector": 1,
           "psycopg.Connection": 1, "threading.Thread": 11},
  "top_types": [{"type_name": "builtins.dict", "count": 412003}, "…"],
  "reading": {"allocated_blocks": 2210456, "gc_pending": [312, 4, 1], "threads": 11,
              "pg_adapter_classes": 391, "generations": [{"generation": 2, "collections": 14,
              "collected": 81233, "uncollectable": 0, "last_pause_ms": 288.1, "max_pause_ms": 310.4}]},
  "tracemalloc_enabled": false}}
```

- **`live`** counts the objects this engine has leaked before, plus two that must stay flat. A
  `ssl.SSLContext` count in the hundreds is the 2026-09-30 defect back.
- **`top_types`** is every GC-tracked object by type — call it twice an hour apart and compare.
- **`census_ms`** is what the walk cost. It holds the GIL for that long; it is a diagnostic, not a
  poll target. At a healthy size it is well under a second.

**For a hunt, turn on tracemalloc** in the server overlay (`user_configs/app_config.json`):

```json
{"diagnostics": {"tracemalloc_frames": 1}}
```

After a restart the same route adds `traced_top` (source lines by memory held) and
**`traced_growth`** — per line, what grew since the previous call, with `traced_since` naming the
snapshot it is measured against. Call it once, wait an hour, call it again: the top of
`traced_growth` is the line that allocates what is never freed. It costs memory and CPU for the whole
process lifetime (a warning says so at boot), so set it back to `0` once the hunt is over.

## Is the engine running right now — and how do I stop it?

**On the server this is a service question, not a process question** (ISSUE_126): the engine runs
under NSSM, so `Get-Service` / `nssm stop` answer it, and `sc.exe qc` says whether it comes back after
a reboot. Parameters, stop semantics, exit codes and the reboot test:
[`running_as_a_service.md`](running_as_a_service.md). The rest of this section is the **dev
container**, where the engine is still something you start by hand.

The dev container has **no `ps`, `pgrep`, `top`, `curl`, `lsof` or `netstat`**, and `jobs` only sees
children of the current shell — so it shows nothing started from another terminal. Anyone who
backgrounds a server without noting the PID cannot find it again without the handles below. That is
the real reason a background start is a bad idea here, not tidiness.

**What is running?** `/proc` is always there:

```bash
for p in /proc/[0-9]*; do
  cmd=$(tr '\0' ' ' < $p/cmdline 2>/dev/null)
  # Test the FIRST argument only. A pattern like */python* also matches the shell running this
  # loop, because its own command line contains the search words.
  case "${cmd%% *}" in *python*) ;; *) continue ;; esac
  case "$cmd" in *server_cli*|*uvicorn*|*run_cli*|*ingest_cli*)
    echo "${p#/proc/}  $cmd" ;;
  esac
done
```

**Stopping it:** `pkill -f server_cli` (present, even though `pgrep` is not), or `kill <pid>` with a
PID from the list above. Then confirm the port is actually dead — a process can linger while
shutting down workers:

```bash
python3 -c "import urllib.request as u; u.urlopen('http://localhost:8100/v1/health',timeout=3); print('still answering')" \
  || echo "port 8100 dead"
```

**Is the API answering?** Without `curl`:

```bash
python3 -c "import urllib.request as u,json; print(json.load(u.urlopen('http://localhost:8100/v1/health')))"
```

The path is `/v1/health`, not `/health` — the health router sits under the same `/v1` prefix as
everything else.

**Following along:** `tail -f logs/finiex.log` (path from `logging.file`, daily rotation). The log is
written regardless of who started the server.

**Better: do not background it.** A foreground start in its own terminal is the controllable option
here — visible, stoppable with Ctrl-C, and the live display (`--live`) is only usable that way:

```bash
python -m finiexragengine.cli.server_cli --workers        # workers run ingest + eval
python -m finiexragengine.cli.server_cli                  # API only: no passes, no spend
```

**Keep the spend in view:** a running `--workers` server pays per pass (M10, two pipelines: roughly
$0.03/hour). `/v1/health` reports `budget.day_spend_usd`; if it shows `soft_daily_usd: 0.0` there is
**no cap configured** and the cost circuit breaker (ISSUE_47) will not engage.

## Is the mail intake running?

An e-mail source (#138) is visible in three places, from fast to deep:

- the **MAIL** row of the live console — `ok`, a backlog, refusals this week, or `⚠ <failure> since HH:MM`;
- `GET /v1/mail/status` (grant `mail:status`) — the same per source, from anywhere;
- the report `mail_intake` (`python -m finiexragengine.cli.mail_intake_cli --since 30d`, or
  `GET /v1/reports/mail_intake`) — per day of intake and source: seen, accepted, refused by reason
  (sender / DMARC / size), stories, extract USD and seconds.

**Mails whose extraction gave up.** A mail is tried `MAX_EXTRACT_ATTEMPTS` (3) times; after that it counts in no
backlog — `extract_backlog: 0` in `/v1/mail/status` does not mean every mail was read. When the cause is gone (a
model the vendor shut down, a long outage), give them their attempts back:
`python -m finiexragengine.cli.email_extract_cli --source <id> --reopen-failed --since <ISO> --dry-run` lists them,
without `--dry-run` it reopens them (`reopen · <id> · extract v2 · since … · 7 given up · reopened 7`) and the service
extracts them on its next pass. It spends nothing itself, so it runs in `live` mode too.

**Working off a backlog without the service** (#138 addendum). With `mail.mailboxes.<id>.extract.mode:
"manual"` the service takes mails in and delivers stories but extracts nothing; a separate run does, batch
by batch, oldest first — `python -m finiexragengine.cli.email_extract_cli --source <id> --limit 10` (💸,
refused while the mode is `live`). Each batch prints a census per sender. Before the next batch, judge it:
the report `mail_extract_quality` (`mail_extract_quality_cli`, `GET /v1/reports/mail_extract_quality`)
gives per sender — one sender is one newsletter format — stories per 1,000 words, empty extracts and the
share of the extract's numbers found literally in the source; `GET /v1/mail/sample?sender=…` puts raw text
beside the stories. A format that does badly gets a new instruction version before the next batch; once
every format reads well, the mode goes back to `live`.

Reading it: a **`dmarc` refusal** from an allowlisted sender means the sender changed how it signs or
sends — check before widening anything. A **`sender` refusal** is the gate working (a forward, a new
newsletter address not yet allowlisted). A **backlog that does not shrink** is the extract step failing
(`extract failed` lines under `[MAIL]` in the log name the error); intake keeps running regardless. A
**failing** source walks the quarantine ladder like a feed: a refused login is durable — the app
password was revoked — and needs a new one in `user_configs`, not a restart.

## Did the feeds have the newsletters' stories, and did the engine react?

A curated newsletter is late but confirmed; the feeds are early but unfiltered. The report `story_matches`
(`python -m finiexragengine.cli.story_matches_cli --since 14d`, or `GET /v1/reports/story_matches`, grant
`reports:story_matches`) holds every newsletter story of the window against them
(`docs/architecture/story_matching.md`):

- per sender — stories, how many the feeds carried, how many a stream cited, the median lead in hours;
- per story — the feed articles at or above the similarity threshold, when the feeds had it first, and the
  engine's first reaction: `episode` (cited inside a breaking episode), `cited` (outside one) or `none`.

Read-only and without spend: the stories are already articles with embeddings. The threshold is declared
(`reports.story_matches.threshold`) and the head line says when it is not yet calibrated; `--json FILE`
keeps every candidate with its similarity for the judged sample that calibrates it.

## Did the briefing go out — and what did it say about the engine?

Every briefing run logs one census line — `grep '\[BRIEFING\]'` in the engine log, or `GET /v1/logs?min_level=INFO` and look for it
(`docs/architecture/briefing.md`):

```
[BRIEFING] daily 2026-12-01 · 38 stories · 5 top (4 on beat, 2 flagged) · 5 more · 2 tech · week ahead 9 (2 followed up) ·
6 episodes, 3 unconfirmed · 1 shown recently, left out · 412 words · $0.0121 · bold 9/10 · images 9/10 (2 split, cache 11/12,
fetched 1) · mood calm (emotes.coffee), outro 24 words · match 41.2s · episodes 3.0s · week_ahead 0.4s · write 21.5s ·
images 1.4s · sent 1
```

`week ahead N (K followed up)` counts the items a story of the window followed (`(fresh)` while the week-ahead
issue is new and none is looked for); `N shown recently, left out` the stories a recent issue already showed. Written
as a persona, `mood X (picture)` is the issue's emotion and the portrait in its byline, and
`outro N words` or `no outro` whether it closed with a line of its own. With a second correspondent the outro part
gives way to one of its own:

```
co: report Tokyo (emotes.pipette.tokyo) 2/3 this week · editorial 3 lines, 61 words · scene — · marks Pipette 4, Pip 5
```

— the field report's place and picture, this week's reports with this one and the cap (`, forced` when the CLI
opened it), the editorial, the persona's scene and its picture, and the stories each correspondent covers;
`co: no report (3/3 this week)` on a day without one. What the code dropped follows as `· report (closed)
dropped`, `· scene data-centre (no fitting picture for serious) dropped`, `· report (no tech story 0) dropped`.

With `markup` on, `bold n/m` counts the written stories whose bold phrase was found in their text, and
`images n/m (s split, cache h/l, fetched f)` the stories of `image_sections` that got an image, how many show two
subjects, how many subject lookups the cache answered and how many files were fetched. A throttle (`429 · waited 3s`), a lookup that failed
or the image deadline shows as a `note:`; the issue goes out regardless.

The end of the line is the outcome:

- `sent N`: delivered, one copy per recipient; `, refused N` names addresses the server refused, and
  `, N not reached: …` a session that failed part-way (it still counts as the day's issue);
- `preview only`;
- `skipped: …`: already sent today, a day off (`skip_dates`), or nothing in the window — nothing was spent;
- `NOT SENT: …`: SMTP failed before any copy went out (named by class and code only), every recipient was
  refused, there are no recipients, or no outbound account is configured on this machine. A failed writing call
  or an over-long answer does not stop an issue: it goes out with a `note:`.

The rendered issue is kept under `<output_dir>/<briefing_id>/issue_<date>_<time>.html` either way, its
selection beside it as `.json` (why each story is in it), and the last sent issue date in `state.json`. From
outside: `GET /v1/briefings/<id>/issues?from=&to=` lists them and `…/issues/<name>` serves one (grant
`briefings:<id>`). At startup the engine logs `briefing <id> scheduled — next
issue …`, or why it was not scheduled. `python -m finiexragengine.cli.briefing_cli --briefing <id>` renders
the issue the next run would send (one paid call); its spend is in `cost_log` under section `briefing`.

## Are the signal packages being made and fetched?

The package service (`signal_packages.md`) answers in three places:

- `GET /v1/packages/health` (open) — `ok` or `degraded` with reasons (`disk_low`, `receipt_overdue`,
  `last_run_failed`, `last_run_refused`), the next weekly and special run, whether a run is in flight,
  and each source's last run (private pipelines under their alias);
- `GET /v1/packages?unacknowledged=true` (grant `packages`) — what is made and not yet confirmed;
  `GET /v1/packages/ledger?package_id=…` — every step of one package: `packed`, each download with the
  bytes it handed over, the receipt or why it was refused;
- `python -m finiexragengine.cli.package_cli check` on the machine — mint, folder, free disk, and per
  source its packages and last run.

Reading it: **`receipt_overdue`** means the consumer has not confirmed a package for two weeks — ask
there before touching anything here; the package waits, unchanged. **`last_run_refused`** names its reason
in `last_run.json` (and on health): a disk below `min_free_percent`, no mint, a held lock — a lock
held by a process that no longer exists is taken over by the next run on its own. **A `409` on a
receipt** is the contract working: either the hash is not the package's, or the token never downloaded
the whole zip (the ledger shows its `served` lines and their `bytes_sent`).

## Is the engine still working at all?

The stall watchdog (ISSUE_75) answers this without being asked: no completed pass within
`max(factor × cadence, floor_minutes)` and it logs, alerts on Telegram and turns the worker's
dashboard row red. On 2026-08-01 the engine stood still for nine days and nothing said so; that
is the gap it closes.

A standing stall keeps being announced, at a widening interval (1 h, then doubling to a 6 h
ceiling). It used to be announced exactly once: on 2026-08-20 that single line, fifteen minutes in,
was the only thing ever said about a worker that stayed dead for 37 hours.

All of that runs inside the process and goes silent with it, so since 2026-10-31 the engine is also
watched from outside: a dead man's switch at an external service, armed by `monitoring.heartbeat_url`
in the machine's `user_configs/`. A ping goes out every `heartbeat_interval_seconds` from the event
loop that carries the work, only while `/v1/health` would say `ok`, the first one after one interval.
When the service reports silence, `heartbeat` in `/v1/health` says which silence it is:

| `heartbeat` | Means | Look at |
|---|---|---|
| route does not answer | machine or process gone, or the event loop frozen | the host, then the log's last line |
| `state: withheld`, `beats_withheld` growing | the engine is not healthy and said so | `[HEARTBEAT]` in the log names the reasons |
| `state: failing`, `beats_failed` growing | the engine is fine, the path to the service is not | `[HEARTBEAT]` in the log names the failure |
| `state: ok`, `last_sent_at` recent | pings are leaving; the question is on the service's side | the check's period and grace |

The address is a credential: whoever holds it can report this engine healthy. It stands in no log line
and no status, and `/v1/configs` masks it.

To check by hand, the newest poll in the journal is the engine's pulse:

```sql
SELECT source_id, max(ts) AS last_poll FROM source_poll_log GROUP BY source_id ORDER BY 2;
```

## A worker has been silent for hours — where do I look?

The dashboard shows `last 37h36m` on one row and everything else looks normal. Three commands, in
this order, and each one rules out a whole class.

**1. Is it dead, or just slow?** `/v1/health` is the only surface that distinguishes them, and it
is the first thing to capture — **a restart destroys it**.

```powershell
Invoke-RestMethod http://localhost:8100/v1/health | ConvertTo-Json -Depth 6
```

| What you see | What it means |
|---|---|
| `stopped_at` set, `stopped_reason` filled | the task **died**. The reason is the exception; the traceback is in the log at ERROR. Only a restart brings it back |
| `stopped_at` null, `last_run_at` stale | the task is alive but its passes are not completing — a hang, not a crash. Look at `pass_timeout_seconds` and the pass body |
| `stall.stalled` lists it | the watchdog agrees. This field was right for all 37 hours on 2026-08-20 while nothing said so out loud |

**`last_duration_ms` is the sharp instrument.** It is written at the very end of a pass, after the
work and after the reporting. Compare it against the durations the log shows for that worker's
recent passes: if it matches the *previous* pass rather than the one `last_run_at` names, the pass
named by `last_run_at` never reached the end — and the gap between the two tells you which part it
did not survive. That one field is what identified the failing call in the 2026-08-20 incident.

**2. Which feeds stopped, and together or apart?**

```bash
python -m finiexragengine.cli.sources_cli
```

The **poll gaps** table measures each feed against its own cadence. Feeds that stop *simultaneously*
and to the millisecond are not a feed problem — that is their shared worker. Feeds that stop apart
are a feed or host problem, and the latency table's `timeout` vs `refused` column splits those.

**3. What was the last thing that worker actually did?**

```bash
grep "ingest:crypto_news" finiex.log.<date> | tail -20
```

From here, without a session on the host, the same read is `GET /v1/logs/engine` — see
*What did the log say* below.

Mind the level: a pass that stored nothing, flagged nothing and spent nothing logs at **DEBUG**, so
on an INFO log the last visible line can be an *earlier* pass than the one that died. Cross-check
against `last_run_at` from step 1 before concluding anything about ordering — the two disagreeing is
itself the signal that the fatal pass was a quiet one.

### What the engine now does on its own

A worker task that ends while the engine runs is logged at ERROR with its traceback, recorded in
`/v1/health` as `stopped_at`/`stopped_reason`, and shown in the live dashboard header as
`⚠ WORKER DEAD: <name> — restart needed`. Before 2026-08-20 it did none of those: the exception sat
unretrieved in a task nobody looked at, and because the supervisor holds a strong reference the task
was never collected, so not even CPython's "Task exception was never retrieved" appeared. The
dashboard's ageing `last` number was the only evidence, and it looks exactly like a healthy one.

## What did the log say — without a session on the host?

```
GET /v1/logs/engine?since=&until=&min_level=&limit=
```

Every *report* has been answerable over HTTP since ISSUE_104. The log was not, and on 2026-09-08
that was the whole gap: four host-connectivity outages in nine hours, the cause a single word inside
a traceback (`getaddrinfo failed`), and reading it meant RDP and a copied file while the incident was
still running. The reports could say every feed failed at once; only the log could say why.

**Needs the `logs:engine` grant, which no token holds by default** — including the IDE's. Contract,
parameters and the redaction set: [`connect_contract.md`](../architecture/connect_contract.md).

```bash
python3 -c "
import json, os, urllib.parse, urllib.request
query = urllib.parse.urlencode({'since': '2026-09-08T02:00:00Z', 'until': '2026-09-08T10:00:00Z',
                                'min_level': 'ERROR', 'limit': 50})
url = 'https://finiex-rag.duckdns.org/v1/logs/engine?' + query
token = os.environ['FINIEX_LIVE_CLIENT_TOKEN']
page = json.load(urllib.request.urlopen(
    urllib.request.Request(url, headers={'Authorization': 'Bearer ' + token}), timeout=20))
print(page['matched'], 'matched *', page['files_read'], '* redacted', page['redacted_lines'])
for entry in page['entries']:
    print(entry['timestamp'], entry['level'], entry['message'])
    for line in entry['continuation']:
        print('   ', line)
"
```

**Read `since`/`until` as UTC, always.** The file is stamped in the server's local clock (GMT+2) and
the route converts — so the outage that reads `11:05` in the file is `09:05:05Z` here, and that is
the value matching `/v1/health`, an envelope or a report. Asking for `11:00-11:10` would return the
13:00 local block instead, which is the mistake to make once.

Three fields decide whether an answer is complete:

| field | what it tells you |
|---|---|
| `matched` vs `entries` | how many entries were in range before `limit` cut it — with `truncated`, you are looking at the **newest** slice, not the first |
| `files_read` | which files answered. A range crossing UTC midnight must name a rotated sibling; if it names only `finiex.log`, the range did not reach where you thought |
| `redacted_lines` | lines whose credentials were masked. Non-zero means the text was altered, not withheld |

Worked example — the 2026-09-08 incident, retrieved after the fact across the rotation boundary:

```
matched 10 * truncated False * redacted 0 * files ['finiex.log.2026-09-07', 'finiex.log']
  2026-09-08T09:05:05Z  [HOST] alert delivery failed
      -> TelegramError: sendMessage failed: could not reach api.telegram.org
  2026-09-08T08:51:14Z  [HOST] host connectivity — forex_news 11/11 unreachable in one pass
  2026-09-08T07:30:49Z  [HOST] host connectivity — forex_news 11/11 unreachable in one pass
  2026-09-08T03:30:52Z  [HOST] host connectivity — forex_news 11/11 unreachable in one pass
  2026-09-08T02:40:43Z  [HOST] host connectivity — forex_news 11/11 unreachable in one pass
```

Note the first line: the alert channel failed *inside* the outage it was reporting, which is why an
undelivered alert is now queued and flushed with the next one (`[delayed 5m] ...`, see
[`source_health_and_logging.md`](../architecture/source_health_and_logging.md)).

**`min_level` is a floor, not a selector.** `WARNING` (the default) is the incident view; `INFO`
brings in the per-pass lines, and a quiet pass logs at `DEBUG` — so on an `INFO` read the last
visible line for a worker can be an *earlier* pass than the one that died. Same trap as step 3
above, and the same cross-check: `last_run_at` from `/v1/health`.

## Which instance am I looking at?

Two journals share this schema — the development container and the live server — so a query answers
plausibly no matter which one it runs against. `/v1/health` reports two fields that settle it:

```json
{ "journal_id": "9c3fa4c80d95", "instance_id": "515e9b094bb0", "environment": "dev" }
```

Two identities, at two different grains, and the difference is the reason the second exists.

`journal_id` is **derived**: a 12-character fingerprint of the PostgreSQL `system_identifier` of the
database the engine writes into. It cannot be configured, therefore cannot be set wrong. `environment`
is that fingerprint looked up in `journal_names`; an unmapped or unidentifiable journal reports
`unknown` rather than a guess.

**To name a deployment**, read its fingerprint on that machine —

```sql
SELECT left(encode(sha256(system_identifier::text::bytea), 'hex'), 12) AS journal_id
FROM pg_control_system();
```

— and add it to *that machine's* gitignored `user_configs/app_config.json`:

```json
{ "journal_names": { "9c3fa4c80d95": "dev" } }
```

The mapping is keyed on the journal's own identity on purpose. A plain `environment: "production"`
string would claim something about the *process*: copy the config to another machine and it still
says production. Keyed on the fingerprint, a boot against a different database simply misses the
lookup and degrades to `unknown` — the misconfiguration announces itself instead of being inherited.
That is what makes the consumer's release certificate falsifiable: it records which journal it was
taken against, and a later reader can check whether two certificates describe the same series.

**Which half binds:** `journal_id` is derived and therefore binding — fixed at `initdb`, unchanged
by restarts, in-place upgrades, PITR or a restore into the same cluster, and changed only when the
cluster itself changes (fresh install, new hardware, a logical restore into a newly initialised
database). A physically replicated standby inherits it, so a promoted replica keeps the same id —
correct, since it is the same series continuing. The **name binds nothing**: free-form, changeable
at any time, and never persisted — it appears only in the `/v1/health` response, never on an
envelope. A rename cannot invalidate history. Certify against the id, read the name.

`pg_control_system()` is superuser-restricted by default. On a managed Postgres it is refused, the
engine reports `journal_id: null` / `environment: "unknown"`, and the remaining epoch detection falls
back to the journal comparison (see the restore entry above).

### `instance_id` — one level finer, because a cluster holds several deployments

`journal_id` identifies the **database cluster**, and that is not the same as identifying the
producer. The suite creates a `finiex_test` schema *inside the production database* at every version
bump (`docs/testing.md`), and a second deployment is one schema away — all of them answer with
production's `journal_id`. A consumer merging two such series has no mechanical way to separate them
afterwards.

So migration 017 mints a second identity **per schema**, 12 lowercase hex, and the engine stamps it
onto every envelope as `instance_id`. The consumer registers a data origin against it once, rather
than attesting each imported batch.

**One deployment, one edge.** The value is minted by the migration and never by the engine: a
restart, a redeploy, a config change and a `seq` rewind all leave it untouched. It moves only when
somebody re-mints, and that is the whole point — the move is the statement *"a different producer
writes from here"*, which is what a restore into a new deployment has to be able to say.

`identity_guard` re-reads it at every boot and **refuses to start** when the row is missing or not
12 lowercase hex. Without that, the failure is silent in the worst way: every envelope carries
`instance_id: ""`, which a consumer correctly reads as "produced before the field existed".

**To re-mint deliberately** — a restore into a genuinely new deployment, a schema cloned from
production for a second instance — on that machine, in that schema:

```sql
UPDATE journal_identity
   SET instance_id = left(replace(gen_random_uuid()::text, '-', ''), 12),
       minted_at   = now()
RETURNING instance_id, minted_at;
```

**Then tell the consumer — this is an obligation, not a courtesy.** Their import boundary is the
first `seq` carrying the new value, and the Testing IDE stated on 2026-09-20 what a silent re-mint
actually costs there: they resolve identity to a *class* once at import and admit only `production`
data into a parity measurement, so an unannounced re-mint does not break a correlation, it **moves
data in or out of the set they are allowed to measure against** — invisibly, and in their favour or
against it at random. Announce the new value and the first stamped `seq` per stream, on the bus.

**Never re-mint to "refresh" anything**: an identity that changes without a new deployment behind it
is a discontinuity in someone else's series, reported for no event.

**The same obligation covers an engine that cannot mint at all.** The Testing IDE admits our envelopes
written *before* the mint under an attestation (2026-10-01): `crypto_sentiment` and
`forex_macro_sentiment`, up to schema 2.0, count as production with the grade `attested`. Because
`schema_version` stayed 2.0 across the mint, that claim cannot close itself — an **unstamped** 2.0 envelope
written after it would fall under it too. Our boot guard makes that impossible for production; the case it
cannot cover is **an engine older than 0.3.3 (no `instance_id`) writing these pipelines anywhere**. If that
ever happens, tell the IDE on the bus (peer `testingide`) before its output can reach an import.

What it cannot see: a **restore of the whole schema** carries the identity row with it, so a copy of
production used as a test instance keeps production's `instance_id` until it is re-minted. No guard
can detect that — the copy is byte-identical by construction. Re-minting is part of standing up a
copy, in the same sense that clearing its API tokens is.

## We restored the database — what does the consumer see?

A restore rewinds `stream_seq`, so the engine re-mints `seq` values a consumer already holds. To a
cursor-based reader that is the worst failure shape there is: every new frame sits *below* their
cursor and is silently ignored while the connection stays healthy and heartbeats keep arriving.
Nothing looks wrong; the signal simply never advances again.

`stream_epoch` is the guard. It bumps automatically when the engine can see the rewind:

```sql
-- what each stream believes about itself
SELECT pipeline_id, seq, epoch, cluster_id, updated_at FROM stream_seq ORDER BY pipeline_id;

-- what the journal remembers — a counter behind this is a rewind
SELECT pipeline_id,
       max((envelope->>'seq')::BIGINT)          AS journal_seq,
       max((envelope->>'stream_epoch')::BIGINT) AS journal_epoch
FROM outcomes GROUP BY pipeline_id;
```

Boot reconciliation bumps on either of two pieces of evidence: the counter is behind its own
journal, or `cluster_id` (`<system_identifier>/<timeline_id>`) changed — PITR and standby promotion
start a new timeline, and a restore into a fresh cluster changes the system identifier. Both log a
`series rewound` warning naming the old and new epoch. **A boot after a restore that logs nothing is
the case to look at**, not the one that shouts.

**The one shape the engine cannot see: a logical dump/restore in place.** Neither the timeline nor
the system identifier changes, and if the journal was restored along with the counter they agree
with each other. After such a restore, bump the epoch by hand *before* starting the engine:

```sql
UPDATE stream_seq
   SET epoch = GREATEST(epoch + 1, extract(epoch FROM now())::BIGINT),
       last_available_msc = NULL
 WHERE pipeline_id = '<stream>';
```

The `GREATEST` matters: a plain `epoch + 1` can reissue a number an earlier series already used, and
two series sharing an epoch collide the consumer's `(pipeline_id, stream_epoch, seq)` archive key —
they merge, silently.

If it was missed, the consumer reports it: a client presenting a cursor beyond our head receives a
`cursor_ahead` control frame. That is the after-the-fact detector for exactly this case — treat it as
evidence that one of the two stores was rewound, never as something to ignore.

## How fast did the engine really react to breaking news?

```bash
python -m finiexragengine.cli.breaking_cli --since 7d
```

**Read this number with care.** `engine react` is `envelope timestamp − the freshest *retrieved*
source`, which is a proxy for the trigger, not the trigger itself: the envelope does not record
which of its sources carried the breaking flag. Since ISSUE_81 it anchors on the freshest source
rather than the oldest (the old anchor measured the 24h retrieval window instead of any reaction),
but the proxy remains.

The ingest half of the chain is exact and can be read directly:

```sql
SELECT source_id, count(*) AS flagged,
       round(avg(EXTRACT(EPOCH FROM (flagged_at - fetched_at))))      AS flag_lag_s,
       round(avg(EXTRACT(EPOCH FROM (fetched_at - published_at)))/60) AS fetch_lag_min
FROM articles WHERE breaking_candidate AND flagged_at > now() - interval '3 days'
GROUP BY source_id ORDER BY flagged DESC;
```

Measured 2026-08-15: `fetch_lag` 1–6 min, `flag_lag` 2–7 **seconds** — so publication to flag takes
minutes, while the report showed a 107-minute median. That gap is the proxy, not the engine.

## Did the engine really break N times?

```bash
python -m finiexragengine.cli.breaking_cli --since 7d --timeline
python -m finiexragengine.cli.breaking_cli --since 7d --timeline XRPUSD    # one symbol
```

The window as a strip of cells — `#` breaking, `.` in the hold band, `_` below both, `-` the pass
ran but this symbol was not scored (`basis = no_data`), `~` no pass at all (an outage) — with the
**verdict flips** next to the **episodes**. That pairing is the whole diagnostic: flips are the
model's noise and do not change when the grouping rule is retuned; episodes are what the rule made
of them. A clean block is one story; a comb is a threshold being crossed by drift.

```
episode rule (read-time):
  crypto_sentiment       hold ≥0.70 · gap 150m
  forex_macro_sentiment  hold ≥0.70 · gap 150m
------------------------------------------------------------------------------------------
unit                 passes  mech  brk flips  epi  first → last breaking      series
crypto_sentiment
ETHUSD/ETHEUR          1076     0  133   128    4  08-11 15:10 → 08-18 05:00  ##...####.__.##...####.
SOLUSD                  827   249  210    68    5  08-11 10:50 → 08-18 10:10  ###__###.____##...------####
ADAUSD                    0   304    0     0    0  —                          ---------------------------
```

Read it in this order:

- **The rule header first.** Both breaking reports re-derive the whole archive at read time, so the
  same command over the same data gives different numbers under a different rule. The header names
  the rule per pipeline, and shows it when they differ — a `user_configs` override on one pipeline
  is otherwise invisible in the output. The *open* gate is deliberately absent — an episode opens on the `is_breaking` recorded at
  the time, possibly under a different threshold than today's config.
- **A row is an analysis unit, not a ticker.** `ETHUSD/ETHEUR` is one fanned analysis (ISSUE_70) and
  therefore one episode.
- **Then read `breaking_cli` without `--timeline` for the story count** (ISSUE_96). Episodes are what
  the rule made; stories are the news behind them, and the summary prints both:
  `38 flagged (corpus) · 6 confirmed episodes over 5 stories`. Near-identical counts are the healthy
  reading — the calibrated gap already collapses most of the repetition. A gap that opens up between
  them is the signal, and the episode listing brackets which episodes were put together (`┐ ├ ┘`) so
  the grouping can be checked rather than believed. Its rule is named in the header for the same
  reason the episode rule is: both re-derive the archive, and a number without its rule cannot be
  compared against another run.
- **`passes + mech` is the envelope count.** A row of `0 / 304` means the symbol was never scored,
  which is a different statement from "never broke" — and both are different from a missing row.

If you see many episodes on a comb-shaped series, the gap is too short for that pipeline. If you
see one episode spanning days, check the hold band: at 40–50 % band occupancy an episode chains
through the lulls instead of closing.

The underlying question — how reproducible the model is at all — is answered in SQL, by comparing
passes that saw a **byte-identical** source set:

```sql
WITH p AS (
  SELECT o.id, o.ts, r->>'symbol' AS symbol,
         md5(string_agg(s->>'article_id', ',' ORDER BY s->>'article_id')) AS set_hash,
         min((r->>'urgency')::float) AS urgency, min(r->>'signal') AS signal
  FROM outcomes o,
       LATERAL jsonb_array_elements(o.envelope->'result') r,
       LATERAL jsonb_array_elements(r->'sources') s
  WHERE o.pipeline_id = 'crypto_sentiment' AND r->>'basis' = 'llm'
    AND o.ts >= now() - interval '7 days'
  GROUP BY o.id, o.ts, r->>'symbol'
), d AS (
  SELECT symbol, ts, set_hash, urgency, signal,
         lag(set_hash) OVER w AS p_hash, lag(ts) OVER w AS p_ts,
         lag(urgency)  OVER w AS p_urgency, lag(signal) OVER w AS p_signal
  FROM p WINDOW w AS (PARTITION BY symbol ORDER BY ts)
)
SELECT symbol, count(*) AS pairs,
       round(avg(abs(urgency - p_urgency))::numeric, 3) AS d_urgency,
       round(100.0 * count(*) FILTER (WHERE signal <> p_signal) / count(*), 1) AS signal_flip_pct
FROM d WHERE p_hash = set_hash AND ts - p_ts <= interval '15 minutes'
GROUP BY symbol ORDER BY d_urgency DESC;
```

Only **adjacent** passes, because the prompt carries `Current time:` and absolute article
timestamps: over hours a falling urgency is correct decay, not drift. Measured 2026-08-17 over
~6,200 pairs: mean `urgency` drift **0.032**, `signal` flips **2.8 %** of adjacent pairs (0 % on
thinly-covered symbols, 6.8 % on BTCUSD). Small everywhere — the breaking gate is simply the one
place where a third of a lattice step becomes a categorical error.

## What is this machine actually running?

```
GET /v1/configs/source_sets?id=crypto_news
```

Not what the repository says — what *this process* loaded. The two differ by the gitignored
`user_configs/` overlay, and that difference is rarely cosmetic: a feed switched off on one egress IP
changes what every detection threshold in the same file means, and a `high_cluster_size` of 5 reads
differently against 7 active feeds than against 21 declared ones.

The answer carries four things worth reading in this order:

| field | what it tells you |
|---|---|
| `documents` | the effective values — the merge result, not either layer |
| `overrides` | which leaves the overlay moved, and what they were before. `added` means the tracked file never had the key; `unknown` means the schema does not know it, so the override **did nothing** (Pydantic ignores unknown keys — a typo'd `floor_distanze` is invisible without this) |
| `layers` | the files it was merged from. An overlay that is absent and one that changed nothing are different states, and only the first is missing from this list |
| `redacted` / `unclassified` / `scrubbed` | what was masked and why — a credential by policy, a string nobody has classified yet, or a value a pattern caught in a field that is normally public |

**`unclassified` should always be empty.** It means a config model grew a string the exposure policy
does not name; the value is masked, and `tests/contracts/test_config_exposure.py` is already red.
An override naming a key the schema does not have is *not* this: it shows as `unknown: true` on its
own leaf, its strings are masked anyway (a misfiled key is where a secret lands by accident), and it
stays out of the census — otherwise every typo would send a reader after a test that is green.

Needs `configs:app`, `configs:pipelines` or `configs:source_sets` — three separate names, so a
consumer can be given the feed catalogue without being given the token list.

## Is this feed broken, or is it broken *there*?

```
GET /v1/diagnose/feed?source_id=boj_press
```

**Consult this before concluding anything about a feed.** A parse error names a line and a column
in the bytes *that machine* received, and those are not the bytes this container fetches. On
2026-09-09 `boj_press` failed repeatedly with `not well-formed (invalid token)` at line 11 column
69, while the same feed fetched from the dev container was clean — 318 lines, 14,722 bytes, line 11
only 51 characters long, so column 69 does not exist in it. The conclusion drawn from here ("the
Bank of Japan ships broken XML") was wrong about the cause *and* wrong in method. The probe run on
the machine answered in one line: `200 · 14722 bytes · 44 entries · OK`. The failure had been a
truncated response, and it disappeared with a DNS change.

What the answer is worth reading for:

| field | what it settles |
|---|---|
| `http_status` + `body_bytes` | a byte count far from the usual one is a truncated or substituted response, not a feed problem |
| `head` | the first bytes as received. `<!DOCTYPE html>` here is a bot-wall or an error page, and no parser setting will fix it |
| `entries` + `bozo` | `bozo` with entries is tolerated by the ingest path already; **`bozo` with zero entries** is what fails a poll |
| `verdict` + `suspicious` | the same classification source-health records, so the row and the probe cannot disagree |
| `newest_age_hours` vs `max_age_hours` | staleness against the feed's *own* declared expectation where it has one (`age_basis`) |

Needs `diagnose:feed`. On the machine the same answer is
`python -m finiexragengine.cli.feed_doctor_cli --source <id>` — which also takes no `--source` and
probes all 39, something the route deliberately cannot do.

## Reference — every route reachable from here

The live engine answers over HTTPS at `https://finiex-rag.duckdns.org`; the assistant's own bearer
token lives in `.env` as `FINIEX_LIVE_CLIENT_TOKEN`. This is the complete read surface — there is no
database and no shell, and `POST /run` is not registered in production, so nothing here can spend.

| Route | Grant | Answers |
|---|---|---|
| `GET /v1/health` | *open* | alive, worker cadences and last runs, `journal_id` + `instance_id`, budget, stall state, what the outside check's sender did |
| `GET /v1/build` | *open* | version, commit, dirty-at-startup, process start, interpreter version — **which code is actually running, on what** |
| `GET /v1/pipelines` | `pipelines:<id>` | the constellations this token may see: symbols, trigger type, cadence — plus the stream settings |
| `GET /v1/pipelines/{id}/latest` | `pipelines:<id>` | the newest persisted envelope, served from the store |
| `GET /v1/pipelines/{id}/envelopes?since=&epoch=` | `pipelines:<id>` | a bounded range of that pipeline's series |
| `GET /v1/pipelines/{id}/archive?from=&to=` | `pipelines:<id>` | the series in a **UTC** window of at most 24 h and 500 lines, as NDJSON in the export's line shape — beyond the stream's 24 h replay window, and today's day while it grows; more lines are refused (`422`), never cut |
| `GET /v1/pipelines/{id}/archive/days` | `pipelines:<id>` | lines per UTC day, whether the day is still open, and whether the daily handover already exported it (read, never written) |
| `GET /v1/stream/{id}` | `pipelines:<id>` | the same series as SSE, live |
| `GET /v1/reports` | `reports:<name>` | the catalog — **only** the reports this token may fetch |
| `GET /v1/reports/{name}` | `reports:<name>` | one diagnostic surface as JSON (`report_api.md`) |
| `GET /v1/logs/{name}` | `logs:<name>` | the engine log over a **UTC** range, redacted (`engine` is the only stream) |
| `GET /v1/configs` · `/{name}` | `configs:<name>` | the **effective** configuration this process runs — `app`, `pipelines`, `source_sets` — `user_configs/` included, credentials masked |
| `GET /v1/dashboard/{name}` | `dashboard:<view>` | the live console's state as **one reading** — the stage rows, the breaking episodes, the activity feed and the verdicts behind them, stamped with the engine's own clock (`engine` is the only view). `503` when this process runs no workers: nothing is collecting, which is a different fact from nothing happening |
| `GET /v1/mail/{name}` | `mail:<name>` | `status`: each e-mail source (#138) — state, extract mode, last poll and success, failure and since when, mails/stories/refusals today and this week, extract backlog. No account, no address. A configured source this process does not poll answers its stored counts as `not_polled_here`. `sample` (`mail:sample`, a grant of its own): `?sender=…&n=…` — the raw text of a sender's newest extracted mails beside their stories; subscriber content, the judge's view of one newsletter format |
| `GET /v1/mascot` · `/v1/mascot/file?name=` | *open* | the park's mascots: their index (persona, characters, rights, vocabulary, every picture with character, category, emotion, moment, size and `sha256`, the census of the files counted at boot), and one file the index lists, or its `INDEX.md`, a character card or `LICENSE.md` (`connect_contract.md`) |
| `GET /v1/briefings/{id}/issues?from=&to=` · `/{id}/issues/{name}` | `briefings:<id>` | a briefing's kept issues, newest first — each issue's page and its selection by date and hour — and one of them: the page as sent (images inlined) or the selection behind it (`briefing.md`) |
| `GET /v1/packages/health` · `/v1/packages/schedule` | *open* | the signal packages' verdict and clock: reasons, next weekly and special run, a run in flight, each source's last run (private pipelines by alias); the weekly runs ahead, the special runs, the limits (`signal_packages.md`) |
| `GET /v1/packages` · `/ledger` | `packages:<id>` | the packages this token may fetch (`?unacknowledged=true`), and every step of each — downloads with their bytes, receipts, refusals |
| `GET /v1/packages/{id}` · `/{id}/zip` | `packages:<id>` | one package's manifest (with its receipt), and its zip (`Range` → 206) |
| `GET /v1/diagnose/{name}` | `diagnose:<name>` | `feed`: one **configured** feed, fetched and parsed live — the raw bytes that machine receives. `memory`: what the process holds — GC pauses, top types, live counts, tracemalloc growth when enabled |

Two things a reading has to respect. **A `403` is a grant, not a bug** — access is by name, so a
surface added later is unreachable until someone writes it into a token; and a scoped caller gets
`403` rather than `404` for an unknown name, so the endpoint is not an existence oracle.
**And the dev container answers the same routes with different data** — `journal_id` is the
mechanical way to tell the two *databases* apart (production `138c68e48b15`, dev `9c3fa4c80d95`),
and `instance_id` tells two *deployments* apart even when they share one.

## Reference — the diagnostic stores

| Store | Holds | Lifetime |
|---|---|---|
| `source_health` | one rolling row per feed: counters, flag/quarantine, last errors | forever |
| `source_poll_log` | one row per poll attempt: duration, outcome, error type | `diagnostics.poll_log_retention_days` (14) |
| `source_quarantine_log` | one row per quarantine episode / connectivity event: rung, cool-off, trigger, frozen timeline | forever (~1 MB/year) |
| `resource_samples` | one row per watchdog tick: rss, sockets, threads | `diagnostics.resource_retention_days` (14) |
| `cost_log` | one row per API call attempt: tokens, USD, duration, `attempt`, `outcome` (failed attempts with NULL spend) | forever (billing) |
| `outcomes` | every produced envelope | forever |
| `articles` | the corpus + embed token counts + breaking flags | forever |
| `mail_raw` | one row per mail an e-mail source took in (#138): sender, sending time, the gate's verdict, the visible text (none when refused) | forever; one mail by hand: `email_purge_cli` |
| `mail_extracts` | one row per mail and extract version: the stories, tokens, USD, error, attempts, delivery | forever (with its mail) |

`source_health` and `source_poll_log` are deliberately separate: health answers **"may we poll this
feed"** on the hot path and must be correct, so it raises on failure; the journal answers **"how has
it been behaving"** and is allowed to lose a row rather than fail a pass.

## Config

```json
"diagnostics": {
    "poll_log_enabled": true,
    "poll_log_retention_days": 14,
    "timeout_warn_ratio": 0.7
}
```

**Measured on the server** (2026-08-17, over 44 hours): the journal writes **~56k rows/day**, and
`pg_total_relation_size` — table plus indexes — comes to **~11 MB/day**. At the 14-day default that
is ~780k rows and **~155 MB**, which is why the default is 14 and not 30: the first estimate
(~26k/day) was derived from a poll average that included the nine-day freeze, so it was low by
half, and it assumed ~60 bytes per row against an actual ~204 with indexes. Fourteen days is also
the window the rotating file log keeps, so an incident and its poll history age out together.

The journal prunes itself once per UTC day, on the first record after the date turns. `poll_log_enabled: false` switches it off entirely; the reports then say so
rather than showing an empty table.
