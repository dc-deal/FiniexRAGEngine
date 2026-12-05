# Config Layers (`configs/` → `configs_private/` → `user_configs/`)

Configuration is resolved across three layers, lowest first:

| Layer | What it is | Versioned |
|---|---|---|
| `configs/` + `prompts/` | the **public reference** — a complete, working system for anyone who clones this repository | here, publicly |
| `configs_private/` | **our business configuration** — pipelines, source sets and prompts we do not publish | its own private repository, identical on every machine |
| `user_configs/` | **this machine** — secrets, switches, local experiments | nowhere (gitignored, per machine) |

Every tracked config can be overlaid by a gitignored local file under `user_configs/` —
the place for secrets, machine-specific switches, and local experiments. The tracked
files in `configs/` stay the shared defaults; the override layer is deep-merged on top
at load, per machine, and is never committed.

## The private layer (`configs_private/`)

Why it exists: this repository is public and carries the engine, not our use of it (engineering_rules.md, *What
gets published*). The private layer is where our own pipelines, prompts, source sets and calibration
results live — a private git repository checked out at `configs_private/` and gitignored by this one.

```
configs_private/
  pipelines/<id>.json      a COMPLETE private pipeline — or, named like a tracked file, an overlay onto it
  source_sets/<id>.json    the same for source sets
  prompts/<family>/<family>_v<N>.md   private prompt families and versions
  tests/                   its own suite: python -m pytest configs_private/tests -q
```

- **A file named like a tracked one is an overlay** — deep-merged onto it exactly like a
  `user_configs/` overlay, before the machine's overlay. **A new name is a complete definition.**
- **The machine overlay applies last, on top of either** — a private pipeline's shadow variant can be
  switched off on one machine with the usual `{"sub_pipeline_id": …, "enabled": false}`.
- **Nothing is shadowed silently:** the same pipeline or source-set id from two files, or the same
  prompt version in two layers, refuses to boot (`ConfigurationError`, exit 2).
- **A prompt may continue a family in the private layer** (`v1` public, `v2` private) — versions are
  files, and a version lives in exactly one layer.
- **Visible at boot:** `[OVERRIDE] configs_private/pipelines/<id>.json · …` for a private overlay,
  `[CONFIG] <id> · … · private` for a private pipeline, and `/v1/build` reports `private_commit`.
  The public `/v1/health` names private workers `eval:private-N` / `ingest:private-N`.
- **The public suite never loads it** (`tests/conftest.py` points it at an empty directory), so a
  clone without the layer and our machines run the same tests. The layer's own suite runs from the
  engine checkout and loads through the real factories.
- **Deploy:** `git -C configs_private pull` beside the main pull. On a service running as
  LocalSystem, add the directory to git's `safe.directory` like the main checkout, or `/v1/build`
  reports `private_commit: null`.
