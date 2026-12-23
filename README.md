# simplenote-daily-todo

[![CI](https://github.com/tsubery/simplenote-daily-todo/actions/workflows/ci.yml/badge.svg)](https://github.com/tsubery/simplenote-daily-todo/actions/workflows/ci.yml)

**A fresh Simplenote to-do list every morning, built for the day, with yesterday's list archived.**

Every night at 3am a GitHub Actions job:

1. **Archives** yesterday's note in [Homefolder](https://homefolder.ai) as
   `life/todo/archive/simplenote.2026-12-15.txt`: a plain-text diary of what you checked off, one file per day.
2. **Rebuilds** the note from `life/todo/template.txt`, keeping only what applies to the new day.
   Weekday chores skip weekends and trading tasks skip market holidays.
3. **Carries over** the tasks you added on your phone and haven't checked yet.
4. **Adds one-off tasks** that other tools dropped into `life/todo/inbox`.

Your list lives in plain files you own. Any assistant or app you give a Homefolder token to can read your
history ("how often did I exercise in November?") or edit tomorrow's template, without access to anything else.

- **Zero dependencies:** Python 3.10+ standard library only.
- **Safe by default:** It changes nothing unless it finds exactly one tagged note and a template. Archived
  days are immutable, and a rerun never replaces a snapshot.
- **Private logs:** The log shows counts, never task text, because Actions logs of public repositories are public.
- **Easy to hack on:** End-to-end tests against fake Simplenote, Homefolder and market-calendar APIs, and an
  [llms.txt](llms.txt) that gets your coding assistant up to speed.

## Quick start

Preview what the list would look like on a given day, offline, with the example template:

```sh
pip install git+https://github.com/tsubery/simplenote-daily-todo
simplenote-daily-todo preview examples/template.txt --date tomorrow --market-open no
```

The nightly job needs the [setup](#setup) below.

## The template

```markdown
// Lines starting with // are comments and never reach the note.
# Today

- [ ] Exercise
- [ ] Vitamins

// weekday-only
## Work
- [ ] Plan the day
- [ ] Inbox zero

// market-open
## Markets
- [ ] Check positions before the open

## Errands
- [ ] Groceries
// weekday-only
- [ ] Call the bank
  - [ ] Bring ID
```

The template is the note itself, in Markdown, plus comments:

- **Comments:** A line whose first non-blank characters are `//` is a comment.
- **Tags:** Tags are words in a comment, so `// weekday-only: the office is closed on weekends` works. Any
  tag word in a comment counts, including inside a sentence. Case doesn't matter, and a near miss such as
  `weekdays-only` logs a warning instead of being silently ignored.
  - Consecutive comment lines add up, and all their tags must match.
  - A blank line between a comment and its line cancels the tags, with a warning.
- **Scope:** A tag on a heading covers its whole section, up to the next heading of the same or higher
  level. A tag on any other line covers that line and every line indented under it.

| Tag            | Keeps the line on                                                                          |
|----------------|--------------------------------------------------------------------------------------------|
| `weekday-only` | Monday to Friday                                                                           |
| `market-open`  | days with a regular NYSE session (early closes count), from [FinCal API](https://fincalapi.com) |

If FinCal can't be reached, `market-open` items are kept and the run fails after updating the note, so you
get an email but still get a fresh list. Tags live in [`tags.py`](src/simplenote_daily_todo/tags.py): a new
rule is one entry.

**Carry-over:** An unchecked task in yesterday's note whose text isn't anywhere in the template is added to the
end of the new note, under `## One-off`, with its indented lines. Template tasks never carry over, even ones filtered out today.
Checked tasks are dropped. The archived snapshot keeps them.

Try a template locally before uploading it:

```sh
simplenote-daily-todo preview template.txt --date 2026-12-19 --market-open no
simplenote-daily-todo preview template.txt --date tomorrow --previous yesterday.txt   # FINCAL_API_KEY for market-open
```

## The inbox

Any tool with `create` on `life/todo/inbox` can put a task on the next list: a phone automation, a script or an
assistant. It doesn't need to be able to read your list. A task is one JSON file:

- **Carry-over:** The task goes under the `## One-off` heading and carries over until you check it, like one you typed.
- **Delivery:** Once the task is on the list, its file becomes final (immutable) and isn't read again. Files are never
  deleted.
- **Names:** Any `.json` name works. A stable `<source>.<id>.json` makes it safe for the writer to retry.
- **Repeats:** A task whose text is already on the list isn't added twice.
- **Problems:** An inbox the token can't read, or an invalid file, never blocks the daily list. The run fails after
  updating the note, so you get an email.

Leave `final` off when writing a task: a final file counts as already delivered.

## Setup

### 1. Simplenote

Add the tag `daily-todo` to your to-do note and make sure no other note has it. Then create a token. You need
Node.js 22+ for this one-time step:

```sh
npx -y @automattic/simplenote-mcp setup
```

Choose the API provider and complete the email-code login. Copy the `token` value from `auth.json`
(`~/.config/simplenote-mcp/` on Linux, `~/Library/Application Support/simplenote-mcp/` on macOS,
`%APPDATA%\simplenote-mcp\` on Windows). Treat it like a password.

### 2. Homefolder

1. **[Approve a token for simplenote-daily-todo](https://homefolder.ai/dashboard/permissions/request?name=Simplenote+daily+todo&authorization_details=%5B%7B%22type%22%3A%22homefolder_folder%22%2C%22folder%22%3A%22life%2Ftodo%22%2C%22actions%22%3A%5B%22list%22%2C%22read%22%2C%22create%22%2C%22modify%22%5D%7D%2C%7B%22type%22%3A%22homefolder_folder%22%2C%22folder%22%3A%22life%2Ftodo%2Farchive%22%2C%22actions%22%3A%5B%22list%22%2C%22read%22%2C%22create%22%2C%22modify%22%5D%7D%2C%7B%22type%22%3A%22homefolder_folder%22%2C%22folder%22%3A%22life%2Ftodo%2Finbox%22%2C%22actions%22%3A%5B%22list%22%2C%22read%22%2C%22modify%22%5D%7D%5D)**.
   It requests `list`, `read`, `create` and `modify` only on `life/todo` and `life/todo/archive`, and `list`,
   `read` and `modify` on `life/todo/inbox`.
   Modify allows replacing, finalizing or deleting provisional documents. Archived snapshots are final.
   Approving it creates the folders and shows the token once.
2. Upload your template, starting from [examples/template.txt](examples/template.txt) if you like:

   ```sh
   curl -X PUT "$HOMEFOLDER_ORIGIN/v1/documents/life/todo/template.txt" \
     -H "Authorization: Bearer $HOMEFOLDER_TOKEN" -H "Content-Type: text/plain; charset=utf-8" \
     --data-binary @template.txt
   ```

   Or ask an assistant connected to Homefolder over MCP to edit it for you.

To use another folder, run `simplenote-daily-todo homefolder-link --folder some/where` and set the
`HOMEFOLDER_FOLDER` variable.

### 3. GitHub Actions

Fork or copy this repository. Under **Settings → Secrets and variables → Actions**, add these secrets:

| Secret              | Value                                                        |
|---------------------|--------------------------------------------------------------|
| `SIMPLENOTE_TOKEN`  | the Simplenote token                                         |
| `HOMEFOLDER_ORIGIN` | your tenant origin, e.g. `https://you.homefolder.ai`         |
| `HOMEFOLDER_TOKEN`  | the Homefolder token                                         |
| `FINCAL_API_KEY`    | a free key from [fincalapi.com](https://fincalapi.com), only needed for `market-open` |

Optional variables: `SIMPLENOTE_TAG` (default `daily-todo`) and `HOMEFOLDER_FOLDER` (default `life/todo`).

[`daily.yml`](.github/workflows/daily.yml) runs at 3:07am America/Chicago. To use another timezone, change both
`timezone:` and `TZ` in it. Test with **Actions → Daily → Run workflow**, first with *dry run* ticked.

## Output

```
life/todo/template.txt                      # you write it; read every run
life/todo/inbox/phone.passport.json         # other tools write it; final once it was on a list
life/todo/archive/simplenote.2026-12-15.txt # one per day, final (immutable)
```

Snapshots hold the note exactly as Simplenote had it: Markdown with `- [x]` for checked tasks.
[`schemas/datasets.json`](schemas/datasets.json) describes these files (folder, name pattern, finality) for tools
and LLMs that read the archive without running anything.

## Behaviour

- **Dates:** The run archives the day that ended 12 hours ago and builds the list for the day after. At 3am
  that means yesterday's list is archived and today's list is built. `run --day YYYY-MM-DD` picks the day explicitly.
- **Order:** The run reads the template, finds the note and computes the new list before writing anything.
  The snapshot is written first, then the note, then inbox tasks are marked delivered.
- **Reruns:** The snapshot is created with `If-None-Match: *` and `Final: true`. A rerun keeps the first
  snapshot rather than archiving an already rebuilt list, and an unchanged note isn't written again.
- **Note fields:** Note fields the tool doesn't use (pinned, markdown, sharing) are preserved.
- **Exit codes:** `0` means done. `1` means the note is updated, but the market calendar was
  unreachable or something was wrong with the inbox. `2` means stopped:
  with no template, not exactly one tagged note, or a rejected token, nothing was written.

## Development

```sh
pip install -e '.[test,coverage,lint]'
python -m unittest discover -s tests
coverage run -m unittest discover -s tests && coverage report   # CI fails below 85% branch coverage
ruff check .
```

The end-to-end tests run the CLI against one local server faking Simplenote, Homefolder and the market
calendar. `run --dry-run --print` reads your real note and template and prints the new list without
writing anything. `--debug` logs every request, but never tokens or note text. CI runs lint, then the tests on Python 3.15 against the installed package with the coverage
gate; Dependabot keeps the pinned tools and actions current. `schemas/` is generated: after changing what
is written, run `PYTHONPATH=src python3 tools/generate_schemas.py`, and the tests check the end-to-end
output against it. [llms.txt](llms.txt) maps the code, its invariants and its output for coding
assistants, and is useful to people too.

## License

[MIT](LICENSE)
