# The briefing — a short e-mail issue from curated newsletters, with the engine's own check beside it

A briefing is a short e-mail issue, sent on a schedule. Its stories are curated newsletter stories (#138), and
each story is matched to the feeds and to the engine's reactions by the story matcher
(`story_matching.md`). So the issue does two jobs at once: it is a reading list, and it is a check on the engine.
For each top story it says whether the engine flagged it, and it lists the engine's alarms that no newsletter
carried.

```
the window: previous scheduled slot → now (the briefing's own time zone; a day off has no slot)
  ├─ newsletter stories of the window ── story matcher ──► matched feed articles · the engine's first reaction
  │     └─ by rule: the tellings of one story merged · what the last issues showed left out · ranked (coverage +
  │        sender priority) · top stories, the next ones as one-line stories · tech stories the same way, the
  │        next ones in small print
  ├─ breaking episodes that opened in the window ── confirmed when a matched article was cited inside one
  ├─ the newest week-ahead issue (≤ 7 days) ── its dated items · the window's stories that followed each
  └─ one structured call writes the prose (optionally as one persona or two) ──► renderer (HTML + text) ──► SMTP ──►
     the recipients
```

Setting one up from nothing, with files to copy: [`guides/briefing_quickstart.md`](../guides/briefing_quickstart.md).

## Selection is by rule; the model only writes

What an issue holds is chosen without a model (`core/digest/briefing_selector.py`):

- **One story, several tellings.** Two newsletter stories are one story when they share a matched feed
  article, or when their own embeddings are alike at the match threshold. The second test matters for a
  telling that no feed carried, because it shares no article with anything; the first test issue printed one
  inflation story twice for exactly that reason. The tellings are merged, not dropped:
  - the merged story is told in the words of the highest-priority newsletter;
  - it is carried by the feed articles of all tellings;
  - it is dated from the first newsletter that had it;
  - its reaction is the engine's first reaction to any telling;
  - it is on the engine's beat when any telling is.
- **Not twice in a row.** A story an issue of the last `repeat_days` days (default 3) already showed is left out
  before ranking, so the next story down takes its place. The test is the grouping's own: one telling alike to a
  shown story at the match threshold is enough. A newsletter that retells yesterday's story the next morning is
  the case it is for (one story stood in two issues running, told by two days' newsletters); a development of a
  story reads differently and stays in. What an issue showed is read from the selections the runs keep (below),
  by article id and, for a selection kept before it carried the ids, by headline, and matched to the stored
  stories' embeddings. Only scheduled issues count: a test send at another hour is not an issue the reader had.
  The census counts the groups left out (`2 shown recently, left out`).
- **Top stories** are ranked by how many feed articles carried the story (at or above the match threshold),
  plus the priority of the newsletter that sent it, with the earlier mail first on a tie. The coverage counts
  the matcher's `match_top_k` nearest articles, so it saturates there and a sender's priority weighs as much as
  that many articles. The stories ranked right below the top ones (`more_stories`) follow as one line each, with
  the same source line, tag and link.
- **The engine's tag** on a top story comes from the matcher's first reaction:
  - *flagged*: cited inside a breaking episode, dated by the row that cited the story's article — when the
    engine reacted to this story — with the episode's opening time beside it when the episode had been open for
    more than an hour (a long episode once made a story read "59 h before the newsletter");
  - *cited*: cited outside an episode;
  - *not flagged*: nothing, but the story is on the engine's beat;
  - **no tag**: nothing, and the story is not the engine's business.

  The source line also gives the time the (first) newsletter carrying the story arrived. The tag is grey; only
  "not flagged" on the engine's beat is set in a muted red, the one colour on a source line. A one-line legend
  closes the issue.

  A story is on the beat when its newsletter is declared so, or when its extract topic is one of the briefing's
  `engine_topics`. An off-beat story carries no tag at all. A label for "not its business" turned out to read
  as noise in the first issues.
- **A link** goes to the closest matched feed article that is a web address and whose source is not listed in
  `unlinked_sources` (paywalled sources). Such a source is neither linked nor named. The link names the site it
  leads to ("also at example.com"), never the newsletter, because the newsletter's own article may be behind a
  paywall.
- **Tech stories** come from the newsletters of section `tech`, ranked the same way (`tech_stories`), and the
  next ones (`tech_more_stories`, off by default) follow in small print, one line each with source and link.
  The top and tech newsletters' stories are grouped together, so a story a top newsletter carried and the issue
  shows up top is never shown again under tech. A section that loses a story that way comes out shorter; the
  counts are maxima, never padded.
  The tech feeds only supply links and coverage: a story in the issue is one a newsletter's editors chose.
- **From the feeds** shows the other direction: the engine's alarms that no newsletter carried, which appear
  nowhere else in the issue. Each of the latest unconfirmed episodes (`check_episodes`) is told as a story, from
  the article that set it off (its title and summary, read from the corpus by the id the envelope cites), with
  the alarm's numbers beside it: time, stream, symbol and signal, sentiment, urgency, evidence count, and the
  link. It replaced a check section of counts and a bare list, which a reader found of little use; the counts
  stay in the census line. A day without an unconfirmed alarm has no such section. An alarm whose article had no
  summary gave the model nothing but a headline, and whatever it wrote was filler ("… carries the report."); such
  an entry keeps its title, its image and its numbers, and its text is dropped.

The writing call (`core/digest/briefing_writer.py`) receives the chosen stories as data — the extract's facts,
and for top and tech stories the summaries of their two closest matched feed articles as `context` — but no
links, tags or engine numbers. It returns, per story, a title and a text as long as the story needs (at most
about 120 words, in paragraphs); one line per story below the top ones; one or two sentences per alarm in
"From the feeds". Everything the engine measured is added afterwards by the renderer
(`core/digest/briefing_renderer.py`), so no measured figure passes through a model that could round it. A
deployment can give its own instruction family style samples to write by (the public `briefing` v5 describes
the manner in words only); the samples are other people's text and belong in the private layer.

The issue is laid out soberly: a sans-serif system font, no emojis, one accent colour for the rule under the
title and the section names, grey source lines, and a hairline between two stories of a section.

**Light and dark.** `theme` picks the colours:
- `auto`, the default, follows the reader's mail client, the way e-mail dark mode is done today. The mail declares
  both colour schemes (`color-scheme: light dark`). Every coloured element carries a role class, recoloured under
  `@media (prefers-color-scheme: dark)`; Apple Mail, Thunderbird and the Outlook apps honour that rule. The same
  rules repeat under Outlook.com's `[data-ogsc]` and `[data-ogsb]` markers, which it sets when it forces its own
  dark mode instead. Gmail honours neither: it keeps the light colours and applies its own inversion.
- `light` and `dark` are fixed. `dark` writes the dark palette into the mail itself, so it is dark in every
  client, Gmail included.

Every theme writes its background into the mail, so a client's own recolouring stays predictable.

## Bold and images

With `markup` on (and an instruction that explains it: the public family from v6), the writing call returns two
more fields for every written story of top, tech and feeds:

- `bold`: one phrase copied exactly from the story's text, 2 to 8 words. The renderer marks its first exact
  occurrence, escaped like the text. A phrase not found marks nothing. A title, a source line and the plain-text
  part are never bolded.
- In the intro and in the second correspondent's field report, which carry no `bold` field, the instruction may mark
  one phrase per paragraph or list line in the text itself (`**like this**`): the renderer keeps the first marked
  phrase of 2 to 8 words in bold and drops every other mark, so no asterisk shows. With `markup` off the marks are
  dropped, and the plain-text part never shows them.
- `images`: who or what the story is about, every kind that fits, each named the way the English Wikipedia titles
  it. The kinds, in their rank: a `person`, only when the story is about what that person did or what happened to
  them (never a spokesperson who is merely quoted); a `product` with a name of its own (a model, a device line, a
  service), by its family's Wikipedia title rather than a version; the `company`; a `symbol` (a coin, or the country
  of a currency). Naming every kind lets a later one stand in when an earlier one has no free image (a firm without
  a free logo, and the coin it holds). The public instruction asks for this from v8 (v9 adds the title and the
  product family); v6 and v7 knew company, person and symbol.

The schema carries these fields only with `markup`, so an older instruction never meets fields it does not
explain. Both ride in the one writing call.

**The image is chosen by rule, never by taste** (`core/digest/story_images.py`). The model names subjects; it
never picks a picture or a URL. The code ranks them person, product, company, symbol, whatever order the answer
gave. It shows the first two with a free file, two different items: two as a split tile, the higher rank top left,
one alone as its own tile. None at all is the last answer — no image is more correct than a loose one:

- **name → Wikidata item:** by the English Wikipedia title (redirects and disambiguated titles included). **The
  title wins:** when its item is of the right kind, the story gets that item's file or nothing, never a namesake's
  (a domestic agency without a logo does not borrow a foreign one's). Only when the title gives no item of the
  right kind — a disambiguation page, a place, a person — is Wikidata's search asked for an exact label or alias;
- **a category per kind**, on the item's classes (P31) or one level above them (P279): a company must be an
  organization (a business, a bank, a central bank, an agency …), a symbol a cryptocurrency, a blockchain, a
  currency or a country; a disambiguation page is never anything. "Solana" so finds the blockchain, not the town in
  the Philippines whose flag once stood beside a story on the coin;
- **item → Commons file:** a person must be an instance of human (Q5) and gives its image (P18), and is asked for
  only when the story's title names them — a check in code, so a spokesperson merely quoted never is; a product, a
  company or a symbol must not be human — a product or a company gives its logo (P154), never a product photo, and
  a symbol its logo or else its flag (P41). A product must also have a maker in Wikidata (developer, manufacturer or
  owner): a title can name something else entirely — "Gemini 4" is a 1965 spaceflight, and its mission patch once
  stood beside a story on a language model. Deprecated or ended claims are skipped, a preferred one comes first;
- **file → thumbnail** at one of Commons' standard widths, with its licence and author.

On the network the stage is polite and bounded: a pause between requests, a 429 or 503 waited out by its
`Retry-After`, and `image_deadline_seconds` for the whole stage. A failed lookup is a note and is not cached, and
the issue goes out without that image. Wikimedia throttles clients that name no contact (429 with a `Retry-After`
of 20–45 s, measured on the first requests of a run); a run that meets it gets the rest of its images at the next
issue, and a warm cache asks for almost nothing.

**The cache** (`core/digest/image_cache.py`, `image_cache_dir`) keeps each subject's answer: the item, the file,
its credit and the tile on disk, or "no free image". A file is fetched again after 90 days; "no free image" is
asked again after 30. Each answer carries the rule it was found under; when a rule tightens, the answers of the
kinds it touches are asked again (a portrait keeps its answer). A recurring company costs no request after its first issue. **What the issue shows is a
baked tile**: a white rounded card, transparent corners, one PNG of a few KB at twice its display size. A mail
client in dark mode recolours backgrounds but never an image's pixels, so a dark logo keeps its white ground in
every client and theme. A white table cell around a transparent logo was turned dark by a client's own dark mode.
One subject is a single tile (96 × 52): a logo or a flag fitted in, a person as a round crop from the top of the
portrait — an upright photo in a landscape card shrinks to a sliver. Two subjects share a split tile, larger
(120 × 64) so both stay legible: a thin diagonal through the middle, the higher rank top left, the second bottom
right. The cache keeps each subject's thumbnail beside its tile, so a split tile is baked from them on first use
and kept under a name drawn from both.

In the issue the tile floats right of the story's title and the text flows around it (`align="right"` for Outlook's
Word engine, `float:right` for every other client). The tiles travel inside the mail as inline parts
(`multipart/related`, referred to by `cid:`, `Content-Disposition: inline` without a file name), so no client
blocks them as remote content. A part that carries a file name is listed as an attachment by Thunderbird, beside
the issue that already shows it. A footer line credits
each file with its licence, and a portrait with its author too (label `image_credits`). A file titled in a script
other than Latin is credited by the subject it shows ("Bank of Japan" for a logo filed under its Japanese name): the
title is no part of what an attribution must carry, and the reader may not read it. The kept preview carries
the tiles as `data:` URIs, so it opens on its own. The selection JSON beside it records each story's subject, item
and file. Wikimedia asks automated clients to name a contact: `image_contact`, the machine's, goes into the
User-Agent when set.

The call goes through the provider seam like every paid call:

- the budget guard;
- the retry loop;
- one `cost_log` row per attempt under section `briefing`;
- a versioned instruction (`prompts/briefing/briefing_vN.md`, or a deployment's own family in the private
  layer) whose hash is resolved at assembly.

## Written as a persona

With `persona` on (and an instruction that explains it: the public family from v10), a character writes the
issue — the park's mascot, whose pictures and character card live in `assets/mascot/`, a repository of their own
cloned into the tree like the private layer (the character in `PERSONA.md`). A set is a folder with an `index.json`,
the pictures and the cards; a clone of this repository carries a small one, drawn by program
(`python -m scripts.mascot.example_set`, MIT): `assets/example_mascot/`, Dot and Dash, whose README describes the
format, the moments the briefing reads and the configuration that uses it. Without
the set a briefing with a persona is not scheduled — its card and pictures are read when it is assembled — and the
deploy script stops before the restart, naming what is missing. The card goes into the instruction; the voice changes, the rules do
not: the same facts only, the same figures, no advice.

- **The intro** becomes a short lead: one sentence on the situation, the day's three most important stories as a
  list, one line each, and, only when a story invites it, a sentence on where it may lead (70 to 110 words, the
  parts set apart by blank lines — readability first).
- **`mood`**: the answer names one emotion for the issue from the mascot's closed list (`MascotEmotion`: joy,
  playful, confident, grateful, amused, calm, pensive, determined, unsure, serious). It follows the news; on a day
  of bad news for people, never amused or playful.