- **A private source set reaches every pipeline unless it says otherwise.** Retrieval is
  corpus-wide, so a private set's feeds enter the evidence of the public reference pipelines too —
  without moving their fingerprints. Give such a set `"scope": "declared"` and only the pipelines on
  it retrieve its articles (`docs/architecture/retrieval_policy.md`, "Corpus scope"); the boot log
  says so per set (`[SCOPE] …`). A set only to be **kept** — ingested now, read by no pipeline until a
  measurement says otherwise — takes `"scope": "collect"` (#137).

## What can be overridden

| Override file | Base file | Typical use |
|---|---|---|
| `user_configs/app_config.json` | `configs/app_config.json` | secrets (telegram token, the outside check's `monitoring.heartbeat_url`, an e-mail source's `mail.mailboxes.<id>.account` / `app_password`), outbound mail (`outbound_mail.host` plus `username` / `password` / `sender`, or `from_mailbox` to sign in with one mail source's account — off while `host` is empty), budgets, `llm.allowed_models` (admit a `ft:...` model), `llm.base_url` (self-hosted endpoint), `packages.enabled` + `packages.dev_consumers` on the machine that makes the signal packages (`signal_packages.md`; write a consumer's `packages:*` / `receipts:*` grants only once the build that knows them is deployed) |
| `user_configs/pipelines/<id>.json` | `configs/pipelines/<id>.json` | thin a symbol list, flip a model variant off, try a retrieval floor |
| `user_configs/source_sets/<id>.json` | `configs/source_sets/<id>.json` | disable a feed this machine's egress IP cannot reach |
| `user_configs/briefings/<id>.json` | `configs/briefings/<id>.json` or the private layer's | the machine's switch (`enabled`) and `recipients` — a briefing's newsletters, labels and instruction stay in the layer below (`docs/architecture/briefing.md`); the override line names a recipient list by its length only |

**Prompts are deliberately not overridable in place** — a prompt is series-defining
(`prompt_version`); a silent per-machine prompt would fork the score series invisibly. New prompt
families and versions are *added* in the private layer, never substituted for an existing file.

## Start from the template

`user_configs/app_config.example.json` is tracked — the one file in this directory that is. Copy it
to `user_configs/app_config.json` and edit; everything you leave out keeps the tracked default.

It exists because this layer is otherwise **invisible to a fresh clone**: `user_configs/` is
gitignored, so someone who has just cloned the repository sees no evidence that it is where tokens,
`journal_names`, budgets and per-report windows belong. The template is that evidence, and a test
keeps it loadable as the schema moves, so it cannot rot into something a newcomer discovers on their
first boot.

Two properties make a credential-shaped example safe to track:

- **every token carries `"active": false`**, so the file grants nothing even if it is loaded by
  accident. A copy in which every token is still inactive refuses to boot — the intended, actionable
  failure rather than an engine serving with no credentials;
- **the `journal_names` keys are deliberately not twelve lowercase hex characters**, so they cannot
  match a real journal fingerprint. A mapping copied without editing resolves nothing and reports
  `unknown`, instead of labelling whichever database it meets as `production`.

Note what the template does *not* carry: the `pipelines/` and `source_sets/` overlays. Those are
per-file copies of a tracked constellation or source set, so the thing to start from is the tracked
file itself.

## Merge semantics

One merge, one place: `configuration/config_merge.py`. An override file states **only
what it changes** — everything else is inherited from the base.

- **Nested dicts merge recursively** — `{"llm": {"budget_usd": 5}}` touches one leaf.
- **Plain lists and scalars replace wholesale** — `symbols`, `keywords`,
  `allowed_models`: stating the list means stating *all* of it.
- **Id-keyed lists patch by id** — `models` (by `sub_pipeline_id`) and `sources` (by
  `source_id`): a matching item is patched in place, a new id is appended, untouched
  base items are kept. So one variant flips off without restating the whole array:

```json
// user_configs/pipelines/crypto_sentiment.json
{
    "llm": {
        "models": [
            { "sub_pipeline_id": "4o_enhanced", "enabled": false }
        ]
    }
}
```

## Load paths — there is exactly one per surface

- `AppConfigManager()` merges `user_configs/app_config.json` automatically on
  construction (Pydantic validates the *merged* result — a malformed override fails loudly).
- `AppConfigManager.build_pipeline_registry()` / `build_source_set_registry()` /
  `build_briefing_registry()` are the **only** ways to load constellations, source sets and briefings. Call sites must never assemble a
  registry themselves — four CLIs once did and silently dropped the override merge. The
  raw registry constructors remain for tests only.

## The override layer is part of the signal's provenance (ISSUE_85)

Every envelope carries a `config_fingerprint` computed from the **merged** configuration with
the source set **resolved** — so what this layer changes travels with the data instead of
living only in the operator's head. Two of the overrides this project actually runs disable
feeds, which is precisely the kind of change that shifts scores while every other provenance
field stays byte-identical.

Four consequences worth knowing before someone "fixes" one of them:

- **A fingerprint is machine-specific, and that is correct.** The server and a dev container
  carry different overlays, so they produce different fingerprints for the same tracked config.
  It is not a build identifier and must never be turned into one.
- **Operational overrides do not move it.** Timeouts, poll intervals, budgets, logging and
  diagnostics are excluded on purpose — otherwise tuning a timeout would fork a comparable
  series and the marker would be ignored within a week. What is in and what is out (with the
  reason for each) lives in `configuration/config_fingerprint.py`.
- **A feed the engine never builds does not move it (ISSUE_107).** The hashed feed list comes
  from `active_sources()`, so a candidate parked in the tracked catalogue with `enabled: false`
  is provenance-neutral — it cannot have contributed an article. Switching a *running* feed off
  still moves it, which is the asymmetry that makes both halves correct: what changed is what
  was ingested, not what was written down.
- **A config edit only takes effect at the next boot** — for the engine and for the
  fingerprint alike. The fingerprint describes the configuration the process *loaded*, so a
  running engine keeps stamping the truth until it is restarted.

## The startup override report

Every applied override is logged once per process, one line per override file, leaf by leaf:

```
[OVERRIDE] pipelines/crypto_sentiment.json · symbols 8→2 · models[4o_enhanced].enabled true→false
```

- **Old→new per leaf**; string values render as `~changed`/`~added` (prose carries no
  diff signal); more than six leaves collapse to `+N more`.
- **Typo detection:** the Pydantic configs drop unknown keys silently, so a typo'd
  override key would otherwise do nothing without a trace. The report checks each leaf
  against the *validated* merged config and flags misses as `⚠ floor_distanze?`.
- **A flag is never cut by the cap** (2026-09-08), and it leads the line. The cap used to slice in
  file order, so a flag sitting past position five disappeared into `+N more` — the report found
  the defect and then hid it. Production ran that way for weeks: `weekly_report.report_command`
  (a key that belongs on `telegram`, so the override did nothing) was entry sixteen of sixteen, and
  it surfaced only when `/v1/configs/app` was read leaf by leaf. A file full of typos now gets a
  long line, exactly once, which is the correct amount of noise for that many real defects.
- **Gate:** `logging.warn_on_override` in `app_config.json` (default `true`).
- **Boot order:** the app-config report happens before `configure_logging` (the manager is
  constructed first), so it is buffered and replayed into the log once handlers exist. Without
  that it reached only Python's `lastResort` handler — bare on stderr, absent from the rotating
  file, invisible in live mode. Found in a live server log on 2026-08-16.
- `coverage_cli` additionally marks its header with `(+ user override)` when the
  effective pipeline config diverges from the tracked one.

## Reading the overlay from somewhere else (2026-09-08)

The startup report says *that* a leaf moved; `GET /v1/configs/{name}` says what the merge produced.
That closes the gap this whole layer creates: an override is by definition invisible in the
repository, so a machine's real configuration used to be answerable only on the machine.

```
GET /v1/configs/source_sets?id=crypto_news   → documents + overrides + layers
```

Two things it deliberately does not do. It does not re-read the files — the views are built at boot
over the objects the engine loaded, so the answer describes the running process rather than the
current disk. And it does not publish secrets: the four credential leaves are masked by policy, and
the *override entries* pass the same projection, because `user_configs/app_config.json` is exactly
the file the bearer tokens and the bot token live in. Contract:
[connect_contract.md](../architecture/connect_contract.md).

## Conventions

- **Secrets live only here or in `.env`** — never in a tracked file, never in an issue.
- **A leftover override steers every surface** (API, workers, all CLIs) — delete
  experiments once done; the startup report is the safety net, not the cleanup.
- Overrides are **per-machine state**: the server and a dev container each carry their
  own `user_configs/`, and they legitimately differ.
