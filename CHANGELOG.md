# Changelog

## [0.3.0] - 2026-12-01

### Added

- **`--resume` refuses a file another build wrote.** When any row has a `tool_build` other than
  this build's, the run ends and names each build with its row count. `--resume-mixed-builds`
  continues anyway and says so. Rows written before `tool_build` existed resume as before.
- **`entry_only=True`** on `audit_async` and `audit_many_async`: the home page is read in the
  browser, its language controls are worked, and the language routes it publishes are read one hop
  deep, with no interior pages, sitemap, subdomain probe or guessed paths. Off by default. A classification
  taken this way describes less of a site than an ordinary audit and should not be pooled with one.
- **`Result.criteria`** records the four observations the class is derived from: access, language
  pages, passages and the widget's state. See `docs/MEASURE.md`.
- **New widgets named.** Recite Me (`machine_translate`, `client_widget`); TransPerfect OneLink
  (recorded like Smartling); OpenCities Translate, from its `toolbar-language` item or its
  `toolbar-button-language` form; Frenglish; GPTranslate (`mod_gptranslate`); the Google Language
  Translator WordPress plugin; the Drupal Google Translator module; the Evo CMS translate menu;
  UserWay's Live Site Translator where its icon is visible; and Google's `#googtrans(en|xx)` link to
  a language other than English.
- **Google Translate recognized in more forms**: a protocol-relative
  `//translate.google.com/translate?...` link, a control that leads to `<host>.translate.goog`, and
  a municipal template's `id="google_translate_languages"` select.
- **Prose runs.** Where the function-word lists find no qualifying window, a run of 140 characters
  or more of consecutive sentences that the bundled identifier names is assigned to that language
  (`PROSE_LID`). Each sentence must be mostly lower case and not letter-spaced.