- **`outro`**: one to three sentences of dry humour that close the issue, drawn from one of its stories — only
  when a story invites it, never about a disaster, a death or people losing their jobs, and an empty string on a
  day with nothing to smile about. It counts as prose toward the word budget.

**The picture is chosen by code, never by the model** (`core/digest/mascot.py`). The model names an emotion; the
mascot's index files each picture under one emotion and the moment it suits. The issue's picture is the one of its
emotion whose moment fits a morning issue best (`morning`, then `greeting`, then `default`); an emotion with no
picture of its own yet falls back by its tone (positive, neutral, concerned) to the set's happy, content or
thinking picture (`serious` has its own since the second round: arms crossed). The set can hold more than one character: every picture names its `character`, and a persona's
byline and signature choose only among its own — an entry that names none counts as the persona's, and the emoji
library is never chosen. A test asserts the closed list, the index's vocabulary and the pictures never drift apart.

**Byline and signature**, as a newspaper prints its author's. Under the title stand the persona's name, its `role`
(one line, optional) and its portrait for the issue's emotion, centred on a hairline that runs out to both sides;
the intro follows at the column's full width. When the persona added an outro, its signature closes it: the
`sign-off` portrait with the name and the role beside it. Both are tables, never floats, so every client —
Outlook's Word engine included — keeps them as drawn. Each portrait is the figure on a white disc with a faint
ring and transparent corners, the head a fixed margin below the top and the bust cut by the circle. The disc is
baked into the picture, white on the dark issue too: a client recolours a background in dark mode but never a
picture's pixels, and Outlook ignores a rounded corner. The portraits travel inline like the tiles, at twice their
shown diameter (`picture_px` 76 in the byline, `sign_off_px` 40 in the signature); the plain-text twin carries the
byline and the signature as one line each. A call that failed names no emotion, so the issue that still goes out
has no byline and no signature.

