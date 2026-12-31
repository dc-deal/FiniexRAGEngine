# Your own daily briefing — a quickstart

The engine can send you a short e-mail issue every morning, built from the newsletters you read. Each story is
matched to the feeds the engine ingests and to its own reactions. So the issue tells you what happened, and also
whether the engine had the story first and whether a stream flagged it. How it works is in
[`briefing.md`](../architecture/briefing.md) and [`story_matching.md`](../architecture/story_matching.md); this page
is the setup, from nothing to the first issue. Everything here works with the two public pipelines,
`crypto_sentiment` and `forex_macro_sentiment`.

**Before you start** you need the engine running with its workers (`server_cli --workers`) against its
PostgreSQL with pgvector, and an OpenAI key. Ready-to-copy files are in [`examples/`](examples/); their names and
addresses are placeholders.

## 1 · A mailbox for newsletters only

Create a mailbox that receives nothing but the newsletters, for example a Gmail account with two-factor
authentication, IMAP switched on and an *app password*. The engine reads it read-only and never sends from it
unless you let it (step 6). Keeping it separate means no private mail ever reaches the engine.

## 2 · Subscribe, and confirm in that mailbox

Subscribe the newsletters you want with that address. Most send a confirmation link first: open the mailbox and
click it yourself. The engine never follows a link in a mail.

## 3 · Declare the e-mail source

Copy [`examples/newsletters.source_set.json`](examples/newsletters.source_set.json) into your source sets — your
private layer's `configs_private/source_sets/` (see
[`user_configs_overrides.md`](../development/user_configs_overrides.md)), or `configs/source_sets/` of your own
fork. It is a set that is only collected (`"scope": "collect"`), so no pipeline reads it and no stream's
fingerprint moves. For a provider other than Gmail, change the address to `imaps://<host>:993/INBOX`.

## 4 · The mailbox's account and allowed senders

Merge the `mail` block of [`examples/app_config.user_configs.json`](examples/app_config.user_configs.json) into
your machine's `user_configs/app_config.json`:

- `account` and `app_password`: the mailbox from step 1. These are credentials, so they belong only here.
- `authserv_id`: the receiving provider's name in its own `Authentication-Results` header (`mx.google.com` for
  Gmail). The sender gate trusts only that header.
- `senders`: the newsletters' From addresses. A mail from anyone else is stored as rejected, without its text,
  and cannot be taken in later; a mail that arrived before you allowed its sender can be backfilled from its
  `.eml` file with `email_backfill_cli`. On a Windows service host, `scripts/windows/allow_mail_senders.ps1` adds
  senders without an editor.

Restart the engine. `GET /v1/mail/status` (grant `mail:status`) or the report `mail_intake` show what came in.
Each accepted newsletter is cut into stories with gpt-6.1-terra, at roughly 0.4 cent per mail.

## 5 · The briefing itself

Copy [`configs/briefings/example.json`](../../configs/briefings/example.json) into your private layer as
`briefings/<your id>.json` and fill it in:

- `mail_source`: the source id from step 3 (`my_inbox` in the examples).
- `senders`: one entry per newsletter, each with:
  - `sender`: the From address;
  - `name`: how the issue names it;
  - `section`: `top`, `tech` or `week_ahead`;
  - `priority`: added to a story's coverage when ranking;
  - `on_engine_beat`: true when every story of it is the engine's business.
- `engine_topics`: the extract topics that are the engine's business. On them, a story the engine did not cite
  reads "not flagged".
- `pipelines` and `stream_names`: whose alarms the issue reads; the two public pipelines by default.
- `weekdays`, `hour`, `minute` and `timezone`: when the issue goes out, in your own time zone.
- `theme`: `auto` (the default) follows your mail client's light or dark mode; `dark` or `light` fixes it,
  and `dark` is dark in every client.
- `markup` with `prompt_version` 9: one bold key phrase per story and a small image by fixed rules — ranked a
  portrait (round), a product's logo, the company's logo, a coin's logo or a country's flag; the first two found
  share a split tile; none when nothing free fits — from Wikidata and Wikimedia Commons,
  cached under `data/briefings/image_cache/`. It makes requests to Wikimedia, so it is off by default;
  `image_contact` in your machine's half puts a contact into the User-Agent, which Wikimedia asks automated
  clients for.
- `persona` with `prompt_version` 10: the park's mascot writes the issue — its character card from
  `assets/mascot/PERSONA.md` (the mascot set, a repository of its own cloned there) in the instruction, a byline under the title with its name, an optional role and a
  round portrait for the issue's mood, a short lead with the day's top three as a list, and now and then a dry
  closing line it signs (`"persona": {"enabled": true, "name": "Pip", "role": "AI correspondent"}`). Off by
  default. Without the park's set, point it at the example set in the repository — Dot and Dash, drawn by program:
  `"card": "assets/example_mascot/CARD_DOT.md", "assets": "assets/example_mascot"` inside `persona`; its
  [README](../../assets/example_mascot/README.md) has the whole block and the format for a set of your own.
