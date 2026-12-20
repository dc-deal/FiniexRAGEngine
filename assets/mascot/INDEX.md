# Pip, the Finiex mascot — asset index

**Status:** set `1`, cut 2026-12-19 from three generated sheets. **Name: Pip** (operator, 2026-12-19). The
character is described in `PERSONA.md`; `index.json` beside this file carries the facts below, machine-readable.
The set is published in the engine's repository under `assets/mascot/` and served at `GET /v1/mascot` — the one
copy every application of the park reads.

27 assets · 4.5 MB · every PNG on a transparent ground · palette `#06142b` navy · `#0172d4` blue ·
`#35c2f3` cyan (the face) · `#f03434` red · `#c5cfe2` silver.

## The system

Each asset is described along four axes. Pick by **category** first (where it goes), then by
**emotion** (what the text feels like), then by **moment** (what the text is doing).

| Axis | Closed values | What it answers |
|---|---|---|
| **category** | `avatar` · `hero` · `emote` · `badge` · `brand` | where it goes (folder = category) |
| **emotion** | `joy` `playful` `confident` `grateful` `amused` · `calm` `pensive` `determined` · `unsure` `serious` | the basic feeling on the face |
| **tone** | `positive` · `neutral` · `concerned` (derived from emotion, grouped as in the row above) | the mood of the day, for a quick match |
| **moment** | free, but listed below | the situation it suits: a greeting, the morning, an insight, the sign-off |

Plus per asset: `character` (whose figure it is — `pip`; lettering names none; the index's `characters` lists
each one with its card), `gesture` (what the hands and props do), `use` (a suggestion), `reads_on` (`light`,
`dark` or both), `size`, `source` and the `box` it was cut from.

### Categories

| Category | What it is | Typical use | Size to show |
|---|---|---|---|
| `avatar` | the identity picture — round, candlesticks behind | profile picture, chat bot avatar, the sender of a mail | 40–128 px |
| `hero` | a scene with props, wide | the top of a page, a landing page, an announcement | 200 px and up |
| `emote` | bust, transparent, one emotion | by a text: the briefing's byline and signature (drawn as a portrait on a white disc), a chat reply | **40 px or more** |
| `badge` | an emote on a round blue disc | notification icon, list marker, a status tile | 48–128 px |
| `brand` | the FINIEX wordmark, no figure | headers, footers | by height, 20–48 px |

**Below 48 px the face no longer reads** (checked at 24, 32, 48 and 72 px on light and dark): the visor
face shrinks to a few pixels. For a favicon or a 24 px chat bubble, a head-only crop is still missing
(see Gaps).

## The assets

| id | emotion | tone | moment | gesture | reads on |
|---|---|---|---|---|---|
| `avatar.wink` | playful | positive | identity | wink, candlesticks behind | light, dark |
| `hero.briefing` | joy | positive | briefing | thumbs up, the briefing envelope | light, dark |
| `emotes.happy` | joy | positive | default | smile | light, dark |
| `emotes.smile-alt` | joy | positive | default | smile (second drawing) | light, dark |
| `emotes.thumbs-up` | joy | positive | approval | thumbs up | light, dark |
| `emotes.wave` | joy | positive | greeting | waving hand | light, dark |
| `emotes.idea` | joy | positive | insight | finger raised | light, dark |
| `emotes.wink` | playful | positive | sign-off | wink | light, dark |
| `emotes.cool` | confident | positive | good-day | sunglasses, sparkles | light, dark |
| `emotes.point` | confident | positive | attention | pointing aside | light, dark |
| `emotes.thanks` | grateful | positive | thanks | hands together, eyes closed | light, dark |
| `emotes.laugh` | amused | positive | joke | laughing | light, dark |
| `emotes.content` | calm | neutral | default | arms crossed, eyes closed | light, dark |
| `emotes.coffee` | calm | neutral | morning | mug with a rising chart | light, dark |
| `emotes.present` | calm | neutral | explaining | open palm | light, dark |
| `emotes.tablet` | calm | neutral | working | tablet | light, dark |
| `emotes.watch` | calm | neutral | time | pointing at a watch | light, dark |
| `emotes.thinking` | pensive | neutral | analysis | hand on chin | light, dark |
| `emotes.fist` | determined | neutral | push-on | fist, eyes closed | light, dark |
| `emotes.shrug` | unsure | concerned | mixed-news | both hands up | light, dark |
| `emotes.puzzled` | unsure | concerned | question | hand on chin, question mark | light, dark |
| `badges.thumbs-up` | joy | positive | approval | thumbs up | light, dark |
| `badges.wink` | playful | positive | sign-off | wink, hand sign | light, dark |
| `badges.coffee` | calm | neutral | morning | mug | light, dark |
| `badges.focused` | serious | concerned | working | frown, laptop with a chart | light, dark |
| `brand.wordmark` | — | — | brand | navy letters, red rule | **light only** |
| `brand.wordmark-on-dark` | — | — | brand | white letters, red rule (derived) | **dark only** |

