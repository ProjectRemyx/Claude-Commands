---
description: Pre-R1 QA of a built email — Jira/Figma/HTML/test-send checks, writes qa_report_<SegmentName>.pdf and a pre-filled R1 QA Checklist
argument-hint: [project-folder] [--inputs <folder>] [--r1] [--offline] [--no-validate]
allowed-tools: Bash(python:*), Bash(python3:*), Bash(py:*), PowerShell(python:*), PowerShell(python3:*), PowerShell(py:*), Read, Write, Glob, Grep, AskUserQuestion
---

# /qa-email

You are running QA on a finished email build. QA is **read-only**: never edit the build HTML. If you find a fix, describe it in the report; the developer applies it.

Arguments: `$ARGUMENTS`
- First non-flag argument = project folder (default: current directory).
- `--inputs <folder>` → where the QA inputs live (Jira export, Figma PDFs, Inbox Monster exports, test send, screenshots). Repeatable. When given, Step 1 skips the question about where the inputs are.
- `--r1` → write statuses to the **R1** column of the checklist (default: **Dev** column).
- `--offline` → skip all HTTP requests (link redirects, image loads).
- `--no-validate` → don't send the HTML to validator.w3.org. Validation is ON by default: every version is run through the Nu HTML Checker (the same service as validator.w3.org/nu, and it validates the CSS in `<style>` and `style=""` too). It validates the **build HTML from the project folder** (the base versions, i.e. `--html` + every `--version`), not the post-send/Inbox Monster HTML. AmpScript is stripped first. Only **errors** are flagged; errors matching `patterns` in `.claude/scripts/qa/validator_exceptions.json` are listed as known email exceptions. Warnings are ignored except the short `important_warnings` list, which shows as WARN, never FLAG.

Scripts live in `.claude/scripts/qa/`. Deps: `beautifulsoup4 requests pillow pypdf openpyxl`, plus `pymupdf numpy` for the Figma 1:1 checks (`layout` check geometry and the `figma_compare.py` slices). Optional: `playwright` for renders.

## Step 0 — Pick the Python command

Team machines differ: some have `python` on PATH, some only the `py` launcher, some `python3`. Before anything else, try these **in this order** and use the first that exits 0 — it proves both that the interpreter is real (not the Windows Store `python` stub) and that the deps are installed:

```
python  -c "import bs4, requests, PIL, pypdf, openpyxl"
py      -c "import bs4, requests, PIL, pypdf, openpyxl"
python3 -c "import bs4, requests, PIL, pypdf, openpyxl"
```
Use that command everywhere below — every `python …` line in this file means "the command picked here". If one of them runs but fails only on the import, tell the user to run `<that command> -m pip install beautifulsoup4 requests pillow pypdf openpyxl` and stop. If none runs at all, say Python 3 isn't installed and stop.

Then check `<that command> -c "import fitz, numpy"`. If it fails, tell the user to install them (`-m pip install pymupdf numpy`) and stop unless they say to continue without them. Without them the Figma 1:1 geometry and the side-by-side slices can't run, so rows 7 and 13 can only be MANUAL.