- `persona.co` with `prompt_version` 11: a second character of the set beside the first — on some days a short field
  report on one story where the place matters, handed over at the end of the intro; every day an editorial of two
  at the end, signed by both; her or his name at the start of each story's source line
  (`"co": {"enabled": true, "character": "pipette", "role": "AI foreign correspondent", "field_reports_per_week": 3}`
  inside `persona`). Her card comes from the set's index. Off by default; `--co-report` on a test send shows a
  report whatever the week's count; `"field_reports_apart": true` never puts two in issues running. With the example
  set the second character is `dash`. From v12 her lines in the editorial never repeat her field report; from v13
  neither of them reuses an opening from the last issues, and the mood is "serious" only on a day of bad news for
  people.
- `format: "weekly"`: a Saturday edition instead of a daily issue — the week's top news talked through by both
  correspondents, a topic at a time — each opened by a short summary of the report, with a picture of what it is
  about where `image_sections` is `["topics"]` — the week's other stories listed under the topics, and a short
  exchange "off the record" on an everyday topic told as machine life. It needs `persona.co` and the weekly
  instruction (`"prompt_name": "briefing_weekly"`, `"prompt_version": 5`);
  `weekly` sets the most topics, the daily it follows (a story that came after that daily's last issue is new to
  its readers) and the list of everyday topics, one a week in turn. `weekly.since_then` (v5) lets the second
  correspondent tell what became of a topic, from the feed articles that came after its stories — found without a
  call, the told ones linked under the topic. `weekly.research` lets her look each topic up on the web as well —
  a paid call per topic, a few cited sentences under the dialogue — and is off until you switch it on. `configs/briefings/example_weekly.json` is a
  whole example with Dot and Dash; switch it on like the daily, with `user_configs/briefings/example_weekly.json`.
- `skip_dates`: days without an issue, such as public holidays (`["2026-12-25", "2027-01-01"]`). The issue after
  one covers it too.
- `repeat_days` (default 3) and `follow_up_threshold` (default 0.5): a story shown in the last days is not shown
  again; a week-ahead item counts a story at or above the threshold as its follow-up.
- `labels`, and your own instruction family: for an issue in another language. The public instruction
  (`prompts/briefing/`) writes English and describes its manner in words. A family of your own may add style
  samples to write by. Those are someone else's text, so keep them in your private layer.

Then the machine's half: copy [`examples/briefing.user_configs.json`](examples/briefing.user_configs.json) to
`user_configs/briefings/<your id>.json`, with your address. `recipients` is a list: each address gets a copy of
its own, addressed to it alone, so nobody on the list sees another. On a Windows service host,
`scripts/windows/enable_briefing.ps1` writes it for you.

## 6 · Sending

Merge the `outbound_mail` block of the same example into `user_configs/app_config.json`. `from_mailbox` signs in
with the mailbox's own account and app password, so nothing new is stored. The sender is that address; add
`"sender": "Your Briefing <briefing.inbox@example.com>"` for a display name.

## 7 · Preview, then a test send

```
python -m finiexragengine.cli.briefing_cli --briefing <your id>                      # render only
python -m finiexragengine.cli.briefing_cli --briefing <your id> --send --to you@example.com
```

The preview lands under `data/briefings/<your id>/` as HTML, with the selection beside it as JSON. On a server,
`GET /v1/briefings/<your id>/issues` lists them for a token granted `briefings:<your id>`. Each run
makes one writing call, about 1.5 cents with gpt-6.1-terra. A test send to `--to` is not counted as the day's issue.

## 8 · Switch it on

Restart the engine. The boot log says `briefing <your id> scheduled — next issue …`, and every run logs one
`[BRIEFING]` census line (see [`diagnostics.md`](../development/diagnostics.md)).

## Worth knowing

- **The match threshold is not calibrated for your corpus.** `match_threshold` (default 0.6) decides when a feed
  article tells the same story as a newsletter. Calibrate it on your own data: the `story_matches` report with
  `--json` lists every candidate pair with its similarity. Judge a sample of pairs blind ("same story or not"),
  pick the threshold where precision reaches what you need, and check it once on a second week. The method is
  in [`story_matching.md`](../architecture/story_matching.md).
- **An issue always goes out.** A story the model leaves out is shown with its own headline. A failed writing
  call sends the stories' headlines and facts. A day without any newsletter says the mail intake may be stuck.
- **Links go only to free articles.** Name paywalled feeds in `unlinked_sources`; they are never linked or named.