A deployment's own instruction family can carry a sample of the outro it wants, in the private layer; the
sample is other people's text. The same index serves the rest of the park: `GET /v1/mascot` (open) returns it with
a `sha256` per picture and the census of the files counted at boot, `GET /v1/mascot/file?name=…` a listed file, so a
viewer or a sibling project shows the same characters without a copy of its own.

## Two correspondents

With `persona.co` on (and an instruction that explains it: the public family from v11; from v12 her editorial lines
never repeat her field report — another story, or the day as a whole), a second character of the
same set writes beside the persona — in the park's set Pipette, the foreign correspondent (`PERSONA_PIPETTE.md`),
who never travels but *patches in* to where a story happens. A morning broadcast has the format this follows: the
anchor hands over at the end of the lead, the correspondent gives a short view on one story, and the two close the
programme together. It is still one writing call; both cards go into the instruction, and the rules do not change —
the same facts only, the same figures, no advice.

- **A field report, on some days.** One to three sentences in her voice on one story of the top, tech or feeds
  sections where the place matters (a government, a central bank, a court, a summit, an election, a conflict), from
  that story's facts and context only. She never claims to have seen anything — no weather, no crowd, no mood in a
  room — and "patched in" is said, never "live from". The answer names the story (section and index), the place
  (the city, or the seat of the institution the story is about) and her emotion; null when no story has a place
  that matters.
