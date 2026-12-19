# Generation brief — the Finiex mascot, round 2

**For the image generator.** Attach the three reference images from `sources/` with this brief. They show
the character as it exists; everything below adds poses and backgrounds to it and must look like the
same character drawn by the same hand.

Each **sheet** below is one request and one image. Do them in the order given (priority 1 first). The
images are cut apart by a program, not by hand, so the technical rules are strict: they are what makes
the cutting work.

## 1 · The character (keep exactly)

- A friendly robot, shown as a **bust** (from the antenna tips to mid-chest) unless a sheet says otherwise.
- Head: white rounded helmet with a **blue top** (`#0172d4`, glossy highlight); two thin white
  **antennae**; large over-ear **headphones**, white with **cyan rings** (`#35c2f3`).
- Face: a black **visor**; eyes and mouth are **glowing cyan** (`#35c2f3`) simple shapes: rounded bars for
  open eyes, arcs for closed or smiling eyes, one curved line for the mouth. The emotion lives only in
  these shapes.
- Body: white chest plate, **red shoulder pads** (`#f03434`), dark navy joints and neck (`#06142b`);
  white gloved hands with four fingers.
- Style: thick dark outline everywhere, flat cel shading with one shadow tone, small white highlights; no
  realistic texture, no 3-D rendering look.
- Palette, and nothing outside it except a sheet's named exceptions: navy `#06142b`, blue `#0172d4`,
  cyan `#35c2f3`, red `#f03434`, silver `#c5cfe2`, white.

## 2 · Technical rules for every sheet

1. **Background:** transparent if you can; otherwise flat pure white `#FFFFFF`. No floor shadow, no
   gradient, no vignette, no texture, no frame.
2. **Closed outline:** every figure is enclosed by its dark outline on all sides. A bust ends at the
   bottom in a **straight horizontal cut that carries the outline too**; white parts of the figure
   (helmet, chest, gloves) never touch the white background without an outline between them.
3. **Spacing:** at least **64 px** of empty background between any two figures and between a figure and
   the image border. A figure's small marks (sparkles, a question mark, "z" letters, motion lines) stay
   within 40 px of their own figure and at least 64 px from any other.
4. **One scale:** within a sheet, all heads have the same width (± 5 %), all busts the same framing, the
   head upright and centred in its cell.
5. **No text** — no labels, captions, numbers, logos or watermarks, unless an item asks for it.
6. **Order:** left to right, then top to bottom, exactly as listed. Files are named by position.
7. **Format:** PNG at the size given for the sheet.

## 3 · The sheets

### Sheet A · background plates (priority 1) — 1024 × 1024, a 2 × 2 grid
Empty round plates in the style of the existing round avatar (the one that winks in front of
candlesticks): a **navy disc** (`#06142b` at the rim, lighter blue towards the centre), a **blue ring**
(`#0172d4`, about 3 % of the diameter), faint **candlestick bars** behind. **No figure, no text.** Keep
the lower middle third calmer (fewer, fainter bars): a figure will be placed there by a program.
1. `plate.calm` — bars level, cyan-blue, gentle.
2. `plate.up` — bars rising from left to right, cyan, a little brighter.
3. `plate.down` — bars falling from left to right; the falling candles in red (`#f03434`), muted.
4. `plate.night` — bars dim, a thin crescent moon and two or three small stars, for a quiet day.

### Sheet B · missing emotions (priority 1) — 1536 × 1024, a 4 × 2 grid of busts
1. `emotes.worried` — eyes slanted down at the inner ends, a small wavy mouth, one hand at the collar.
   For a falling market. Concerned, not panicking.
2. `emotes.surprised` — eyes as large round rings, a small round mouth, both hands raised slightly
   with open palms. For a sudden move.
3. `emotes.side-eye` — one eye a flat tilted line (a raised-eyebrow look), a half smile on one side.
   The dry remark at the end of a briefing.
4. `emotes.sleepy` — both eyes closed arcs, a tiny relaxed mouth, two small "z" marks above the head.
   A quiet day.
5. `emotes.chart-up` — holds a small card at chest height showing a **rising arrow** in cyan; content
   smile.
6. `emotes.chart-down` — holds a small card showing a **falling arrow** in red; calm, slightly concerned
   face.
7. `emotes.shrug` — both hands raised palms up, neutral smile, **at the same scale as the others** (the
   first round drew it smaller).
8. `emotes.serious` — focused eyes (flat bars), straight mouth, arms crossed. Concentration, not anger.

