# The example mascot set

Two characters a briefing can be written by — **Dot**, the lead, and **Dash**, the second correspondent — drawn by
program (`python -m scripts.mascot.example_set`), MIT like the engine. They are here so that a persona works for
anyone who clones the repository; a deployment points `persona.assets` at a set of its own in the same format.

```json
"persona": {
  "enabled": true, "name": "Dot", "role": "Example correspondent",
  "card": "assets/example_mascot/CARD_DOT.md", "assets": "assets/example_mascot",
  "co": {"enabled": true, "character": "dash", "role": "Example field correspondent"}
}
```

The briefing needs an instruction that explains both: `"prompt_version": 12` of the public family (`prompts/briefing/`;
v10 is enough for Dot alone).

## The format

`index.json` is everything the engine reads; the pictures are PNGs on a transparent ground, any size (each is shown
as a round portrait).

| Key | What it says |
|---|---|
| `persona` | `id` — the character that writes the issue when no other is named; `name` |
| `characters` | per id: `name`, `card` (a Markdown file in the set — the instruction reads it), `palette` (the second colour marks the character, e.g. the bar of a field report) |
| `vocabulary.tone` | the emotions grouped `positive`, `neutral`, `concerned` — the fallback when an emotion has no picture |
| `assets[]` | one entry per picture: `id`, `file`, `category` (`emote` is what a briefing chooses from), `character`, `emotion` (the closed list: joy, playful, confident, grateful, amused, calm, pensive, determined, unsure, serious), `moment`, and `sha256` (counted at boot) |

The moments a briefing reads:

| `moment` | Used for |
|---|---|
| `morning` · `greeting` · `default` | the byline, in that order of preference, for the issue's emotion |
| `sign-off` | the signature under the closing lines — one per character |
| `on-location` | the second correspondent's field report; an entry may name a `place` ("Tokyo") — shown when the report comes from there — or a `weather`, which keeps it out of the fallback |
| any other, e.g. `data-centre` | a scene, when `persona.scenes` names it |

A set is checked when the briefing is assembled: a missing card, an unknown character, no `on-location` or
`sign-off` picture for the second correspondent, or a scene without a picture refuses the briefing and says which.
