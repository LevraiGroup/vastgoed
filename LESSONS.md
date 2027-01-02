# Lessons — VASTGOED

Read before starting. One line per lesson, with its date and source. Superseded lessons are
struck through with the reason, never deleted.

- **README figures can be stale. Pin against the committed output, not the prose.** The
  README says werklijst 1.655; the committed CSV, `data/panden_delft.json` and the dashboard
  all give 1.668 (1.655 dates from before the `verbouwing_bag` signal). *(2026-11-06, found by
  Ada in VA-9, explained by Vera in VA-2)*
- **`data/vbo_delft.json` is the only copy of the August data and is not in git.** Read it,
  never move, rename or overwrite it; test pipeline changes on a copy of the folder.
  *(2026-11-06, Nova's seed backlog, VA-3)*
- **Since VA-3 the pipeline reads the newest snapshot by default.** Anything meant to
  reproduce August Delft must pass `snapshot="vbo_delft.json"` (the file name, not the date)
  explicitly. *(2026-11-06, Vera, VA-2/VA-3)*
- **`datapeildatum` comes from the snapshot; `vbo_delft.json`'s date exists only in
  `config.yaml` (`snapshots.ongedateerd`).** Remove that line and every run on the August data
  stops with FOUT. Fix it by restoring the date, never by falling back to today.
  *(2026-11-06, Rex, VA-4)*
- **This repo has `core.autocrlf=true`.** `git show HEAD:output/*.csv` is LF; the checked-out
  CSVs and `run_proef.py`'s output are CRLF. Compare a regenerated CSV against the checked-out
  file (or with `git diff`), never against `git show`. *(2026-11-06, Vera, VA-4)*
- **The real `data/` has no `panden_delft.bron.json` (it predates VA-3), so a dashboard built
  from it says "Peildatum onbekend" until `run_proef.py` has run. That is correct, not a
  regression.** Since VA-12 `nl_datum()` returns hard spaces (` `); tests comparing a date
  string must use `bd.NBSP`. *(2026-11-06, Vera, VA-12)*
- **On this Windows checkout (`core.autocrlf=true`) a plain Python text-mode rewrite keeps
  CRLF; it turns to LF only if the write passes `newline='\n'`, or `newline=''` after a
  default read.** Check a rewritten file with `git diff --stat`: a whole-file diff means the
  line endings changed. *(2026-11-06, Rex, corrected by Vera, VA-5)*
- **A safety check lists the files it protects, not everything in a folder that other
  processes also write to.** The read-only test watched all of `data/` and went red while the
  GeoPackage downloaded into `data/bron/`. *(2026-11-06, Vera, VA-44)*
- **Check a scratch copy is complete before trusting it (sha256 of every file on both
  sides), and count "rows moved" by position, not by diff lines.** Scratch copies under Temp
  lost files twice on 11-06/07; a diff's 411 changed lines were 491 moved rows.
  *(2026-11-07, Vera, VA-32)*
- **Every push deploys to Railway, and the deploy serves everything in `design/`.** Stage
  files by name; never `git add -A` (an untracked design page would go live). Railway's
  `railway.json` is closed to new services (hard cutoff 2026-12-01): configure the build in
  `railpack.json`. The deploy serves the committed LF blob, so compare its hash with
  `git show HEAD:<file>`, not the CRLF checkout. *(2026-11-07, Rex and Vera, VA-46)*
- **A line the page shows is built and tested in Python, never formatted in template
  JavaScript.** A second date or number formatter in the script drifts from `nl_datum()` with
  no test turning red; `kantoor_teksten()` returns the finished line and the script only places
  it. Check a ported copy table mechanically (run the old JS table and the new Python on the same
  inputs, every state), not by eye. *(2026-11-08, Vera, VA-31)*
- **A WFS figure in the record has a date; compare only figures of the same date.** The older
  9.978.773 was labelled as checked on 11-06, and VA-33 reported a 19.683 "unexplained" gap
  that was really 1.370. *(2026-11-08, Vera, VA-33)*
- **Check "is it deterministic?" under two `PYTHONHASHSEED` values, not by running twice.** The
  key order of a dict filled from a set varied per process: `panden_delft.json` had another
  SHA-256 per seed while the CSVs stayed equal. *(2026-11-09, Vera, VA-42)*
- **A scratch copy can carry other stories' uncommitted work.** Build the `design/index.html`
  for a commit from HEAD plus only that commit's files, in a clean worktree, after
  `run_proef.py`. *(2026-11-09, Vera, VA-42/VA-47)*
- **A config check that names the key and its value stops a typo before anything is written.**
  `NaN` passes `isinstance(x, float)`; compare `x != x`. *(2026-11-09, Vera, VA-41)*
- VA-24 and VA-43 taught nothing new beyond their criteria (stated plainly, as the DoD asks).
- **A memory test has to be able to go red.** Holding all 1M rows still peaked at only 270 MB,
  under the 500 MB criterion, so the assert is 100 MB; checked by forcing the writer to hold
  every row (19,9 MB streaming). *(2026-11-09, Vera, VA-35)*
- **Move a design file's text into Python as data, not as functions, and express any literal a
  guard test bans (2048 as `1 << 11`) instead of loosening the test.** Test a blocked CDN and
  WebGL off separately (headless Chrome `--disable-3d-apis`). *(2026-11-09, Vera, VA-60)*
- **A third-party script must not hold up the page.** A plain `<script src>` to cdnjs that hangs
  delays every card; the page now loads three.js itself and starts the 2D office after 4 s.
  *(2026-11-09, Vera, VA-60)*
- **Make a dialog with a header a flex column with `min-height:0` on its body.** Capping the body
  with `calc(100dvh - N)` cut off 66 px at 375 px when the header wrapped; measure the scrolled
  bottom, not only `scrollWidth`. *(2026-11-09, Vera, VA-61)*
- ~~**Headless Chrome cannot make a 375 px window; measure 375 inside an iframe.** *(2026-11-09,
  Vera, VA-61)*~~ Struck 2026-11-15: it can, see the CDP `Emulation.setDeviceMetricsOverride`
  line (VA-63) below.
- ~~**A pand's x,y is not its hoofdadres point.**~~ ~~11 of 20 Delft leads are 5,7–18,3 m off,~~
  9 of 20, 3,4–26,3 m (VA-78, 2026-11-14), ~~because x,y, postcode and huisnummer come from
  another VBO of the pand. *(2026-11-09, Vera, VA-62)*~~
  Superseded by VA-78 (2026-11-13): the address fields and x,y now come from the hoofdadres VBO.
- **A fixed `data-theme="light"` on `<html>` overrides `prefers-color-scheme`.** Ayman wants the
  dashboard to open light on every computer; only the Thema button sets the theme. A design file
  that follows the OS colour scheme quietly decides the default. *(2026-11-09, Vera, VA-66)*
- **Refetching from CBS into scratch and comparing byte for byte proves "fetched, not typed".**
  CBS names keep their own suffixes ("Utrecht (gemeente)"); stripping them would be typing.
  *(2026-11-09, Vera, VA-65)*
- **Measure memory on Windows with `K32GetProcessMemoryInfo` and declare its `argtypes`; without
  them the call quietly returns nothing.** The national ingest of 9.998.456 VBO's then measured
  26 MB peak. *(2026-11-09, Vera, VA-34)*
- **A test that writes its own expected value proves nothing.** VA-34's Delft-gemeente test fed
  0503 in itself; a real-data test that skips without `bag_nl_*.sqlite` checks the real file.
  *(2026-11-09, Vera, VA-34)*
- **A streaming rewrite must match the in-memory route for every input that route took, not only
  the one being measured.** Several snapshots that share a pand merged in memory, and the first
  stream dropped them; it now merges per pand-ID in snapshot order. National run: 9.998.456 VBO's,
  6.568.913 panden, peak 174 MB, 832 s. *(2026-11-09, Vera, VA-36)*
- **A box with `aspect-ratio` and `max-height` keeps its ratio by shrinking its width.** Set
  `width:100%` and measure the width as well as the height when you cap it; the 3D camera then
  widens its view instead of cropping. *(2026-11-11, Ada and Vera, VA-64)*
- **Turn transitions on after the first frame.** A layout class set at load otherwise animates:
  the drawer slid across the phone screen on every load. *(2026-11-11, Lumi, VA-63/VA-64)*
- **"Not a literal in the code" includes `.get(key, default)` fallbacks.** Read required config
  keys bare and let the config check name what is missing. *(2026-11-11, Vera, VA-37)*
- **A national run never holds all panden.** Counts, the 20 best and the best `werklijst_max` per
  part stay in memory; the 441.997-row master stock is sorted in a temporary SQLite on D:. Peak
  172–184 MB for 6.568.913 panden. *(2026-11-11, VA-37)*
- **A payload with hundreds of records puts labels and repeated values in once and gives each
  record numbers** (2 MB went to 0,89 MB for 500 panden); a test unfolds the short form back to
  the full one. When measuring Fast 4G, report warm and cold runs apart: a cold headless start adds
  about 2 s at any page size. *(2026-11-12, Ada and Vera, VA-39)*
- **A test that pins committed bytes must be told which columns a story is allowed to move, and
  check those columns by their meaning.** VA-79's `ja`/`nee` turned the byte-for-byte Delft check
  in `test_werklijst.py` red even though `VERWACHT` held; it now compares column by column and reads
  ja/nee and the August `True`/`False` alike (`selectie.lees_janee`). *(2026-11-13, Rex, VA-79)*
- **Fields shown together must come from one record.** `hoofdadres` was the first address in sorted
  order but postcode and x,y came from the first VBO in input order; VA-78 takes them from the
  hoofdadres VBO. Nationally 31.946 postcodes and 156.407 locations moved, and no gemeentecode or
  werklijst ID did. A hoofdadres VBO can lack a postcode (8 national werklijst/proef rows, 2
  Delft proof leads), so the Postcode row can go empty. *(2026-11-13, Rex, VA-78)*
- **Take a download's date from its own entry, never from the feed header.** PDOK's BAG feed says
  `<updated>2026-11-08</updated>` at the top because of the zip; the GeoPackage entry still says
  11-01. A partial download gets a name the ingest pattern cannot match, and a live check of a
  real folder runs with an impossible disk floor, so it can never start a 7,8 GB download by
  accident. *(2026-11-13, Rex, VA-72)*
- **Keep built cards in a Map keyed by ID and hang them back on redraw,** so a filter change
  never re-requests the PDOK photos (500 cards scrolled = 500 requests; filtering after that = 0).
  Screenshot the dashboard headless with CDP `captureScreenshot` and a clip, and test lazy
  rendering with reduced motion on. *(2026-11-13, Ada and Vera, VA-68/VA-71)*
- **The KVK test key is in the public history of `ea91e7f` by Ayman's "Push as is" (2026-11-06), and
  in no tree since `2bef49f`.** A history scan that finds it in those two commits is expected; a
  third hit is a new leak. *(2026-11-13, Vera, VA-1)*
- **`requirements.txt` is also what makes Railpack detect Python; without it every build fails
  ("Railpack failed to prepare the build", `9efe917`).** It pins only `requests` and `pyyaml` to
  `pip show` on this laptop; any new line, pytest included, is an escalation to Ayman.
  *(2026-11-13, Vera, VA-10)*
- **Headless Chrome can measure 375 px after all: CDP `Emulation.setDeviceMetricsOverride`
  {width:375} gives innerWidth 375 and fires the max-width media queries; `setEmulatedMedia`
  covers dark mode and reduced motion.** *(2026-11-13, Vera, VA-63)*
- **To test page code against data the pipeline cannot make, edit the built PAYLOAD, not
  `panden_*.json`: `build_dashboard.py` stops on a missing bouwjaar or oppervlakte before the page
  exists.** *(2026-11-14, Vera, VA-69)*
- **A full-page or element screenshot does not show where a sticky element sits: the capture draws
  beyond the viewport without resizing it, so `position: sticky; bottom: 0` lands mid-page.** Judge
  sticky controls from viewport screenshots at the start, middle and end of their container.
  *(2026-11-14, Lumi, VA-69)*
- **A finding's figures go on record with their per-item list. VA-78's "11 of 20, 5,7–18,3 m" had
  none and did not reproduce (9 of 20, 3,4–26,3 m).** *(2026-11-14, Vera, VA-78)*
- **Locatieserver's free search returns the closest match, not always the exact address: 2 of 20
  Delft hoofdadressen came back as 18A or 9A.** Check `weergavenaam` before measuring a distance
  to it. *(2026-11-14, Vera, VA-78)*
- **An output built in a scratch run matches its commit when three checks agree:** the code copy's
  hashes equal the commit's, the output equals the commit after CRLF normalisation, and a cheap
  independent recompute agrees. *(2026-11-14, Vera, VA-78/VA-79)*
- **A headless browser never makes `document.hidden` true, even when a second tab is in front; prove
  "pauses when the tab is hidden" by overriding `document.hidden` and firing `visibilitychange`, then
  counting frames, and say in the close-out that it was simulated.** *(2026-11-16, Vera, VA-85)*
- **A closed `<dialog>` keeps its children in the page: `isConnected` stays true but they cannot take focus, so
  focus sent there lands on `<body>`.** Check `closest("dialog").open` before focusing inside one. *(2026-11-16, Ada,
  VA-90)*
- **The dedup register is the only state the pipeline must never rebuild: it lives in git
  (`register/geleverde_panden.csv`), not in `data/`, and a test that runs `run_proef.main()` must point it
  elsewhere.** `nederland.draai()` takes it as a required keyword so a forgotten test fails instead of
  writing the real register; the Delft route follows `run_proef.BASE`. *(2026-11-16, Rex, VA-6)*
- **Evidence taken from a working tree only counts for the commit it was taken at: compare the run time
  with the branch's reflog, and if the commit is newer, redo the evidence on a `git archive` export.**
  *(2026-11-16, Vera, VA-6)*
- **A CDP key event sent to a background tab closes a `<dialog>`, but the page's `focus()` is lost, so focus
  reads as `<body>`.** In multi-tab tests, `Page.bringToFront` the tab that gets the keys before trusting a
  focus result. *(2026-11-16, Vera, VA-90)*
- **A copy pin that only checks "occurs somewhere in the copy table" also accepts the superseded draft
  column.** Pin to the approved column, and prove it with one mutant. *(2026-11-16, Vera, VA-90)*
- **A login behind a proxy is attacked with raw sockets, not a browser: send the proxy's headers
  yourself, put non-ASCII bytes in every header the handler reads, and check no-store on every status,
  errors included.** On Railway the client address is the last `X-Real-IP` line, never
  `X-Forwarded-For`, and only five wrong logins after the first deploy prove it. *(2026-11-13, Vera,
  VA-50)*
- **The dashboard has `html{scroll-behavior:smooth}`, so a script that keeps the page in place with `scrollBy`
  must pass `behavior: "instant"`, or it glides and a second redraw measures mid-glide.** And Playwright's
  `click()` scrolls its target into view first: measure a layout shift from a click done in `page.evaluate`, or
  per element, not from the section's position. *(2026-11-16, Ada, VA-91)*
- **Testing "no uncaught error" with a script blocked: check `pageerror` is empty, not that the
  console is empty.** Chrome always logs `Failed to load resource` for the blocked request.
  *(2026-11-08, Vera, VA-48; landed on `main` with VA-106)*
- **Key a per-snapshot side file on the snapshot's full file name, not its stem.** `vbo_delft_2026-11-01.json`
  and `vbo_delft_2026-11-01.sqlite` share a stem, so `energielabel_<stem>.sqlite` let one overwrite-guard
  block the other. *(2026-11-17, Rex, VA-58)*
- **A CDP `Input.dispatchKeyEvent` Enter does not press a focused `<button>` unless the keyDown carries
  `text: "\r"` (Space needs `text: " "`).** Without it the key test reads "Enter does nothing" on a
  page that works. *(2026-11-17, Ada, VA-99)*
- **The BAG WFS holds no "Pand gesloopt" and no ingetrokken VBO's (0 hits each, 2026-11-17): a demolished pand
  simply disappears, so "niet gevonden" is the gesloopt signal. One GetFeature with `typeNames=bag:pand,bag:verblijfsobject`
  and `filter=(…)(…)` returns the pand and its VBO's in one request, but only as GML: its JSON output is two
  concatenated collections, and `count` caps the total of both queries (`numberMatched="unknown"` when cut).** *(2026-11-17, Rex, VA-75)*
- **EP-online's real monthly CSV does not match RVO's own handbook (January 2025).** The columns are
  `Energieklasse`, `BAGVerblijfsobjectID`, `Registratiedatum` (no `Pand_` prefix, 42 columns), and two lines
  (`PublicatieDatum`, `LaatstVerwerkteMutatievolgnummer`) sit above the header. The fail-closed column check
  caught it on the first real file; build a reader against the file, not the documentation. And a key that
  lives only in Railway reaches a laptop command through `railway run -- <cmd>`, without ever being written
  down. Linking 6,6 million panden took 73 minutes. *(2026-11-19, VA-58/VA-101)*
- **Since VA-101 turned the energielabel on, a new snapshot cannot reach a werklijst until `ep_online.py koppel` has
  linked labels to it: `run_proef.py` stops fail-closed, so the monthly chain (`maandrun.py`) stops at step 2 every
  month until that step is in the chain. And a second ingest of the same GeoPackage does not fail, it quietly writes
  `bag_nl_<datum>_2.sqlite` (2,9 GB); a rerun checks for a snapshot of that date first. *(2026-12-07, Rex, VA-73)*
- **A nightly job that pushes gets its GitHub token through the git process's environment only (`GIT_CONFIG_COUNT` + `http.<host>/.extraheader`), never a URL, a credential file or `git config`; and its steps never see the token. A lock is an OS file lock (`msvcrt`/`fcntl`), so a crashed night never blocks the next. `register/geleverde_panden.csv` and `design/brein.html` also change in a monthly run, which VA-74's criterion 5 list did not name; a publisher that stages by name must carry them. *(2026-12-07, Rex, VA-74)*
- **An empty `productcode` used to mean "the cheapest product within `prijs_cent`", so raising the price to buy a better Kadaster product (Rechten, € 2,96) would still have bought the cheap one (Eigendom, € 0,24). The rule is now: within `prijs_cent`, the product with "recht" in its name or code, otherwise the most expensive; never above `prijs_cent`. And a ceiling raise (€ 2 to € 15 a week) is not one constant: it lives in `betaald.py`, the user-facing 429 line, `serve.py`, `config.yaml`, README and the tests' arithmetic, so grep `200`, `€2` and `2,00` before calling it done. Tests that exercise the boundary pin `VASTGOED_WEEKLIMIET_CENT=200` (lowering is allowed) and one test checks the real 1500. *(2026-12-08, Rex, Ayman 12-08)*
- **A paid call that fails must say why, on the page and in the log.** The first live eigenaar click (12-08) showed only "Kadaster gaf geen bruikbaar antwoord", the code had dropped Kadaster's HTTP status and ProblemDetails title, and we have no Railway log access, so the cause could not be read back. Now the uitkomst's `fout` carries `HTTP <status>: <title>` to the page, and betaald.py logs one `BETAALD mislukt:` line per failed call (source, status, title; never a key or a name). *(2026-12-08, Rex)*
- **A paid answer is kept on the volume, not in memory.** Until 12-08 a looked-up pand was remembered only for the week and only until the next deploy, and every push deploys, so a reopened pand looked forgotten. Now `opgezocht_betaald.json` sits next to the ledger; the page asks `GET /api/opgezocht` (free) when a pand opens, and only "Opnieuw opzoeken" (`opnieuw: true`) pays. A stored-answer check reads the ledger first, so a missing or broken ledger still refuses with the ledger's own message. This file holds owner names by Ayman's decision; it never goes to git, the ledger or the log. *(2026-12-08, Rex, VA-84/VA-57)*
- **A client's new scoring formula is not a weight change: it changes who the product is for.** Levrai's v1.1 (0–100) looks for small woningen (≤ 300 m²) where the old model looked for mixed panden up to 1.500 m², so the category gate had to go and the werklijst had to be rebuilt from the whole BAG. Before building, score the current list with the new formula on paper: with free data alone everything lands in D (max 30), which is what made "replace now or run alongside" a question for Ayman, not a decision. And re-pinning a werklijst re-pins every test that counts its filters and sort orders (`test_dashboard_filters`, `test_dashboard_pand`), which only run when `data/panden_nederland.json` is present; run the suite with the national data before calling it green. *(2026-12-09, main session, VA-108)*
- **VA-97's 30-day expiry of a Verberg runs only in the browser: `bewaard.json` keeps an expired `verborgen` entry until some page opens and posts the deletion.** Server-side logic that asks "is this pand handled?" (the top 20, VA-112) must apply `werklijst.verberg_dagen` to `sinds` itself, and treat a missing or future `sinds` as still hidden, as the page does. *(2026-12-10, Rex, VA-112)*
- **A stored Kadaster answer changes a score after the monthly run, so the CSV's leadscore is a base, not the truth: add a criterion's points on the server only when the CSV's `onbekende_criteria` still names it, or it is counted twice once a bulk source fills it.** Test the 15-year line on dates (15 years and one day, exactly 15 years); a bare `koopJaar` cannot decide it and stays onbekend. *(2026-12-10, Rex, VA-111)*
- **A paid source that is bought per address needs the address checked on the server, not taken from the page.** The eigenaar button (Objectinformatie, 12-09) sends an address key; `betaald.py` buys only if that key is one of the pand's own addresses, parsed from `output/*.csv` by the same function that builds the page's list (`bronnen/eigenaar.adressen`), and a test pins both sides to the same keys. Objectinformatie's 200 answer has no typed schema (only two anonymised examples) and its price comes as text (`"2.96"`), so the reader keeps only named fields, never the free `general` block (it carries a base64 map image), and compares the price in whole cents before buying. And a source module that reads its base URL from `os.environ` ignores the `omgeving` dict a local harness passes to `maak_server`: a stub test must set the process environment, or it calls the real service (it did here, twice, the free product list with a fake key: HTTP 401, nothing bought). *(2026-12-09, Rex)*
- **"geen" in a stored answer means something different per source: Koopsom `geen` is "no priced sale since 1993" (+10 since Ayman 12-10), the eigenaar button's `geen` is "no perceel". A rule that reads `opgezocht_betaald.json` names its source (`eigendom.GEEN_VERKOOP_BRON`), and a test pins that another source's `geen` stays onbekend.** VA-84 already stores a Koopsom `geen` (404, or 200 without a date: `fout` is empty), so the rule needed no storage change. *(2026-12-10, Rex, VA-111)*
- **An automatic paid purchase keeps its "already tried today" on durable state, and the ledger already is that state: a post with (bron, bag_pand_id, tijd) for today means a paid try happened, so a redeploy (every push) does not buy a failing lead twice in a day.** Only refusals that cost nothing (unknown pand, no hoofdadres, not sent) are remembered in memory. A source-wide failure (no key, key refused 401, Kadaster's own budget 403, ledger unreadable) stops the whole queue until tomorrow, or one bad key costs 20 x € 0,45; a 429 stops it until the new ISO week and no other lead is bought instead. The buying runs in a daemon thread fed by `/api/top`, so the page never waits on Kadaster; tests use `start=False` and `werk_af()`, and a stand taken before `werk_af()` still says `verrijkt: false`. *(2026-12-10, Rex, VA-114)*
- **A pand has one card on the page, even when two lists show it.** BW keeps one button row per pand ID (`rijen`), so a second card for the same pand silently takes over its Bewaar/Verberg state; the top 20 and the werklijst share one card cache (`KAARTEN`) and move the node between them, and the werklijst leaves out what the top shows. `/api/top` passes the CSV's fields as text (`betrouwbaarheid` is `"40"` or `""` until VA-111 recomputes it), so the page treats `""` as absent; and in a CDP check, `Page.navigate` to the same URL with only another `#hash` does not reload the page: go via `about:blank`. *(2026-12-10, Ada, VA-113)*
- **A cut-off on the total score only works once every heavy criterion has a source; count first how many panden can reach
  it.** Levrai's sharpened criteria (100 points, deliver from 70) gave 1 pand of 1,16 million in their 21 cities above 70 on
  free data: Eigendomsduur (15) comes from a paid call per pand. So there are two lines in `config.yaml`: kandidaat
  (`score_min_voor_werklijst`, 55) and lead (`score_min_aanleveren`, 70). The top holds candidates out of sight as "in
  onderzoek", buys the answer, and shows only who passes. *(2026-12-22, Claude)*
- **Changing the formula leaves old leads in the server's top (N7 keeps them until handled).** `score.formule` names the
  scoring; a different name in `top20.json` clears the top once and keeps the day counter. Change that name with every
  scoring change. *(2026-12-22, Claude)*
- **BAG "Pand buiten gebruik" is almost empty in the big cities: 15 panden in 21 cities.** It is a hint, not a vacancy
  source; a real one (KVK, water or energy use, a visit) is still missing. *(2026-12-22, Claude)*
- **A national run must not share the laptop with a full test run if you want its 15 minutes; it took 22.** And a test that
  reads a pand from the committed `output/` breaks when the list changes: take one from `mastervoorraad_delft.csv` that is
  not in the national list. *(2026-12-22, Claude)*
- **A nightly job that builds a new month and then runs the tests must have tests that survive that month.** Six tests
  were pinned to November (a file name, a date, a copy of the project that already held December), so the first night
  that got through would still have published nothing. Check it by building the next month in a separate clone without
  `data/` and running the whole suite there. *(2026-12-22, Claude)*
- **On a runner that starts empty, check what the end of the chain needs before the 7,8 GB download.** The nights of
  10 to 22 December each spent 1,5 to 3 hours and then (most likely; the log needs a login) stopped on a missing
  `EP_ONLINE_API_KEY`. "Resume tomorrow" does not exist there either: retry within the same night.
  *(2026-12-22, Claude)*
- **The register keeps every pand in one werklijst only, so a kandidaat that was not looked up in his month would never
  return.** The GitHub run cannot know who was looked up (the answers are on the Railway volume), so the server's top
  takes the older lists after the newest one, back to `score.formule_vanaf`. *(2026-12-22, Claude)*
- **PDOK's feed holds three `<updated>` dates: the feed's own, the GeoPackage's and the Zip's. Read the one in the
  GeoPackage's entry.** In December 2026 the feed and the Zip said 12-08 and the GeoPackage 12-01, the same as its
  `last_change`; Claude mixed them up and reported a bug that was not there. The safeguard built for it stays: the
  nightly status keeps the entry's date and length (`--gezien`), so a file is never fetched twice even if PDOK dates it
  later than its content. *(2026-12-23, Claude)*
- **Rehearse the nightly test step exactly as `nacht.py` runs it: on Linux, `python -m unittest discover tests` in one process,
  in a folder called `VASTGOED-nacht`.** Module by module everything was green; in the first night that got that far
  (2026-12-23, after a 93-minute download) four tests failed only because of the setting. A test that needs to know
  where it runs, two nights inside one second, and `ru_maxrss`, which on Linux carries the peak of the parent process
  (use `VmHWM` from `/proc/self/status`). *(2026-12-23, Claude)*
- **No public source says per home whether it is vacant; permits under the Leegstandwet are the best free sign.** BAG "buiten
  gebruik" covers 15 panden in all 21 cities; CBS has no addresses, grid operators publish per cluster of ten connections.
  `repository.overheid.nl/sru` (open data, no key) has the permit notices with address, but only from municipalities that
  publish them: Eindhoven, Tilburg, Nijmegen, hardly any in Amsterdam, Rotterdam, Den Haag or Utrecht. Of the panden in
  the three werklijsten up to January 2027, none had one. *(2027-01-02, Claude)*
- **Check a text filter against the newest real cases, not only the count.** The permit filter looked for "leegstand" and
  missed "leegstaande", so the notice that ended an application (Tilburg, 2026-12-30) was skipped and the address still
  counted as vacant. The title is also not the outcome: of 38 homes with a notice, three were refused or withdrawn, and only
  the text of the notice said so. *(2027-01-02, Claude)*