### Sheet C · the journalist (priority 2) — 1536 × 1024, a 3 × 2 grid of busts
He writes the briefing; these show him at work.
1. `emotes.reading` — reading a folded newspaper held in both hands, eyes on it.
2. `emotes.writing` — writing on a small notepad with a pen.
3. `emotes.typing` — typing on a laptop seen from the side (screen away from the viewer, no logo).
4. `emotes.listening` — one hand on a headphone cup, eyes closed, listening.
5. `emotes.chart-screen` — pointing at a small screen beside him showing a line chart (no numbers).
6. `emotes.and-finally` — one hand raised, index finger up, a small knowing smile: "and finally …".

### Sheet D · head-only icons (priority 2) — 1024 × 1024, a 2 × 2 grid
For 16–32 px (favicon, chat bubble). **Head only**, no body, drawn **simpler**: thicker outline, no
small highlights, the visor and the headphones only, features larger than on the busts.
1. `icon.smile` 2. `icon.wink` 3. `icon.worried` 4. `icon.surprised`

### Sheet E · the full figure (priority 3) — 1024 × 1536, one figure
`full.wave` — the **whole body** standing, legs included, one hand waving, a friendly smile. Simple
robot legs and feet in the same style (white plates, navy joints). For a landing page and a help panel.

### Sheet F · wide plates (priority 3) — 1536 × 1024, two plates stacked
Rectangular versions of sheet A's look, each **1536 × 480** with rounded corners, empty, no text:
1. `banner.calm` 2. `banner.up`
The **left third** stays calm (a figure goes there), the bars run across the right two thirds.

## 4 · Manifest (machine-readable)

```json
{
  "round": 2,
  "character": "same as the three reference images",
  "palette": ["#06142b", "#0172d4", "#35c2f3", "#f03434", "#c5cfe2", "#ffffff"],
  "rules": {"background": "transparent or #FFFFFF flat", "outline": "closed, bust bottom cut outlined",
            "gap_px": 64, "mark_reach_px": 40, "scale": "same head width ±5 % per sheet", "text": "none"},
  "sheets": [
    {"sheet": "A", "priority": 1, "size": [1024, 1024], "grid": [2, 2], "items": [
      {"id": "plate.calm", "category": "plate", "trend": "flat"},
      {"id": "plate.up", "category": "plate", "trend": "up"},
      {"id": "plate.down", "category": "plate", "trend": "down"},
      {"id": "plate.night", "category": "plate", "trend": "quiet"}]},
    {"sheet": "B", "priority": 1, "size": [1536, 1024], "grid": [4, 2], "items": [
      {"id": "emotes.worried", "emotion": "unsure", "tone": "concerned", "moment": "market-down"},
      {"id": "emotes.surprised", "emotion": "surprised", "tone": "concerned", "moment": "sudden-move"},
      {"id": "emotes.side-eye", "emotion": "amused", "tone": "positive", "moment": "dry-remark"},
      {"id": "emotes.sleepy", "emotion": "calm", "tone": "neutral", "moment": "quiet-day"},
      {"id": "emotes.chart-up", "emotion": "joy", "tone": "positive", "moment": "market-up"},
      {"id": "emotes.chart-down", "emotion": "serious", "tone": "concerned", "moment": "market-down"},
      {"id": "emotes.shrug", "emotion": "unsure", "tone": "concerned", "moment": "mixed-news"},
      {"id": "emotes.serious", "emotion": "serious", "tone": "concerned", "moment": "focus"}]},
    {"sheet": "C", "priority": 2, "size": [1536, 1024], "grid": [3, 2], "items": [
      {"id": "emotes.reading", "emotion": "calm", "moment": "reading"},
      {"id": "emotes.writing", "emotion": "calm", "moment": "writing"},
      {"id": "emotes.typing", "emotion": "determined", "moment": "working"},
      {"id": "emotes.listening", "emotion": "calm", "moment": "listening"},
      {"id": "emotes.chart-screen", "emotion": "confident", "moment": "explaining"},
      {"id": "emotes.and-finally", "emotion": "playful", "moment": "sign-off"}]},
    {"sheet": "D", "priority": 2, "size": [1024, 1024], "grid": [2, 2], "items": [
      {"id": "icon.smile"}, {"id": "icon.wink"}, {"id": "icon.worried"}, {"id": "icon.surprised"}]},
    {"sheet": "E", "priority": 3, "size": [1024, 1536], "grid": [1, 1], "items": [
      {"id": "full.wave", "emotion": "joy", "moment": "greeting"}]},
    {"sheet": "F", "priority": 3, "size": [1536, 1024], "grid": [1, 2], "items": [
      {"id": "banner.calm", "trend": "flat"}, {"id": "banner.up", "trend": "up"}]}
  ]
}
```

Note for the set: `surprised` is a new emotion (the first round had none). It joins the closed list
under the tone `concerned` once the sheet is cut.