Status vocabulary used everywhere: **PASS** (verified), **FLAG** (definite issue), **WARN** (likely issue, a human should look), **MANUAL** (cannot be verified from what I was given — say exactly what's needed), **N/A**.
Never mark PASS on something you did not actually verify. Anything that depends on how a real email client renders is never PASS without an Inbox Monster screenshot of that client.

---

## Step 1 — Find and inventory the inputs

### 1a. Ask where the inputs are

Team members keep QA inputs in different places — the project folder, its `qa/` subfolder, a separate spec-docs folder per job, Downloads, a shared drive. **Never assume a location.** Unless `--inputs` was passed:

1. Glob the project folder and its `qa/` for the inputs in the table below.
2. Ask the user with `AskUserQuestion` (single question, header `QA inputs`) where the Jira export, Figma PDFs and Inbox Monster exports are. Options:
   - **Project folder only** — description lists what step 1 already found there (e.g. “found: build HTML, IM zip; missing: Jira export, Figma PDF”). Mark it `(Recommended)` and put it first only when nothing strongly required is missing.
   - **Another folder** — “I'll type the path (Other)”. The user types it via the automatic *Other* option.
   - **No IM exports yet** — run with what's in the project folder; rendering checks become MANUAL.
3. If the user gives a path, check it exists before using it; if it doesn't, say so and ask again. Accept quoted paths, paths with spaces, `& '...'` PowerShell drag-and-drop strings, and a file path (use its folder). The user may name more than one folder — search all of them.

Search the input folder(s) **non-recursively first**, then one level down. If a pattern matches more than one file (e.g. two Jira `.doc`s, several IM zips), list them and ask which one rather than picking by date.

**Copy, don't move.** Copy the Inbox Monster zip, IM HTML download, `.eml` and loose screenshots into the project's `qa/` (Python `shutil.copy2`, never overwrite an existing file) so the PDF report and the evidence it cites sit together. Read the Jira export and Figma PDFs **in place** — don't copy them. Never delete or modify anything in the user's input folder.

### 1b. Inventory

Glob the project folder and the input folder(s) and report a short table of what was found / missing and which checks are downgraded to MANUAL as a result. Only stop if there is no HTML.

| Input | Where to look | Required? | If missing |
|---|---|---|---|
| Build HTML (with AmpScript) | `*.html` in project root / `build/` | **Yes** | stop |
| Other versions (A/B, segments) | other `*.html` | no | A/B diff skipped |
| Jira export | `*.doc` / `*.docx` / `*.html` from Jira (input folder) | strongly | subject/preheader/URLs/campaign become MANUAL |
| Figma PDF | `*.pdf` in the input folder (same export `/generate-projectmiddle01` uses): the **desktop (640px) and mobile (320px) frames** — two files, or one file with both pages. Pass every one of them with its own `--figma` | strongly | copy diff + 1:1 review become MANUAL; with only one frame, the other mode's 1:1 is MANUAL |
| Inbox Monster previews export | `*.zip` in the input folder or `qa/` (Rendering report → ⋯ → **Export Previews**) | for rendering checks | all rendering/dark-mode/font/emoji checks MANUAL |
| Inbox Monster HTML | `*.html` in the input folder or `qa/` (name usually starts with the test subject, e.g. `TEST_-_DEV_-_…`) (Rendering report → ⋯ → **Download the HTML Content**) | recommended | tracked links + post-send size downgraded |
| Test send | `*.eml` in the input folder or `qa/` | optional | only adds From name + List-Unsubscribe headers on top of the IM HTML |
| Loose screenshots | `*.png` / `*.jpg` in the input folder or `qa/screens/` | optional | — |
| SFMC screenshots | `qa/screens/sfmc-*.png` (send definition / journey / A-B test config) | optional | send date + A/B setup MANUAL |
| Accuracy chart | `*accuracy*.xlsx` / `.pdf` in the input folder or project | optional | header/footer URL accuracy MANUAL |
| Checklist template | `.claude/templates/R1 QA Checklist.xlsx` | for the xlsx output | skip xlsx, report only |

Create `qa/` in the project folder if it doesn't exist, plus a scratch folder `qa/.work/`.

**Deliverables vs. scratch files.** The developer only ever opens `qa/qa_report_<SegmentName>.pdf` and the checklist `.xlsx`, so those are the only files this command leaves behind (along with the input copies from Step 1a, the unzipped `qa/screens/`, and `qa/figma-diffs/` when there are Figma 1:1 findings). Everything the scripts pass between each other — `expected.json`, `qa_results*.json`, `checklist_results.json`, and the report's `qa-report.md` source — goes in `qa/.work/` and is deleted in Step 6 once the PDF and xlsx exist. On Windows `.json` often opens in an unrelated app (e.g. After Effects), so never point the developer at a JSON file; every finding belongs in the report or the checklist.

**Inbox Monster export zip:** unzip it into `qa/screens/` (Python `zipfile`, don't overwrite existing files). Map each image to a client from its filename (gmail / android / iphone / ios / apple mail / outlook / yahoo, and dark / light). Print the mapping; any image you can't map, look at it before guessing. The three required clients are Android Gmail, iOS Mail and Chrome Gmail — say which are missing.

## Step 2 — Expected values from the Jira export

1. `python .claude/scripts/qa/email_qa.py doc-text "<jira file>"` (Jira's Word export is HTML underneath; this flattens it to `field | value` lines).
2. Map fields **the same way `/new-project` does** — read `.claude/commands/new-project.md` for the field names it uses, so both commands agree on the source of truth.
3. Write `qa/.work/expected.json` (omit keys you can't find — don't guess):

```json
{
  "campaign_name": "", "subject": "", "preheader": "", "from_name": "",
  "send_date": "YYYY-MM-DD",
  "r1_qa_date": "05/Nov/26",
  "assignee": "",
  "ab_test": false, "ab_variants": {"A": "...", "B": "..."},
  "business_unit": "AAA MWG | A3 Smart Home",
  "data_spec": "Engage | MIF",
  "header_cta": "My Account | Join AAA",
  "bread_legal": false,
  "utm": {"utm_source": "", "utm_medium": "", "utm_campaign": ""},
  "urls": [{"label": "Hero CTA", "url": "https://...full tagged URL..."}],
  "legal_required": ["exact disclaimer snippets the ticket requires"]
}
```
Only put a key in `utm` if it is the same on every body link; per-link values belong in `urls`.

`r1_qa_date` is the ticket's **`R1 QA Date:`** field (Jira metadata near the top of the export, e.g. `R1 QA Date: | 05/Nov/26`) — copy it verbatim; `fill_checklist.py` parses Jira's `DD/Mon/YY` form. Don't confuse it with `R2 QA Date`, `Due`, `Start date` or `Request Send Date`. Omit it if the field is blank.

`assignee` is the ticket's own **`Assignee:`** field — in the Jira metadata it shares a line with Reporter (`Reporter: | Robert Evans | Assignee: | Jose Andres`). Take the value after `Assignee:` on that line only; the **Sub-tasks** table further down also has an Assignee column (the R1 / R1.5 QA reviewers) — never use those. Omit it if the ticket is `Unassigned`.

`data_spec` follows the same rule `/new-project` uses: `MIF` if the ticket mentions **Members in Force** or **MiF** anywhere (fields, free text, or Comments), otherwise `Engage`. Set it only for an `AAA MWG` single-send campaign. `campaign_name` matters more than usual here: the script checks `@SegmentName` against it, and `@SegmentGeneral` against it minus the trailing `_MMDDYY`.

## Step 3 — Deterministic checks

```
python .claude/scripts/qa/email_qa.py check --html "<build.html>" --expected qa/.work/expected.json \
  --figma "<desktop figma.pdf>" --figma "<mobile figma.pdf>" [--sent-html "<qa/IM download.html>"] [--eml "<qa/test.eml>"] \
  [--version "<other.html>" ...] --out qa/.work/qa_results.json [--offline] [--no-validate]
```
A Standard build's HTML Email Block only stitches Content Blocks, so pass the Inbox Monster HTML as `--sent-html`. The `layout` check then models the post-send HTML.
Read the printed summary. It ends with a `segment_name:` line — the live `@SegmentName` from `ProjectAmpscript.amp` (also `segment_name` in `qa_results.json`). That is **`<SegmentName>`** everywhere below (report filename, checklist Project Name, checklist filename). If the script couldn't read one (MANUAL / placeholder), use `expected.campaign_name` instead and say so in the reply. Open `qa/.work/qa_results.json` only for the sections you need (`links`, `images`, `copy_blocks`, `redirects`) — don't dump the whole file or the whole HTML into context.

If `utm_qa_check.py` exists in the repo (Glob for it), also run it against the Jira URL list and fold its result into the URL check.

If Playwright is installed: `python .claude/scripts/qa/render.py "<build.html>" --outdir qa/renders`. If not, skip silently and note it.

**Figma side-by-side slices** (needed for the Step 4 1:1 pass whenever there are Figma PDFs and Inbox Monster screenshots):
```
python .claude/scripts/qa/figma_compare.py --figma "<desktop figma.pdf>" --figma "<mobile figma.pdf>" --screens qa/screens --out qa/.work/compare
```
By default it picks the light-mode iPhone SE / iOS Mail, Android Gmail and Apple Mail desktop screenshots. Add `--screen "<file>"` to compare any other client as well. Each output PNG is one slice of the email: **Figma on the left, the client on the right, at the same CSS-px scale**, lined up top to bottom, with red lines on the email edges. It prints the viewport it assumed for each device, plus the client-vs-Figma height ratio.

### What the `layout` check does

`email_qa.py` models the email's horizontal layout at desktop 640px and mobile 320px (inline styles plus the mobile `@media` classes: `w-*`, `img-w-*`, `mobile-hidden`, `font-size-*`, …). It reads the Figma frames with the same parser `/generate-projectmiddle01` uses. It FLAGs:
- dividers that line up on desktop but not on mobile, and dividers, cards or images that are flush with their card on desktop but not on mobile (e.g. a `w-90` table inside a `w-90` card, which comes out 81% wide);
- fixed-px tables and images wider than the 320px viewport;
- dividers whose count, extent or "edge to edge of the card" doesn't match Figma;
- background-band order and button / card extents or colours that don't match Figma;
- font size or text colour that differs from the matched Figma line (desktop inline vs the desktop frame, mobile class vs the mobile frame).

It WARNs on line-height, alignment, left edge, image width, divider colour, card corners, and Figma blocks that mix two sizes. Heights and vertical spacing are not modelled; the slices cover those.

## Step 4 — Judgment checks (this is where you add value over the script)

Work through these; for each, cite evidence (element, alt text, URL, screenshot name).

**Header / body / footer.** The header (SharedTop03) and footer (SharedBtm01 + legal + SharedBtm02) are shared modules, the same on every campaign. The script tags every link and image with `region` (`header` / `body` / `footer`) — use it, and apply these team rules:
- **Dark mode:** ignore anything in the header or footer — inverted blue footer, washed-out app/social icons, header bars, etc. are expected and accepted. Dark-mode findings are about **body** modules only.
- **Footer nav underline:** the footer nav (My Account, Contact Us, Find A Branch, Privacy Policy, Email Preferences, Unsubscribe) is not underlined by design — never flag it. The script exempts it (`footer_nav: true` on those links). Footer **legal** links (required legal “here”, emails, phone numbers, disclaimers) must still be underlined.
- **UTMs:** only body links are tracked. Header and footer URLs must carry **no** UTM parameters — that's correct, never flag it as missing. A header/footer link that *does* have UTMs in the build is a FLAG. Compare UTMs to the Jira URL table for body links only. SFMC no longer appends `utm_source` / `utm_medium` at send. Those values come from the Jira URL and must be in the build exactly as the ticket has them. A body link missing a `utm_source` / `utm_medium` that its Jira URL carries is a FLAG. (In post-send HTML the script follows SFMC's click redirect and drops the web-analytics params SFMC still adds, `ajs_uid` and `activity_id`, so judge on `dest`.)

**Severity rules (team calls; these override the default FLAG for the cases below).** A WARN is still a finding: it goes on page one of the report under **Warnings (WARN)** (Step 5), not only in the tables.
- **Font weight vs Figma → WARN by default.** Figma Medium (500) can only be coded as `font-weight:600` or higher: Arial has no medium, and the team codes Smart Medium as 600. So a build at 600/700 where the Figma text reads medium is a WARN, even when Figma's style name says Regular or Light but the glyphs look medium. Look at the slice, not the style name. It's a **FLAG** only when the difference is plain to the eye: Figma is visibly regular/light and the build is visibly bold, or Figma is bold and the build doesn't look bold.
- **Dark mode (body modules) → always WARN, never FLAG.** We have little control over the inversion itself. What we want is **no conflicting inversions**: a band that inverts while its image or the band next to it doesn't, text that loses contrast against an inverted background, or one card inverted while its sibling isn't. Report it as WARN, name the screenshot, give the likely fix (e.g. the missing `background-image:linear-gradient(<color>,<color>)` pairing), and say it needs more dark-mode testing.
- **Total message size over 600 KB → WARN when the email has a GIF, FLAG when it doesn't.** “Has a GIF” means a real GIF in the creative: animated, or at least 100px wide. A 1×1 spacer or tracking pixel doesn't count. The `size` check applies this rule; it weighs the post-send HTML's images when the build only stitches Content Blocks.
- **A URL that differs from Jira only by an added or missing `www.` → WARN for manual review.** Any other difference from the Jira URL stays a blocking FLAG: http vs https, a different host, a different path or path letter case, or a missing or changed query param. The `links` check applies this rule. It compares the body links and the project's own legal links (e.g. a “Section 4 (Footer)” T&C link) against the Jira URL table.
- **Lookups without a test-DE gate → WARN unless the email redeems codes with `ClaimRow()` / `ClaimRowValue()`.** In that case a test send against the live DE burns real codes, so it stays a blocking FLAG. The `lookups` check applies this rule.

1. **Copy diff triage** — go through `figma_copy` mismatches. Separate real copy errors (wording, punctuation, numbers, prices, dates, ®/™, superscript refs) from noise (Figma annotations, line-break differences, AmpScript-rendered text). Report only the real ones.
2. **Figma 1:1** — this row is the one most likely to hide a miss, so it has its own procedure. The goal: **anything in the build that doesn't match Figma gets reported, unless it's on the allowed list below.**
   1. **Triage the `layout` check first.** Every FLAG goes to the report. Look at each WARN in the matching slice, then call it FLAG (a real difference), keep it as WARN (can't tell), or drop it with a reason. A font-size FLAG that looks 1:1 in the slice is still real if the Figma frame measures differently. Phones wider than 320px wrap the same copy onto the same number of lines at a larger size, so it can look right by eye. Before dropping it, read the size `parse_creative_pdf.py` (or `fitz` span sizes) gives for that line in the mobile frame, and quote both numbers in the finding.
   2. **Read every slice from `figma_compare.py` at full resolution.** That means desktop and mobile, top to bottom, one at a time, with no skipping. Never judge layout from a whole uncropped screenshot: it gets downscaled, and 1px rules and 10px insets disappear. For each slice, compare left vs right and note every difference in:
      - **Edges and widths** — do dividers, borders, cards, bands, buttons and images start and end where Figma's do? Is anything edge-to-edge in one but inset in the other? Do rules inside a card run the full card width? Are the left and right gutters the same?
      - **Size** — font size and weight, icon and image size, button height/width (full-width vs hug), border thickness, corner radius.
      - **Colour** — backgrounds, text, links, rules/borders, buttons.
      - **Alignment and wrap** — left/center/right, forced line breaks (`<br>` / `mobile-line-break`) and widows that differ from Figma, text sitting on the wrong background.
      - **Spacing** — the gap above/below each heading, paragraph, image, button and divider; padding inside cards and bands. If one gap looks off by more than ~8px, say so and name the module.
      - **Content** — missing, extra or reordered modules and elements, the wrong image or crop, an icon swapped, a mobile image swap that didn't happen.
   3. **Allowed — don't flag** (known email-client limits, accepted by the team): Outlook desktop square corners (no `border-radius`) and missing gradients/background images; the Smart web font rendering only in Apple Mail / iOS Mail (everywhere else Arial, so wraps, widths and line breaks shift); Gmail / Outlook dark-mode inversion itself (conflicting inversions in body modules are a WARN, see the severity rules); Outlook desktop showing frame 1 of an animated GIF; header/footer dark-mode appearance; ±2px rounding of line-height and padding. Phones wider than Figma's 320px frame make fluid (`w-90` / `w-100`) parts wider and copy wrap less. Judge fixed sizes, insets and proportions on those devices, not absolute widths or total height. Anything **not** on this list is a finding, even when it looks deliberate. If you think the developer meant it, report it as WARN and say so; don't drop it.
   4. **Status for row 7 (and 13 for mobile).** PASS only when the `layout` check has no unresolved FLAG/WARN **and** you read every desktop and mobile slice and found nothing. If slices couldn't be made (no screenshots, no pymupdf, or the navy header couldn't be found), the row is MANUAL and says exactly what wasn't compared. Never write "screenshot resolution" as a PASS caveat. If the resolution wasn't enough to tell, it isn't a PASS.
   5. **Report each finding as its own line:** module, desktop/mobile, what Figma shows vs what the build shows, the slice file name, and where the code fix likely is (e.g. "move the `border-bottom` from the inner `w-90` table's `<td>` to the outer card `<td>`").
3. **Alt text** — read the `images` inventory: does each alt describe the image / match the intake? Apply the checklist rules: only clickable images have underlined alt; alt color/size match surrounding live text (Blue copy on White/Sky20/Lime30/Cloud20; White on Blue/Red/Cerulean/Asphalt/Pewter/Slate; Yellow on Blue); icons = the number or "bullet" — **except** an icon may have `alt=""` when the text beside it has **both** a heading and body copy (e.g. icon + H3 + paragraph); an `alt=""` icon next to only a heading, or only a single body paragraph, is a FLAG (the script checks this and records `icon_alt_ok` per image — confirm against the screenshot when the layout is unusual); tel button = "Call"; mailto button = "Email"; 5-star graphic = "5 out of 5 stars"; H1 image alt = 36px Smart Medium / Arial Bold.
4. **Data Spec & segment names** — the `data_spec` check reads `ProjectAmpscript.amp` next to the build HTML (or the inline `%%[ … ]%%` header on a Standalone / Via build) and works out which `@EmailType` / `@BusinessUnit` branch runs. It FLAGs: a live `@SegmentName` / `@SegmentGeneral` that is empty or still `EMC_SAMPLE…` (nothing fills them from the DE anymore, so they must be set by hand on every send, single-send campaigns included); `@DataSpec` not `Engage` / `MIF` on an AAA MWG campaign, or not matching `expected.data_spec`; and an Engage branch still calling `_CmpgnDataSpecVars_010725` / `_081126`, which re-read Segment Name / General from the DE and overwrite the manual values. A name that's set but differs from the Jira campaign name is a WARN — confirm it isn't a deliberate per-segment name. If the result is MANUAL (`ProjectAmpscript.amp` not in the folder), open it and check the same things by hand.
5. **Lookups: test vs live DEs** — the `lookups` check scans the build HTML and every project content block it pulls in (`ProjectAmpscript.amp`, `ProjectMiddle01.htm`, `ProjectLegal.htm`, …) for `Lookup` / `LookupRows(CS)` / `LookupOrderedRows(CS)` / `ClaimRow` / `ClaimRowValue` / `DataExtensionRowCount`. Each call must read a test DE on test sends and Subscriber Preview, and the live DE on live sends, using the house pattern `IF _IsTestSend == 'true' OR _messagecontext == 'PREVIEW' THEN <TEST DE> ELSE <live DE> ENDIF`. The gate can wrap the call itself, or the `SET` of the DE-name variable the call is passed (an `IIF(...)` also works). When the email uses `ClaimRow` / `ClaimRowValue` (code redemption), the check FLAGs a lookup with no gate, a gate that uses `_DataSourceName`, and a live branch that reads a `*TEST*` DE. Those are blocking, because a test send would claim real codes. Without a ClaimRow the same problems are WARNs, marked “no ClaimRow redemption in this email”. It also WARNs on a gate that uses only one of the two (`_IsTestSend` alone misses previews; `_messagecontext` alone misses test sends, which run as `SEND`), and on a test branch whose DE name doesn't contain "test". An ungated read of a test DE can be deliberate, e.g. a seed list of pre-claimed codes. Confirm the intent in the AmpScript comments before you call it a bug. `NA` means the email has no lookups, so the row is left out of the report (see Step 5).
6. **Personalization** — read the AmpScript blocks (Grep for `%%[` in the build). Check logic: fallbacks for empty fields, correct DE/attribute names vs the Jira ticket, subject-line personalization strings. If a `.eml` exists, confirm it rendered.
7. **Legal** — business name in the © line matches the business unit; required legal for that unit present; numbered disclaimers start with a full-size number + one space; footer legal links underlined and Smart Medium / Arial Bold.
8. **Rendering (only from `qa/screens/`)** — per screenshot, cropped to one module at a time (never judge from the whole downscaled screenshot), check: no mobile blue links (esp. iOS Gmail dark), dark-mode icon fills and legibility of body modules (header/footer excluded, see above), border-radius fallback consistency, Smart font weights in Apple Mail, Arial fallback keeps bold in Outlook, button borders, superscripts in Gmail, mobile image swaps, emoji glyphs. Name the screenshot for every finding.
9. **Show/hide** — if the `responsive` check lists desktop-hidden content, list those items so both versions get reviewed.

## Step 5 — Write `qa/.work/qa-report.md`

Keep it scannable:

```
# QA — <project> — <date>
Inputs: HTML ✓ · Jira ✓ · Figma ✓ · test send ✗ · IM screens ✗ · SFMC screens ✗
Result: N FLAG · N WARN · N MANUAL · N PASS

## Blocking (FLAG)
- [#9 URLs] Hero CTA missing target=_blank — <a> “Shop now” → https://…

## Warnings (WARN)
- [#7 Figma] Benefit rows coded 700, Figma reads medium — fine unless it looks heavier than Figma; slice desktop_…_04
- [#14 Dark mode] iOS Gmail Dark: hero slate band inverts, hero image doesn't — add linear-gradient pairing; needs more testing

## QA team spec (1–17)
| # | Check | Status | Evidence / what's needed |
(one row per spec item 1–17, in order; Inbox Monster rows 12a/12b/12c for Android Gmail / iOS Mail / Chrome Gmail)

## R1 checklist extras
| Section | Check | Status | Evidence |
(validators, AmpScript spaces, lookups test vs live DEs, tracking pixel, impression regions, size, clipping, header copy, footer modules, etc.)
(Include the **Lookups: test vs live DEs** row only when the `lookups` check isn't `NA`, i.e. the email calls a Lookup function. List each ungated or wrongly-gated call with its file and DE name. Any FLAG goes under Blocking too, and any WARN under Warnings.)

## Needs a human
- numbered list: exactly what to open and what to look at
```

Then render the PDF the team actually reads: `python .claude/scripts/qa/report_pdf.py qa/.work/qa-report.md --out "qa/qa_report_<SegmentName>.pdf"` → `qa/qa_report_<SegmentName>.pdf` (underscores, e.g. `qa/qa_report_DMC_MEMB_EML_CAM_ENG_QUICKQUACKLTO_111026.pdf`) (banner, count tiles, colored status badges, flagged rows tinted). It prints through headless Edge/Chrome — no extra installs. The converter understands exactly the structure above (title / `Inputs:` / `Result:` lines, `>` callout, `##` sections, pipe tables with a `Status` column, `- [#N Area] …` items under `## Blocking (FLAG)` (red) and `## Warnings (WARN)` (amber), numbered lists, `**bold**`, `` `code` ``), so keep the Markdown to that shape. If it reports no browser found, the styled `qa/qa_report_<SegmentName>.html` is left in place to print manually — say so in the reply.

Spec → script check mapping: 1 campaign · 2 subject · 3 preheader · 4 send_date · 5 ab · 6 ampscript + data_spec + lookups · 7 figma_copy + header_footer + images + **layout** + your slice-by-slice 1:1 pass · 8 legal · 9 links / links_sent / phone_text · 10 unsubscribe · 11 images + your alt-text pass · 12 screenshots only · 13 responsive + **layout (mobile)** + the mobile slices · 14 dark_mode · 15 fonts · 16 responsive (mobile images) · 17 emoji.

Every Figma 1:1 FLAG (from the `layout` check or the slice pass) also goes under **Blocking (FLAG)** as `- [#7 Figma] …` or `- [#13 Mobile] …`. Every WARN worth a developer's look also goes under **Warnings (WARN)** with the same tag style, one line each, with the slice or screenshot file name. That covers Figma 1:1 WARNs, dark mode, size with a GIF, lookups without ClaimRow, and copy nits. That way warnings sit on page one next to the blockers and don't get lost in the tables. Leave the section out if there are none. **Needs a human** is for things nobody could check yet (missing inputs, branches not rendered), not a second list of warnings.

## Step 6 — Pre-fill the checklist

1. `python .claude/scripts/qa/fill_checklist.py list --template ".claude/templates/R1 QA Checklist.xlsx"` to see the rows.
2. Write `qa/.work/checklist_results.json` as `{"project_name": "<SegmentName>", "developer": "<expected.assignee>", "r1_due_date": "<expected.r1_qa_date>", "rows": [{"match": …, "status": …, "note": …}]}`. `project_name` fills **Project Name** (C5); `developer` fills **Developer Name** (C6) from the ticket's Assignee; `r1_due_date` fills **R1 QA due date** (C11) — omit either key if the ticket didn't have it. The three **Inbox Monster proofing URL** rows and the **SFMC Path** row are left blank for the developer to fill in — never put anything in them. One `rows` entry per row (statuses must be `Pass`, `Flagged`, `N/A`, or `""` for "needs a human"). Notes ≤ 2 lines, start MANUAL items with what's needed.
   Row `match` keys: `HTML + CSS validators` · `Ampscript inspected` · `Lookups pull from test DEs` · `Email matches Figma` · `Standard header present` · `Header copy is either` · `Header line of business` · `Coded copy matches` · `Phone numbers underlined` · `Clickable email text underlined` · `Footer legal links underlined` · `Numbered disclaimers` · `Only clickable images` · `Alt text color and size` · `Alignment considered` · `Icons have appropriate alt` · `Alt text matches the specified` · `Web URLs reviewed` · `No unencoded spaces` · `Redirect accuracy` · `Query string syntax` · `No UTMs in legal` · `open in a new tab` · `begin with https` · `Tel links formatted` · `Mailto links formatted` · `LOB footer present` · `Blue footer logo` · `Closing sentence business name` · `Stay connected with the app` · `Social app icons` · `Footer navigation present` · `Required legal present; link copy` · `Required legal present (Smart Home` · `Bread legal` · `Inbox Monster tracking pixel` · `Impression Region code` · `Items coded separately` · `No mobile blue links` · `Dark mode: icons` · `Border-radius` · `Smart web font weights` · `Arial fallback preserves bold` · `Button borders display` · `Superscript size` · `Chrome Yahoo` · `Code gradients` · `Inbox Monster Custom QA` · `Total message size` · `Spam Assassin` · `Gmail clipping`
   - Inbox Monster-only rows (`Custom QA`, `Spam Assassin`, `Chrome Yahoo`, `Button borders` without a Mac Mail screenshot) → `""` with a MANUAL note.
   - Use `N/A` only when the email clearly doesn't contain the thing (e.g. no app icons module).
   - `Dark mode: icons` / dark-mode notes: body modules only, and never `Flagged` (dark mode is WARN-only). Use `Pass` when there are no conflicting inversions. Otherwise use `""` with a note naming the screenshot and the conflict, ending “needs more dark-mode testing”.
   - `Total message size`: `Flagged` only when over 600 KB with no GIF. Over 600 KB with a GIF → `""` with a note giving the total and the heaviest files.
   - `Web URLs reviewed` / `Query string syntax`: header & footer links without UTMs are correct; Flagged only if a header/footer link carries UTMs or a body link differs from the Jira URL table. A difference that is only `www.` → `""` with a note naming the link (manual review).
   - `Ampscript inspected`: fold in the `data_spec` result — Flagged if it FLAGged (placeholder/empty segment names, wrong or missing `@DataSpec`, old `CmpgnDataSpecVars` call).
   - `Lookups pull from test DEs`: from the `lookups` check. If it's `NA` (no lookups), use `{"status": "N/A", "applies": "No", "note": "No Lookup functions in this email"}`, which dims the row. Otherwise set `"applies": "Yes"`. PASS → `Pass`. FLAG (only possible with ClaimRow) → `Flagged`, with the note naming the call and DE. WARN (including an ungated lookup without ClaimRow) → `""`, with a MANUAL note saying what to confirm. Use the same status for a WARN you've already confirmed is deliberate (e.g. a seed-code read): put the explanation in the note.
   - `Icons have appropriate alt`: Pass when every `alt=""` icon sits beside a heading + body copy; Flagged when any `alt=""` icon has only a heading or only body copy beside it.
   - `Email matches Figma`: same status as spec row 7 (Step 4.2 rules). Flagged when there's any 1:1 FLAG; the note names the first one or two (e.g. "Mobile: service dividers 90% of card, Figma edge to edge"). When there are only WARNs (e.g. font weight), use `""` with a note naming them. Also use `""` with a MANUAL note when the slice pass couldn't be done. `Alignment considered` and `Items coded separately for desktop/mobile` take their alignment and mobile findings from the same pass.
3. `python .claude/scripts/qa/fill_checklist.py fill --template ".claude/templates/R1 QA Checklist.xlsx" --results qa/.work/checklist_results.json --out "qa/R1 QA Checklist - <SegmentName> - AUTO.xlsx" --column dev` (use `--column r1` if `--r1` was passed). The template is copied, never modified; findings go in a new "Auto-QA (Claude)" column G, yellow = needs a human.
4. **Clean up.** Before deleting anything, copy every slice that a finding cites from `qa/.work/compare/` to `qa/figma-diffs/`, so the developer can see the evidence. That folder is the only extra output, and it only exists when there are 1:1 findings. Then, if `qa/qa_report_<SegmentName>.pdf` and the checklist xlsx were both written, delete `qa/.work/` (Python `shutil.rmtree`). If either failed, keep `qa/.work/` so the run can be finished by hand, and say so in the reply. Only ever delete `qa/.work/` — never the user's inputs in `qa/` or `qa/screens/`.

## Step 7 — Reply in chat

≤ 20 lines: the counts, the blocking flags (one line each), the warnings (one short line each, or the top few if there are many), the top "needs a human" items, and the output paths (`qa/qa_report_<SegmentName>.pdf` first, then the checklist xlsx, then `qa/figma-diffs/` if it was written; if the PDF failed, point at the kept `qa/.work/qa-report.md` and `qa/qa_report_<SegmentName>.html` instead), and a reminder that the Inbox Monster proofing URLs and SFMC Path in the checklist still need filling in by hand (plus Developer Name, if the ticket was unassigned). Don't repeat the whole report.