- **An editorial of two, every issue.** Two to four lines between them, the persona first, at most 80 words, on the
  day's news; humour where a story invites it, two short serious lines on a day of bad news for people. It replaces
  the outro.
- **A mark on every story.** Each written story of top, tech and feeds names who covers it (`by`: `co` where the
  place is part of the story, `lead` for markets, companies, technology and crypto). A mark, not a voice: the
  story's text stays in the issue's neutral voice.
- **A scene, rarely.** The persona may be shown in a scene instead of at its desk — the moments listed in
  `persona.scenes`, each with when it fits (the park's set: `data-centre`, for a top story about computing
  infrastructure), at most `scenes_per_week` a week.

**The code decides what the model only proposes** (`core/digest/briefing_job.py`). Before the call it counts this
week's field reports and scenes (Monday to Sunday in the briefing's zone) from the kept selections of the scheduled
issues — the files the repeat memory reads, so a test send at another hour never counts — and the data tells the
instruction whether the report is open (`field_report_open`, at most `field_reports_per_week`) and which scenes
are (`scenes`). With `field_reports_apart` the report is also closed when the week's previous scheduled issue had
one, so three a week fall on Monday, Wednesday and Friday rather than on its first three days (the census says
`the last issue had one`). The data also lends what both wrote in the last three scheduled issues — the reports and
the editorial lines, kept in each record as `written` — as `recent_lines`: the instruction (from v13) reads them so
as not to reuse an opening or a turn of phrase, which a model otherwise turns into a formula (two issues running
had opened her editorial line the same way). After it, a report or a scene given while closed is dropped, so is a report on a story the issue
does not hold or without a place or a text; a story without a known mark is the persona's, and the report's story
is always hers. The handover (`handover`, "… and now over to {name}, who has just patched in from {place}.") and
the report's label (`report_label`) are templates filled by code, so the ritual reads the same every time. The kept
selection records what was shown (`co`: the report's story, place and picture, the scene, whether it was forced) —
the memory the next count reads.

**Her pictures are chosen by code too** (`core/digest/mascot.py`). The report shows her `on-location` picture
whose `place` (the index's field: New York, Washington, Tokyo, the Gulf, …) matches the answer's place,
case-insensitive, also when the answer names more around it ("Washington, D.C."); else, by the report's emotion and
then its tone, one of her `on-location` pictures that names no place and no weather — a picture of another city, or
of rain, would claim what no source says. A concerned report never shows a positive picture. The scene shows the
persona's picture of that moment for the issue's emotion, else its tone; when the moment has neither — none of the
park's data-centre pictures is serious — the scene is dropped and the persona stays at its desk, so a grave day
never gets a cheerful scene. Her signature is her `sign-off` picture.

**Rendering.** A field-report day opens with both heads side by side, the persona first, each its name and role
above its portrait, between two hairlines; any other day with the persona alone. The intro ends with the handover,
and her report follows in a block with a thin bar in her colour (the index's `characters.<id>.palette`) and the
label in the issue's accent. Every written story's source line starts with the name of the one who covers it,
semibold, in the line's own colour (`story_marks: false` hides them); the one-line items carry none. The editorial
closes every issue the persona wrote, after the divider, each line led by its speaker's name, and both signatures
stand under it side by side. The plain-text twin carries the two heads as one line, the handover, the report as
`— <label>: …`, the names in the source lines, the editorial line by line and the signatures as one line. The
report and the editorial count as prose; a call that failed shows none of it.

A missing character, card, `on-location` or `sign-off` picture refuses the briefing at assembly, and the deploy
script's configuration check names it before the restart — the same check (`cast_problems`) in both places.
Measured once on a dev replay of one day's selection (2026-12-20): the second correspondent made the call about a
sixth dearer (the second card in the instruction) and the issue about the same length, the editorial replacing the
outro; the report kept to its story's facts and the story texts stayed in the neutral voice beside their marks.

## The Saturday edition

A briefing with `"format": "weekly"` is a different edition, not a longer issue: the week's top news talked through
by both correspondents, a topic at a time, and a short exchange "off the record" at the end. Weekend editions that
look back on the week, and programmes in which two hosts talk the news through, are the formats it follows. It
needs `persona.co` and an instruction family of its own (the public `prompts/briefing_weekly/`, v7: v6 with the
craft of a good morning briefing made explicit: a topic's last line a turn built from its own words, a label before
every name a general reader may not place and an institution written out at its first mention, a figure beside the
figure that measures it when the material gives one, grant-then-turn in the dialogue, no semicolons; v6 added the
explanation inside the sentence and banned the line built around keeping two things apart); the daily
family is refused for it, and the weekly family for a daily issue. Bold phrases stay off; its pictures are a section
of their own (below).

**Selection is the daily's, over a week.** `weekdays: ["sat"]` makes the window the whole week — the previous slot
is last Saturday's — and the selector ranks the week's stories by coverage and priority as every morning, a story's
tellings merged across the days. `repeat_days: 0` lets the review show what the week's issues showed, and the week
ahead and the episodes stay at 0. The writer reads one numbered list, the top stories then the tech ones, each with
its weekday and time of arrival; `weekly.daily_briefing` names the daily the edition follows, and a story that came
in after that daily's last issue is marked `late`, so the dialogue says it is new rather than looking back on it.

**The answer, and what the code decides.** The model answers an intro, the mood, up to `weekly.topics` topics —
each a title, the indices of its stories, from v3 a summary of what the report was and the subjects of its picture,
and two to six lines between the two, the persona first — and the lines off the record. The code keeps each story in one topic only, drops an index the list does not hold, a topic with no
story or no line and every topic past the most, and gives a topic without a title its first story's headline. When
no topic is left, or the call fails, the week's stories go out with their own headlines and facts in the daily
layout: an edition always goes out. The stories no topic took are the code's to list: under the topics, as the
daily lists its further stories ("Also worth a look", the headline over its source line), in the order they
arrived, a late one marked `new` — so the dialogue can keep to one subject a topic and the reader still sees the
whole week. The instruction's v2 holds what the first test issue showed: a topic is one
subject, and a story that fits none stays out rather than joining others under a title that only lists them; the
intro counts nothing and hands over to no one, and neither speaker is anywhere — the cards' handover and field
report belong to the daily; no sentence pattern comes twice in one issue; and the closing topic's hint gives the
situation, never the words.

**Each topic opens with the report (v3).** The first server test showed the dialogue starting in the middle of a
story a reader may have missed. From v3 a topic opens, under its title, with a summary spoken by no one: who did
what, when, and the figure that matters — one sentence for a simple event, up to four for an involved one. The code
keeps whole sentences up to 80 words, and a topic answered without one opens with its first story's facts in the same
measure; the dialogue no longer repeats those facts. The topic also names who or what it is about, in the daily's
order of preference (a person the title names, a product, a company, a coin or a country). With `image_sections:
["topics"]` (v3 or later; refused for a daily issue) the daily's image stage looks each topic up once — a free
Wikimedia file, a split of two where two have one, credited in the footer — and the tile stands beside the topic's
headline; a topic nothing fits shows none. An earlier version's answer keeps the shape it was written for.

**Since then (v5).** What became of a story lies in the days after it, in the feeds the engine reads. With
`weekly.since_then.enabled` (v5 or later) the job looks for it before the call, with each story's own embedding and
without spending anything: the feed articles published from `after_hours` (12) after the story up to the edition's
slot, at `min_similarity` (0.55) or nearer, at most `per_story` (3) a story. An article any story of the week already
shows (a matched article, a story's link) is left out, as is a source that is never named; an article near two
stories goes to the nearer one. Similarity alone cannot tell a development or a reaction from a retelling or from
other news of the same company — measured on one corpus: a retelling 0.69–0.80, a follow-up or a reaction
0.60–0.67, the same company's other news 0.57–0.68 — so the code only finds the candidates and numbers them across
the edition, and the writer reads them beside their story (headline, site, time, facts; never a link). Only the
second correspondent tells what became of a topic, in one line, from an article that reports a development of that
very story or a reaction to it, and the topic names the articles it told. The code keeps a number only when it
exists, belongs to one of the topic's own stories and was not told before; the rest is dropped and named in the
census. The told articles stand under the topic's source lines, `Since then · <headline> · <site> · <time>`, linked;
they are not counted as prose. The census adds `since then: 9 found for 6 of 14 stories · 3 told in 2 topics`, and
the kept record holds the told articles per topic.

**Her web note.** What became of a story outside the feeds — what officials, experts and the public said — is a
question for the web. With `weekly.research.enabled` the second correspondent looks it up once the topics are
written: one call per topic to a research provider (`AbstractResearchProvider`; the OpenAI one uses the Responses
API and its `web_search` tool), in her voice, with her card, the topic's title, its summary and when it was reported
(the public instruction `prompts/briefing_research/`, v2): one to `max_sentences` (3) short sentences about what
happened or was said after the report, each resting on a source it cites — or NOTHING. From v2 the instruction is
also given the topic's dialogue, one line per turn by the speakers' names, so the note adds to what the reader has
just read instead of repeating it — in the first server run a note retold a line the dialogue had taken from a later
feed article — and it names only people and bodies in a public role: a private person or an account is described
("one commenter on X"), never named or given by handle, and one private voice alone is no reaction (v1 named both in
its first run; it renders as it was, without the dialogue). The answer brings facts from
outside the engine, so it never enters the dialogue, whose facts come only from the engine's own data; it stands
under the dialogue, set apart by a rule in the accent colour, her label (`{name} checked the web`), the sentences,
and the sources by site, linked. The code keeps only what a citation carries: the link marks the provider writes into
the text are taken out, each citation is attached to the sentence it stands in or follows, a sentence without one is
dropped and counted, at most `max_sentences` are kept, an address loses its tracking parameters and only https counts.
A failed call costs its topic the note, never the edition; the note is not counted as prose. **It is paid per
search**: the tool bills each call (`pricing.tools.web_search_per_1k_calls`, $10 per thousand on the vendor's page,
read 2026-12-24) and the search results the model reads come back as input tokens at the model's rate — measured
at 17–19k input tokens, three searches and about 13 s for one topic. `max_searches` (2) is asked of the provider but
was measured not to hold (three searches under a cap of two), so the census counts the searches that ran: `web: 5
topics · 4 found · 14 searches · 2 sentences dropped (no citation) · $0.3300`, the issue's cost includes it, the cost
log holds one row per answer with the fee in its USD, and the kept record holds each note. `model` ('' = the
briefing's), `context_size` and `blocked_domains` are the deployment's to set; it is off by default.

**Off the record.** `weekly.personal_topics` is a list of everyday topics (`topic`, an optional `hint` and
`picture`), told as the
life of two machines — sleep as a maintenance window, a holiday as a day the scheduler skips. The code chooses
one a week, in list order, after the one the last scheduled edition used (kept in its record as
`weekly.personal_topic`; a test send at another hour moves nothing); an empty list has no segment. The instruction
keeps it in machine life: never a human biography, never a place they claim to have been, no real provider.

**Pictures and rendering.** Both heads every week, by the issue's mood: each its `weekend` picture where the set has
one (the emotion, else its tone, as a scene is chosen), else the persona's weekday picture and the second
correspondent's among her `on-location` pictures that name no place. Above the closing segment stand the two together:
a picture of category `pair` from the set, naming both characters — the one the topic's `picture` names (an id the
set must hold, checked at assembly like a card), else the set's general one (moment `off-the-record`), else none. It
is shown as cut, a sticker on a transparent ground `persona.pair_px` wide (200 by default) and sent at twice that,
above the lines rather than beside them, so a phone does not squeeze them into a column. "The week" holds the topics: the title, the
dialogue line by line with each speaker's name, then its stories in the order they arrived, each its headline
before the same source line a daily story has — so a reader knows which link is which story. "Also worth a look" lists the rest, then "Off the record · <topic>"
follows with its lines, and both signatures close the edition. The plain-text twin carries the same order. The
census line adds `weekly: 5 topics (7 stories, 2 late) · summaries 5, 190 words · also 5 (2 late) · dialogue 13
lines, 370 words · off the record: <topic>, 4 lines (pair.<id>)` (and `images 4/5 (…)` with pictures per topic, and
`since then: …` and `web: …` when they run),
and names what the code dropped; the kept record holds the listed stories as
`weekly.also`. A public example beside the daily one:
`configs/briefings/example_weekly.json`, written by Dot and Dash.

## The week ahead

A sender in section `week_ahead` publishes dated items for the coming days. The briefing reads the newest such
issue of the last seven days, and its sections name that issue ("from <newsletter> of <date>"):

- **its preview** is written only in the first issue after it arrived;
- **an item dated on the issue's day** reappears under *Today*;
- **an item that a story of the window followed** reappears under *What came of it*. A story follows an item
  when its similarity to the item is at or above `follow_up_threshold` (default 0.5). That is lower than the
  match threshold on purpose: a preview and the report of what happened share a subject, not a wording. Measured
  on one week's pair, a rate-decision preview and the story of the decision were 0.585 alike and the next story
  0.257; at the match threshold of 0.6 no item found a follow-up for a whole week. Each line carries the item's date, the
  item, what came of it, and the follow-up's newsletter and day: `Tue 1/12 · Border crossings close → closed
  for six months (Wire, Wed 2/12)`. The model writes the result from the follow-ups only, and copies their
  source label.

  Nothing is looked for as a follow-up while the week-ahead issue is fresh, that is, in the issue whose window
  holds it. The same day's newsletters preview its items, and a preview is not an outcome; the first test issue
  printed exactly that. Later, the instruction takes an outcome only for an item whose date lies before the
  issue date, and only when the follow-up reports what happened.

## The run

`core/digest/briefing_job.py` runs one issue:

1. select;
2. write;
3. render;
4. keep the rendered HTML under `<output_dir>/<briefing_id>/`, whether it is sent or not, with the selection
   beside it as JSON: every story with its source, tag and link, the episodes, the week-ahead items with their
   follow-ups. A question about an issue later is answered from there;
5. send.

- **Days off.** `skip_dates` lists dates without an issue, in the briefing's own zone (a public holiday). On such
  a date the scheduled run sends nothing and spends nothing; a preview and a send with `--force` still work. The
  day has no slot, so the next issue's window reaches back over it to the last day that had one: the issue after
  Christmas covers the holiday too.
- **Once a day.** The issue date of the last send is recorded beside the issues. A restart inside the slot, or
  a second run the same day, does not send again. A send with `--force` does.
- **An issue always goes out.** The answer is paired with the selection by the index each story carries, never
  by position, so a story the model left out loses only its own text: it is shown with its own headline and the
  first sentence of its facts. The first test week lost a whole issue to an answer with four top texts for five
  stories. A call that fails twice (no answer, a timeout, an answer outside the schema) leaves an issue made of
  headlines and facts, with a line saying the writing call did not answer. A window without a newsletter story
  makes no call and sends what it has (tech, week ahead, "From the feeds") with a line saying the mail intake
  may be stuck. Only a window with nothing at all is skipped.
- **A word budget.** The instruction asks for `max_words`, and the model counts loosely. An issue whose prose
  runs past `refuse_over_words` is written once more; if the second answer is still too long, the shorter of the
  two goes out and the census notes it. Source lines, tags and links are not counted.
- **Every cost counted.** A refused answer is paid for all the same; its cost is in the census and in
  `cost_log`.

Every run logs one census line, whether or not anything went out, after a stage line each for matching,
writing and sending:

```
[BRIEFING] daily 2026-12-01 · 38 stories · 5 top (4 on beat, 2 flagged) · 5 more · 2 tech · week ahead 9
(2 followed up) · 6 episodes, 3 unconfirmed · 1 shown recently, left out · 412 words · $0.0121 · mood calm
(emotes.coffee), outro 24 words · match 41.2s · episodes 3.0s · week_ahead 0.4s · write 21.5s · sent 1
```

A day off reads `daily 2026-12-25 · skipped: a day off (skip_dates) — the next issue covers it`.

**The kept issues, read remotely.** `GET /v1/briefings/{briefing_id}/issues?from=&to=` lists a briefing's kept
files, newest first, and `GET /v1/briefings/{briefing_id}/issues/{name}` serves one, the page or its selection.
Both sit behind the grant `briefings:<briefing_id>`, because an issue carries newsletter content. Only files of
the issue pattern are listed, and only a listed file is served.

## Schedule and process

Each enabled briefing is a cron job in the engine's one scheduler (`core/alerts/weekly_scheduler.py`). It runs
on its own weekdays, hour and minute, in its own time zone, so an issue at 06:00 stays at 06:00 across daylight
saving. A date in `skip_dates` has no issue (above). The job does not depend on Telegram.

It runs only in the process that runs the workers. That process holds the journal's run lock, so a second,
API-only process on the same journal never sends the same issue again. A briefing that does not assemble is
logged and left out, and it never stops the engine. It fails to assemble when:

- there is no outbound account;
- there are no recipients;
- the template is missing;
- its model is outside `llm.allowed_models`.

A missed slot is not caught up. An engine that is down at the slot's time, and stays down for more than an
hour, skips that issue. The next issue's window starts at the previous slot, so it covers only its own period.

**Several recipients.** `recipients` is a list. Each recipient gets a copy of their own, addressed to them
alone and with its own Message-ID, all in one SMTP session, so nobody on a list sees another address. A refused
address is counted and the others still get theirs. A session that fails part-way, at a sending quota for
example, stops there, and the census counts the recipients it did not reach (`sent 2, 1 not reached: …`). An
issue that reached anyone counts as the day's issue, so a rerun never sends twice to those it reached; a send
with `--to` reaches the others. A consumer mailbox caps its sending (Gmail: about 500 recipients a day). A
larger list needs a sending service, which would be a second implementation of the one method the job calls,
`MailDelivery.send(recipients, subject, text, html)`.

## Configuration

One file per briefing, `briefings/<id>.json`, through the three layers (`docs/development/user_configs_overrides.md`):

| Layer | Holds |
|---|---|
| `configs/briefings/` | the public templates `example.json` and `example_weekly.json` (the Saturday edition), disabled |
| the private layer | a deployment's own briefing: its newsletters and their sections and priorities, the labels in its language, its instruction family, its threshold |
| `user_configs/briefings/<id>.json` | the machine's switch (`enabled`) and its `recipients` |

Every fixed word the issue prints is a label, so an issue reads in the deployment's language. A label that
is not named keeps its English default. `match_threshold` is declared. It is best calibrated by a judged
sample on the deployment's own corpus, as `story_matching.md` describes. The week-ahead follow-up has its own
`follow_up_threshold` (above); the memory across issues uses the match threshold and `repeat_days`. `skip_dates`
and `persona` (`enabled`, `name`, `role`, `card`, `assets`, `picture_px`, `sign_off_px`, `pair_px`, `scenes`,
`scenes_per_week`, and `co`: `enabled`, `character`, `name`, `role`, `card`, `field_reports_per_week`,
`field_reports_apart`, `handover`, `report_label`, `story_marks`) are the deployment's; `co` is off by default and in the public example. `format` (`daily` by default, or `weekly`) and
`weekly` (`topics`, `daily_briefing`, `personal_topics`) make a briefing the Saturday edition.

Delivery uses `outbound_mail` in `app_config.json` (`core/digest/mail_sender.py`): STARTTLS on the submission
port, credentials from the machine's overlay, or `from_mailbox` to sign in with one mail source's account.

## Running it by hand

```
python -m finiexragengine.cli.briefing_cli --briefing <id>                       # preview: render to a file
python -m finiexragengine.cli.briefing_cli --briefing <id> --send                # to its recipients, once a day
python -m finiexragengine.cli.briefing_cli --briefing <id> --send --to <address> # a test send, not recorded
python -m finiexragengine.cli.briefing_cli --briefing <id> --send --to <address> --co-report   # with a field report
```

`--co-report` opens the second correspondent's field report for that run whatever this week's count — for a preview
or a test send only, never with the configured recipients; the census marks it `forced` and the count never reads
it.

Every run spends one writing call, or two when the first answer runs long. The CLI prints the census, the
issue's file and the spend.

## What it does not do

- It changes no pipeline's evidence. It reads articles, mails and envelopes, never prices, and no pipeline
  configuration, so no fingerprint moves.
- It shows no article photos. An image is a logo, a flag or a portrait chosen by rule (Bold and images), or the
  mascot.
- The follow-up threshold rests on one measured pair, not on a judged sample.