## How a text picks its emote

A writer (a model or a person) names **one emotion** from the closed list for the text it wrote; the
renderer takes the first asset of the wanted category with that emotion, and the `moment` breaks a tie
(`morning` for a morning issue, `sign-off` for an outro). An emotion with no asset in that category falls
back by tone: `positive` → `emotes.happy`, `neutral` → `emotes.content`, `concerned` →
`emotes.thinking`. The renderer chooses; the writer never names a file.

## Rules of use (proposed, not yet decided)

- **Light and dark.** Every asset except the two wordmarks reads on both grounds; the wordmarks come as a
  pair — use the one for the ground. Never recolour a figure.
- **One mascot per surface.** One emote beside a text, not a row of them; the avatar stands for the
  mascot speaking.
- **No mascot on bad news about people.** A disaster, a death or a layoff story gets no grin beside it:
  the emotion follows the text, and `concerned` is the floor, never `amused`.
- The figure is not changed by hand (no added props, no new colours); a new pose comes from a new
  generation round and is cut into this set with its own `id`.

## Gaps for the next generation round

The brief for the next generation round (sheets, technical rules, a manifest) is kept with the generated
sheets, outside the repository; the character is `PERSONA.md`.

1. **Concerned faces:** a worried look for a falling market, and a surprised one for a sudden move. Today
   `concerned` has only `shrug`, `puzzled` and the badge `focused`.
2. **A dry look for the outro:** one raised eyebrow, or a side glance.
3. **Quiet time:** sleepy or a moon, for a quiet day or the weekend.
4. **A chart pair:** the same pose holding an arrow up, and one holding an arrow down.
5. **A head-only crop for 16–32 px** (favicon, chat bubble), drawn simpler: the visor and the
   headphones.
6. **A full figure** for a landing page or the viewer's help panel.
7. **The same scale everywhere:** `emotes.shrug` is drawn smaller than the others.

## Where it comes from

Three generated sheets (a grid of 15 poses, the briefing hero, a brand sheet) in `sources/`, cut by program —
`scripts/mascot/cut_sheets.py`, which needs numpy and scipy (`scripts/mascot/requirements.txt`). `source` and `box`
in `index.json` name the sheet and the region each picture was cut from, so the whole set is cut again with one
command whenever the method improves; `derived_from` marks a picture made from another one (the wordmark for a
dark ground):

```
python -m scripts.mascot.cut_sheets cut --set assets/mascot --check <file.png>      # every picture, again
python -m scripts.mascot.cut_sheets find <sheet.png> --preview <file.png>           # a new sheet's figures
```

A new round is drawn from `GENERATION_BRIEF.md`; `find` numbers the figures of each new sheet and prints their
boxes, which become the new entries of `index.json` with their category, emotion and moment.

Cutting:
1. The figures are separated as connected regions; small marks (sparkles, a question mark) join the nearest
   figure.
2. **Each figure is filled before it is cut** — every white area it encloses (the forehead's highlight, the chest
   plate) belongs to it. A bust whose white chest fades into the white ground has no outline at the bottom, so its
   lowest row is closed with a straight edge first: the sticker's cut.
3. The white ground (every channel ≥ 215) becomes transparent from the border inwards, and only through openings
   wider than 6 px, so a gap in an outline does not let it into the figure.
4. Checked on dark, on magenta (any hole shows at once) and on white: `cut --check`.