- **Visitors' words are recorded but not counted.** A block that opens with a quotation mark and ends
  with a dash and a name is `testimonial` evidence. Comment threads (`comments-area`,
  `comment-list`, `commentlist`, Wix's `wc-comments-root`) are treated the same way.

### Changed

- **A hijacked home page is unreachable.** When the home page itself has three or more distinct
  gambling or pharmacy advertising terms (`INJECT_TERMS`), the site is `unreachable` under rule 2,
  as a parked domain is, with failure kind `hijacked_domain`. Interior pages with the same
  advertising are excluded from the language count only.
- The result field `verdict` is now `classification`, in `Result`, every output file and the
  review sheet (`human_classification`, `machine_classification`). Stores and review sheets
  written earlier are read under the new names.
- **A page in the language.** `true_multilingual` needs a page written in another
  language (`SUFFICIENCY_COUNTS = SUFF_PAGE`), or a bilingual page where the other language is
  at least 30% of the page and 600 characters, scaled down for Chinese, Japanese and Korean
  (`BILINGUAL_COVERAGE`). A passage inside an English page is recorded and not counted. On the
  2,000-site validation frame this moves about 170 sites out of `true_multilingual`.
- **Published translation is judged by behavior (rule 18).** A page in another language that the
  server sends at the site's own address is the site's published page, whatever widget is on the
  home page, so a stored translation (Weglot, TranslatePress, WPML, a paid GTranslate tier) counts
  like a page a person wrote. Under a widget, text counts as the site's own only where the server
  response confirms it. Google's proxy and server-side Google (`lang_update`) remain machine
  translation.
- **Fewer pages read.** `sitemap.xml` is no longer read, and site-map, A-Z and search pages are not
  followed (`READ_SITEMAP`, `INDEX_PAGE_RX`). The page budget is ten pages a site, down from
  fourteen (`PAGE_BUDGET_EXTRA`).
- **Four classes.** `machine_translate_error` is folded into `machine_translate`. A control that was
  operated and changed nothing is recorded as `criteria['widget'] == 'broken'` (rule 16) and does
  not change the class. The constant `MT_ERROR` remains so older results still load.
- **`build_id()` hashes `core.py` with LF line endings**, so a CRLF install reports the same id as
  its source. Ids recorded from an LF checkout do not change.
- **Stricter widget naming.** Each of these now names no widget:
  - a bare GTranslate wrapper with no plugin, script, settings object or content
    (`GTRANSLATE_INSTALL_RX`);
  - Google's runtime with no trigger on any page read, and a Google element that has no loader and
    nothing a visitor could click;
  - Google's runtime beside UserWay without the Google element itself;
  - Google's customization meta tag alone (`GOOGLE_META_ONLY_NOTE`);
  - a Weglot script whose project is deleted (`WEGLOT_LIVE_RX`), and a Weglot `hreflang` alternate
    alone;
  - an empty Squarespace language picker;
  - a consent loader for Google with no `.iwt_switcher_wrapper`;
  - a marker inside an HTML comment or a `<style>` body.
- **Text that is not the site's writing is excluded:**
  - a page with three or more distinct gambling or pharmacy terms (`INJECT_TERMS`) is read for
    English only, and a quoted passage containing one such term is not counted;
  - a translation tool's own words (disclaimers, drop-down instructions, browser-translation steps)
    and a page about translating the site that contains two such segments;
  - a language control that opens a Wikimedia page (`REFERENCE_HOST`).
- **Vietnamese is read only where its diacritics are written** (`MARKED_WORD_RX`).
- **A passage in another language that repeats on every page** is kept on the home read and no
  longer removed as site furniture.
- **The control step works more controls.** It points at and focuses a control before working it,
  clicks the innermost candidate, opens collapsed menus by their declared toggle (`aria-haspopup`,
  `aria-expanded`, `data-bs-toggle`, `data-toggle`), presses a `Translate` menu toggle first, reads
  every `<option>`, presses a select's own submit button when choosing changed nothing, clicks hidden
  or covered links through the DOM, waits for a control that loads a new document
  (`LATE_NAVIGATION_MS`), and operates Google's own combo first when the element is present. A dead
  control is counted only when its label is a language name with switcher words (`En Español`,
  `中文版`). The Google combo is polled every 250 ms (`COMBO_POLL_MS`) and candidate labels are read
  in one browser call.
- **The other-language tree is crawled first.** A page that declares a language other than English
  and other than the home page's puts its own links at the front of the queue.
- **`widget_name` takes `also=`** to test the requested address as well as the final one; the live
  audit and the re-judge both use it.
- **G1 link targets** are read behind `&#038;`, and a target that is the site's own name under
  another suffix counts (two-label hosts, names of four characters or more).
- **A finding is quoted from the language's own script first.**

### Fixed

- A Google Translate menu that translated the page left no evidence, so a working widget was recorded
  as untested.
- A `<select>` that ignores a scripted change is chosen again from the keyboard; Google's menu
  behind a Translate button is opened with the mouse, and a visible language is chosen where Spanish
  is past the menu's edge.
- An OpenCities menu, once worked, served translated pages at ordinary addresses that were counted as
  the site's own writing.
- A firewall block page (HTTP 403) and a hosting provider's refusal page under HTTP 200 are filed as
  a bot wall.
- Chrome's HTTPS-First mode is turned off in the launched browser, so an http site whose https host
  refuses is loaded the way a visitor's browser loads it.
- A marketplace help footer cloned onto gambling doorway pages is recognized as injected text.

### Removed

- The `machine_translate_error` class (see Changed).
- Reading of `sitemap.xml`.

### Accuracy

On a held-out sample of 500 websites coded in a browser, three-class agreement is 0.934 (Cohen's
kappa 0.895) and four-class agreement 0.918 (kappa 0.877); README section 5 has the table.

## [0.2.0] - 2026-09-18

### Added

- **Failure notes name the cause.** A failed read writes `Error: net::ERR_HTTP2_PROTOCOL_ERROR`
  where it wrote `Error`, trimmed to `ERROR_NOTE_CHARS` (80). Two failure kinds are added,
  `protocol_error` and `connection_closed`, and `timeout` also matches `timed out`. A store written
  before 0.2.0 files these under `unspecified_error`; group the three when comparing old and new
  runs.
- **A retry at the end of each batch.** Rows that failed with `connection_closed`,
  `protocol_error` or `timeout` are read once more on a fresh browser at concurrency 2
  (`RETRY_PASS_KINDS`, `RETRY_PASS_CONCURRENCY`). Timed-out rows are read on `RETRY_PASS_CLOCK_FACTOR`
  times the run's clock, capped at 600 seconds. A retried row ends `(retried on a fresh browser)`.
  `--no-retry-pass` turns it off.
- **`no_dns`**, a failure kind written only when the resolver answers that the host does not exist.
  It is not a class: test `r.classification == 'unreachable' and failure_kind(r) == 'no_dns'`.
- **`parked_domain`**, a failure kind for registrar and parking pages, and `PARKED_HOST`, nine sale
  and parking hosts. A home read that ends on one is rule 2 and `unreachable`.
- **`--strict`** exits 9 when `capture_acceptance` refuses the run or any row has
  `DEAD_DRIVER_NOTE`. Codes 3 and 8 outrank 9; 9 outranks 6.
- **`tool_build` and `judged_build`** on every row: the first twelve hex digits of the sha256 of the
  `core.py` that read the site and of the one that judged it. `build_id()` is exported. Records
  written before 0.2.0 have `''`.
- **`SETTLE_BY_GROWTH`**, off by default: end the page-load wait when the page body no longer grows.
- **`dead_control_no_vendor`**, a seventh hand-coding kind, for an `english_only` result with no
  vendor named where a control was operated and changed nothing.
- **`CONTROL_SCAN_CUT_NOTE`**, written when the clock ended the control scan with a candidate left.
- **Eleven more languages read on the reader's own evidence**: Tigrinya, Nepali, Marathi, Assamese,
  Punjabi, Gujarati, Tamil, Telugu, Armenian, Georgian and Oromo. Ilocano and Cebuano (`ilo`, `ceb`)
  are named from the bundled identifier, beside Tagalog.
- **`MENU_PREFERENCE`.** A full vendor menu (`MENU_SIZE` options or more) is worked in the order
  Spanish, Chinese, Vietnamese, Korean, Arabic, Tagalog, Russian, French, Haitian Creole, Portuguese,
  then page order. A shorter, curated switcher keeps page order.
- **Social feed embeds are removed before a page is read**: Smash Balloon, Custom Facebook Feed,
  Elfsight, POWR, Juicer, SociableKIT and the platform embeds (`FEED_ID`, `FEED_CLASS`, and related
  constants).
- **Quoted testimonials are recorded but not counted.** A container whose class or id contains
  `testimonial(s)` or `review(s)`, or a `<blockquote>`, `<q>` or `<figure>` with `<cite>`, becomes a
  `testimonial` evidence row at rung 1 and is excluded from the class. `<html>`, `<head>`, `<body>`
  and `<main>` are never treated as quotations.
- **Site-builder empty states are not the organization's writing** (`PLACEHOLDER_HOOK`,
  `PLACEHOLDER_TESTID`, `PLACEHOLDER_TEXT`).
- **Contact-detail blocks are not offered to the language identifier.** A block whose share of
  address, price and telephone tokens exceeds `AUX_LISTING_SHARE` (0.29) is skipped.
- `LICENSE.txt` at the repository root.
- Test fixtures `cli_argv`, `cli_env` and `repo_file`, so the suite can test an installed
  package; repository-only tests skip.

### Changed

- **The User-Agent no longer names this project.** `UA` is a plain Chrome string. Counts of
  readable sites measured under the old string are not comparable. robots.txt is still obeyed by default.
- **The live audit and a re-judge read one text** through `_page_text`. The live audit now reads text
  a page ships but does not render (hidden twins, carousel slides, wizard steps) and no longer hides
  menus, headers and footers. Widget furniture is removed from stored bytes as well as the DOM.
- **Function-word lists widened** under a folded-frequency screen: Spanish (48 to 122 words),
  French, Portuguese, German, Italian, Polish, Romanian, Turkish, Vietnamese, Hungarian, Indonesian,
  Latvian and Lithuanian. `les`, `par` and `services` are removed from French; `daca` is excluded
  from Romanian.
- **Codebook rule 9 in non-Latin scripts**: a coordinating conjunction alone no longer clears the
  paragraph test.
- **Devanagari and Bengali particles** are matched on the script's own range, so words with vowel
  signs match whole.
- `SWITCHER_ONLY` is empty; Nepali is separated from Hindi.
- `HOME_SETTLE_MS` and `SCROLL_SETTLE_MS` are named constants (values unchanged).
- `TypeError` and `NameError` inside the control step are re-raised instead of swallowed.
- Reports label the vertical axis "Sufficiency over the site".
- `web/Dockerfile` uses Playwright 1.60.0.

### Fixed

- `auditable_url` refuses `mailto:`, `tel:`, `javascript:` and every other non-web scheme, and
  addresses with credentials; the run exits 6. `retry --your-browser` uses the same test.
- Eleven bot-wall alternatives have a right-hand word boundary (`security check` no longer matches
  `security checklist`, `not found` no longer matches `founded`).
- A challenge that clears while being polled is recorded as the page it became. A borrowed browser's
  page is brought to the front before the poll.
- Four Turkish entries written with a dotted i now also match the dotless spelling.
- Documentation: the `class_for` derivation table, the hand-coding kinds and reading corpus counts
  in USAGE.md, and the language inventory in LIMITATIONS.md 6, now checked by tests.

### Removed

- `UA_CONTACT`.
- `browser_rendered_text` from `REJUDGE_LIMITS`. Rows written by earlier releases keep the code.

### Accuracy

On a live re-read of the 1,992 gold-frame addresses, the capture build and 0.2.0, judged from the
same stored pages, agree with the adjudicated classes at 91.2% and 91.5% (three classes, n = 1,807).
LIMITATIONS 1.1 has the table. The 93.2% agreement and kappa 0.896 on the frozen capture remain the
figures of record for 0.1.0.

## [0.1.0] - 2026-08-05

The first released version. The agreement table in LIMITATIONS 1 was measured against it.
