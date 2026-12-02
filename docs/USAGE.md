# Usage

## 1. Result

```python
from langaccess import audit

r = audit('https://example.org')
r.classification     # 'english_only' | 'machine_translate'
                     #  | 'true_multilingual' | 'unreachable'
r.languages          # ['Chinese', 'English', 'Spanish']
r.by_language        # {'Spanish': {'authorship': 'authored', 'sufficiency': 3}, ...}
r.switcher_languages # what the page's language menu lists
r.authorship         # 'authored' | 'server_plugin' | 'client_widget' | 'unknown_widget' | 'none'
r.sufficiency        # 0..4
r.evidence           # [Evidence(mechanism='inline_text', url='...', quote='...'), ...]
r.rules              # [3, 8, 10]
r.machine_translation # the translation vendor detected, if any
r.audited_at         # '2026-07-29T18:04:11Z', when the site was read
r.tool_version       # which version of the rules read it
r.tool_build         # 'd4c011b3a7f2', the bytes of core.py that read it
r.judged_build       # the bytes that applied the rules, equal to tool_build on a live audit
r.read_quality       # how much reading the result rests on
r.criteria           # {'access': 'read', 'language_pages': ['Chinese', 'Spanish'],
                     #  'passages': [], 'widget': 'none'}
```

`audited_at`, `tool_version`, `tool_build` and `judged_build` appear on every result and in
`to_dict()`. A stored result describes one site at one moment under one set of rules, and a table
without these fields cannot be compared with a table taken at another time.

`tool_build` and `judged_build` are the first twelve hex digits of the sha256 of `core.py` as
installed; `build_id()` returns the value on its own. On a working tree the version label names the
last release, so two different `core.py` files can share one label; the build tells them apart. The
build moves when the rules, constants or crawl change and not when a renderer does. It is `''` on a
record written before the field existed and on an installation whose own bytes cannot be read (a
package running from a zip archive).

`authorship` and `sufficiency` are the two recorded scales from which the three non-`unreachable`
classes are derived. `class_for` implements that derivation, and `tests/test_core.py` writes the table
out cell by cell as `DERIVATION_TABLE`.

`criteria` contains the four observations the class is derived from, C1 to C4 of
[MEASURE.md](MEASURE.md); section 19 lists its keys and values. A translation control that was
operated and changed nothing moves no class: it is recorded in C4 as `criteria['widget'] ==
'broken'` and the class remains `machine_translate`, since a widget can work in one browser and not
another. `broken` is written where a language was chosen on a control of a named widget, the page
did not change, and no route and no other control produced that language. Where no vendor marker
was found there is no widget to have failed, and the observation is left to the note and the review
queue (section 8). Where the clock ends the control scan with a candidate unworked, the note says so.
Older results can contain the retired class `machine_translate_error` for the same observation.

`sufficiency` is not a record of how much was read. It scores what a reader who does not read
English can do with the non-English text the result counted, so a result that counted none scores
0: every `unreachable` and `english_only` reading, and a `machine_translate` one whose second
language is the widget's own output. How much was read is `read_quality` (section 19), and a run is
judged on the share of its crawls whose clock ran out and on the median of `pages_read`.

`languages` and `by_language` include **English**, detected by the same function-word machinery and
paragraph rule as the other Latin-script languages, with the same two axes. It decides no outcome:
`class_for`, `classification_for`, `classification_rules`, `counted_evidence` and both site-level axes never
receive English evidence, and no threshold depends on it. Its absence identifies a site written only
in another language. To drop it:

```python
non_english = [lg for lg in r.languages if lg != 'English']
```

`provenance` is a deprecated name for `authorship`. A capture stored under the key `provenance` is
read under that key permanently by `rejudge`, `read_store` and the judgment functions. The
deprecated names in code (`provenance_of`, `provenance_summary`, the `PROV_*` constants, and
read-only `provenance` properties on `Result` and `Evidence`) remain for one release and are then
removed, with no warning when used.

## 2. Evidence record

`r.evidence` is a list of `Evidence` records, each with these fields:

| field | meaning |
|---|---|
| `mechanism` | `inline_text` (non-English text on a page the visitor lands on), `translated_page` (a separate page, opened through an `hreflang` link, a language-named path, or a guessed path, whose content is not the English page repeated), `translation_plugin` (a server-side CMS plugin marker in the HTML), `language_control` (a control with no address behind it, found by clicking it), `testimonial` (a quotation, inside a container the page publishes testimonials or reviews in) |
| `url` | the exact address the browser was at when the result was made |
| `quote` | the words that decided it |
| `language` | the language named |
| `server_html` | was this language also in the document the server sent, with no JavaScript run |
| `server_plugin` | did that server document carry a CMS translation-plugin marker |
| `authorship`, `sufficiency` | the two axes for this piece of evidence |
| `rules` | the numbers of the classification rules that decided this finding |
| `reach` | whether this finding is on a page a reader arrives at, or behind a control |

`Result.rules` lists the rules that decided the site: the rules on the counted evidence plus the
site-level rules that fired. The numbers index `RULES`, the shipped registry, whose record for each
rule contains a title and the objects in `langaccess.core` that apply it. `rule_titles(r.rules)`
converts the numbers to titles, and the command line prints both.

`testimonial` is the one mechanism the classification never counts. It is written where non-English
text was found inside `<blockquote>`, `<q>`, a `<figure>` with a `<cite>`, or an element whose
`class` or `id` names a testimonial or a review. The words are a visitor's, so the row has rung
1, no `authorship`, and no codebook rule. `counted_evidence` drops it, so no class, language list or
site-level axis moves on it; a language seen only in a quotation appears in `by_language` at rung 0
and not in `languages`. It remains on the record so a study can count testimonials and a reader can see
what the audit set aside. The limits of the container rule are in
[LIMITATIONS.md](../LIMITATIONS.md) section 7.2.

`r.machine_translation` names the translation vendor detected, if any, whether or not it affected
the class.

## 3. Audit options

The keyword arguments on `audit` and `audit_async` are `max_pages`, `deep`, `timeout`, `keep_pages`,
`block_private_hosts`, `respect_robots`, `store` and `escalate`. Three of them need more detail:

- **`respect_robots`** is on by default. `False` is an override for a researcher who has the site
  owner's permission, since it fetches addresses a host has asked crawlers to avoid.
- **`block_private_hosts`** resolves the host of every request the browser makes and refuses those
  that resolve off the public internet. It costs a DNS lookup per host and is off by default; turn it
  on when another party supplied the address list. It is not a guarantee: the fetch resolves the host
  again, so DNS rebinding can slip through. Where that matters, run behind a network egress policy
  that blocks the private ranges.
- **`store='run.jsonl'`** appends one JSON line per audited site, containing the class, the evidence and
  the HTML of every page read. A path ending `.gz` is written compressed.

An async version audits many sites without blocking on each one:

```python
import asyncio
from langaccess import audit_async

async def main():
    return await asyncio.gather(*(audit_async(u) for u in urls))

results = asyncio.run(main())
```

`asyncio.gather` needs a running loop, so it goes inside the coroutine and not inside `asyncio.run`.

## 4. Many addresses

`audit_async` launches a browser per site, which costs one to two seconds and a few hundred
megabytes per site. `audit_many` launches one browser for the whole list:

```python
from langaccess import audit_many

results = audit_many(urls, concurrency=4, timeout=120, store='run.jsonl')
```

`audit_many_async` is the equivalent for code that already has an event loop. Results come back in
the order the addresses were given. Each site has its own browser context, so one site's cookies,
cache, storage and widget state never reach the next site's reading. A site that times out, raises,
or fails twice is returned as a `Result` with the failure in its `note`, and the list continues. One
`robots.txt` is fetched per origin and reused across the batch. Both forms take `on_result`,
`sectors` and `retain`.

When a batch has finished, its rows that failed with `connection_closed`, `protocol_error` or
`timeout` (section 19.1) are read once more on a fresh browser at concurrency 2. Closed connections
and protocol errors use the run's `timeout`; a timed-out row is given twice that, capped at 600 seconds.
The second read replaces the first only where it read at least one page, and either way the note
ends `(retried on a fresh browser)`. The retry runs once, since a row that failed the same way on two
browsers indicates a cause in the site. `store` and `on_result` still receive one row per
address, once. `retry_pass=False`, or `--no-retry-pass`, turns the retry off.

Rows from a host that answered are not retried; `bot_wall`, the HTTP families, `robots_disallow`, `no_dns`,
`parked_domain` and `directory_profile` are refusals by a site or registry. `retry --your-browser`
(section 18) is the route for those.

`sectors` is one label per address, copied onto each `Result.sector` unchanged. `sector_caveat(result)`
returns a one-line warning when a result falls in the stratum the standard agrees with least,
`true_multilingual` on a government site:

```python
results = audit_many(urls, sectors=sectors, store='run.jsonl')      # sectors parallels urls
for r in results:
    if sector_caveat(r):
        print(r.url, sector_caveat(r))
```

`retain=False` frees each result once it has gone to `store` and `on_result`, so memory is bounded
by one batch. It returns an empty list, so results must be taken through `store` or `on_result`:

```python
audit_many(urls, store='big_run.jsonl', on_result=my_writer, retain=False)   # holds one batch
```

To share one Chromium install across runs or machines, set `PLAYWRIGHT_BROWSERS_PATH` to one shared
directory before `python -m playwright install chromium`; a read-only shared mount works for a
cluster; on a single machine, leave it unset.

## 5. Stored captures and re-judgment

A capture taken with `store=` can be judged again later without network access:

```python
from langaccess import rejudge, rejudge_store, read_store

r = rejudge('run.jsonl', 'https://example.org/')
r.classification   # judged over the stored pages, with no network access
r.unreproducible   # the steps of a live audit a stored capture cannot carry
```

`rejudge` calls the same `languages_in`, `language_coverage`, `counted_evidence`, `classification_for` and
`class_for` the live audit calls, and the same reader: `_page_text` receives `page.content()` on a
live audit, which is byte for byte what `store=` writes, and those same bytes on a re-judge. A
capture and a live audit therefore cannot diverge in judgment, and a rule change can be checked
over a whole run in seconds.

A store contains the full HTML of pages other people wrote and hold the copyright to, including any
personal information on them. Keep stores private; publish results, counts and short quoted passages
with their addresses. A store file is scraped data, and a discipline's rules for scraped data apply to it.

Five steps of a live audit cannot be reproduced from stored HTML, and each is named on
`r.unreproducible`:

- the server-document confirmation that decides authorship;
- a clicked language control;
- the locale-route probe behind rule 15;
- whether a page came from the sitemap or a link (only where `READ_SITEMAP` is on, section 15);
- the escalated crawl.

`REJUDGE_LIMITS` contains the full
statement of each, plus a sixth entry for a record that contains no HTML at all, which replaces the
list. A row written by an earlier release can also list `browser_rendered_text`.
`rejudge_store(path)` re-judges every record in a file and `read_store(path)` yields the raw records.

A re-judged result names six provenance fields. `audited_at`, `tool_version` and `tool_build` are
the capture's own: when the bytes were fetched, by which release and build. `judged_at`,
`judged_version` and `judged_build` are this run's.

```python
r = rejudge('run.jsonl', 'https://example.org/')
r.tool_version, r.judged_version    # ('0.2.0', '0.3.0') on a capture judged by later code
r.tool_build, r.judged_build        # ('d4c011b3a7f2', 'd103f9291c8e'), the two files
```

On a live audit both pairs are equal, so a row whose versions or builds differ is a re-judged row.
On a working tree, where two re-judges can share one version label and different code, only the builds tell them
apart. A capture written before `tool_build` existed has `''`.

A version difference is recorded and never refused. The store does not record the crawl SETTINGS,
so a capture taken with `deep=True` and one with `deep=False` cannot be told apart in a file.

## 6. Explanation

`explain` arranges what a result recorded into the working behind its classification, and
`explain_text` prints it for a person:

```python
from langaccess import audit, explain, explain_text

r = audit('https://example.org')
print(explain_text(r))
x = explain(r)       # the same arrangement as a dict
```

The output contains:

- the rules that fired, grouped by the stage that applies them (`Result.rules` is a set, and rule
  order is not application order);
- the evidence behind each rule, with address and quoted words;
- which pieces of evidence the classification counted;
- the two axes per language with the rung named;
- `read_quality`, the whole basis of an `english_only` classification.

Each rule number falls into one of five places:

- **`fired`**: on `Result.rules`.
- **`fired_on_uncounted_evidence`**: on evidence `counted_evidence` did not count, as when an archive
  page's Spanish passed the paragraph checks and rule 13 set it aside.
- **`tested_not_fired`**: the rules `classification_rules` asks on every call, the only negative
  finding on the record.
- **`not_in_code`**: a rule whose registry record lists no code that applies it; none today.
- **`not_recorded`**: the result records nothing either way.

`explain` accepts a `Result` from `audit` or `rejudge`, or a stored row as a dict, so an old row is
explained without being re-judged. On a re-judged capture it lists `unreproducible` with the full
statement of each limit. It judges nothing: `counted_evidence` is the one function it calls.

## 7. Run comparison

`diff_runs` compares two runs over the same addresses and reports what moved:

```python
from langaccess import diff_runs, diff_text

d = diff_runs('before.jsonl', 'after.jsonl')
print(diff_text(d))
d['unreachable']['toward']   # the sites that stopped being readable
d['sites']['only_in_a']      # addresses in the first run and not the second
d['moved']                   # every site that changed, with both results of each
```

Both arguments are paths to JSON-lines files, as `--json --output` and `--store` write, or iterables
of records. A path ending `.gz` is read compressed. A site written twice in one file is the store
appending, and the last row is compared, as `rejudge` does; the number collapsed is reported.

Movement toward `unreachable` is reported separately and first and never netted against anything,
since a bot wall, a slower machine or a shorter timeout all produce it. Recovery from `unreachable`
is excluded from the tallies too, since a site becoming readable has not gained a language. The
classification, language and authorship counts are over `compared`, the sites read in both runs, and the
counts account for every address: `sites['both'] == compared + len(unreachable['toward']) +
len(unreachable['away']) + unreachable_in_both`.

An address present in one run only is counted and named in `sites['only_in_a']` and
`sites['only_in_b']`. The human summary prints those counts before any tally, and lists names up to
twenty with the remainder stated; the full list is in the dict.

## 8. Hand-coding queue

`needs_human` reads the classification, `read_quality`, `authorship`, `declared_off_site`, the note and
`machine_translation`, and answers whether one result needs a person:

```python
from langaccess import needs_human, unsettled_reason, review_queue, write_review

needs_human(r)        # True for a result this package could not settle
unsettled_reason(r)   # why, in a sentence, or '' where it is settled

q = review_queue('run.jsonl')
q['records'], q['unsettled']    # what was scanned, and what needs a person
write_review(q, 'review.csv')   # the sheet, one row per unsettled site
```

Seven states are flagged:

- `unreachable`, always, since nothing is established about the site's languages.
- `english_only` where `read_quality['sufficient']` is false or the record has no `read_quality`,
  since `english_only` is the only class that asserts an absence.
- A classification that is not one of the package's classes, the empty string included.
- `authorship` of `unknown_widget`: a control labeled Translate that no vendor pattern names, with
  no non-English text found. One click resolves it.
- `dead_control`: a classification of `machine_translate_error`, which only older stores contain. A current
  reading records the same observation as `criteria['widget'] == 'broken'` under
  `machine_translate`, which is not flagged.
- `dead_control_no_vendor`: an `english_only` record whose note says a clicked language control
  changed nothing and whose `machine_translation` is empty. Rule 16 needs a named widget, so with no
  vendor there is nothing for C4 to record as `broken`. Restricted to `english_only`, since beside
  the other classes the observation decides nothing.
- A record whose every non-English language was named only by an alternate pointing at another site.
  An organization's own second domain and a lapsed domain now serving a squatter look the same in
  the markup; one look at the address resolves it.

None of these moves the classification. Each kind keeps its own name on the sheet with the sentence a coder
acts on. `review.KIND_ORDER` is the ordered list of kinds and `KIND_TITLE` the summary line for each; a kind missing
from either fails a test.

Not flagged:

- an insufficient search behind `machine_translate` or `true_multilingual`, since those
  classifications are based on something found;
- an `english_only` classification on a search the record calls sufficient;
- a language menu with entries the package cannot name (the sheet prints that count beside the menu).

```
langaccess review run.jsonl -o review.csv
langaccess review run.jsonl -o review.csv --fail-on-empty
```

The sheet has one row per unsettled site, in these columns:

| column | what it holds |
|---|---|
| `url` | the address |
| `classification` | the class the package returned |
| `reason` | why the result is unsettled, as a sentence, including the note where the result left one |
| `audited_at` | when the site was read, since a coder opening it today may be looking at a different page |
| `pages_read` | how many pages were read |
| `crawl_stopped_by` | the stop reason, in words, with the count of locale-tree addresses the site advertises that were found and not read |
| `languages` | the languages the classification counted |
| `widget` | the translation vendor detected, if any |
| `switcher` | what the site's language menu offered, and how many of its entries this package cannot name |
| `declared_off_site` | how many of the page's declared alternates give an address on another site, and which languages no alternate on this one named |
| `evidence` | the words behind the first findings, each with the address it was read at |
| `human_classification`, `human_languages`, `note`, `coder`, `coded_at` | blank, for the person |

The file is UTF-8 with a byte order mark, so Khmer, Arabic or Amharic quotations open correctly in
Excel.

### 8.1 Contested shapes

`contested` flags a result the package did resolve whose SHAPE is where the validation's blind coders
disagreed with each other. It never overlaps with `needs_human`: an unsettled result returns an
empty tuple.

```python
from langaccess import contested, contested_reason, CONTESTED_KINDS, CONTESTED_TITLE

contested(r)          # ('fragment_beside_widget',), and often ()
contested_reason(r)   # why, in a sentence, or '' where no shape holds
CONTESTED_KINDS       # the three names, in the order the summary prints them
CONTESTED_TITLE       # {name: the shape in words}
```

The three shapes:

- `fragment_beside_widget`: a named widget, a classification of `true_multilingual`, and authored evidence
  at the notice rung and no higher, so the classification turns on whether one authored passage outweighs
  the widget.
- `one_language_notice`: one non-English language, at notice level, deciding the class alone with no
  second language corroborating it.
- `locale_mirrors_over_a_reading`: a `machine_translate` result in which rule 17's mirror count set
  aside authored evidence the site already had.

The flag changes no result or field. A contested result counts as
resolved everywhere, so the number of results a person must resolve is reported separately.

`review_queue` reports both counts and puts the contested rows at the end of the sheet:

```python
q = review_queue('run.jsonl')
q['unsettled']         # results a person MUST settle
q['contested']         # settled results carrying one of the three shapes
q['contested_kinds']   # {'fragment_beside_widget': 12, 'one_language_notice': 5,
                       #  'locale_mirrors_over_a_reading': 2}
q['rows']              # the unsettled rows first, the contested rows after them
```

A contested row's `reason` column contains `contested_reason` instead of `unsettled_reason`. A record
with no `sufficiency` field has neither shape, so a run written before that axis existed is not
flagged wholesale.

`langaccess review` writes no sheet when `unsettled` is zero, whatever the `contested` count, and prints
the counts instead. To get the contested rows on their own, write them out of `q['rows']` or filter
with `contested` directly, as section 20 does.

## 9. Sheet ingest

```
langaccess ingest review.csv run.jsonl              # writes over run.jsonl
langaccess ingest review.csv run.jsonl -o final.jsonl
langaccess ingest review.csv run.jsonl --dry-run    # report only
```

```python
from langaccess import ingest_review, write_records, hand_coding

records, report = ingest_review('review.csv', 'run.jsonl')
report['applied']            # the addresses a person settled
write_records(records, 'final.jsonl')
```

A human classification wins over the machine's **and is recorded as one**:

- The record keeps every field.
- Its `classification` becomes the coder's.
- Its `languages` become the coder's where the sheet names any.
- An evidence entry with `mechanism` `hand_coding` is appended, containing the machine's classification
  and languages, the coder's note, and the coder and date where given.

`hand_coding(record)` returns that entry:

```python
share = sum(1 for rec in read_store('final.jsonl') if hand_coding(rec)) / n
```

`hand_coding` is outside `OWN_MECHANISMS`, the tuple `counted_evidence` tests, so a hand coding is
never counted back into a machine judgment.

A blank `human_classification` is counted and left alone. A blank `human_languages` leaves the machine's
list unchanged, and `none` in that cell clears it.

The sheet is rejected whole (`SheetRejected`, exit 5) and nothing is written when any row cannot be
applied:

- an address not in the run;
- an address written twice;
- a row with no address;
- a `human_classification` outside the package's classes.

Every fault is named with its spreadsheet row number.

The coded run is written over `RUN` unless `-o` names another path, written whole and then moved
into place. A sheet with every coder column blank returns the run unchanged, byte for byte.

`--rejudge` on a coded run re-derives the machine classification from the stored pages and does
not apply the hand coding.

## 10. Site report

`report` renders one site as one document for the organization whose site was read, such as a city
clerk or a hospital's language-access officer.

```python
from langaccess import report, report_text, report_html, write_report

print(report_text(r))
write_report(r, 'example.html')      # one HTML file, fetching nothing from anywhere
write_report(r, 'example.txt')       # the same document as plain text
d = report(r)                        # the same arrangement as a dict
d['sections']                        # the sections the rendered document holds, in order
```

```
langaccess report run.jsonl https://example.org -o example.html
langaccess report run.jsonl                       # the only record in the run, printed as text
langaccess report run.jsonl --all --dir reports/  # one document per address in the run
```

The document gives:

- the class, with a sentence saying what it means;
- each language with both axes and what each rung means;
- every quotation with the address it was read at;
- the rules that decided the class, and separately the rules that read a finding the class did not
  count;
- what the search covered and what it did not;
- the date and version.

It states these limits in both forms and at the foot:

- The package makes no determination of compliance with any federal or state law, regulation, or
  professional guidance on interpretation, and holds no threshold at which a site becomes adequate.
- It does not judge translation quality.
- A website is not a service.
- An absence covers only the pages read.
- A result does not hold for later dates.

Those five statements are `langaccess.REPORT_LIMITS`, the part of the module to change most
carefully.

A capture written with `store=` lists every page the crawl read, and the document names them; a
plain result row contains no page list, so the document names only the addresses its findings were
quoted from and says so.

`report` raises `NothingToReport` for a record that never contained a result: no address, or no class,
evidence, languages and record of the search. A site that was not read is a result and receives a
document. `--all` names every empty record on its own line and exits 4 when no record contained a result.

The HTML form fetches no stylesheet, script, font or image, so it opens the same offline. Every
`href` in it is one of the site's own addresses. Quotations are escaped and have `dir="auto"` for
right-to-left scripts. `--format` chooses the form where the output path does not; with neither,
text is printed.

## 11. Jupyter

A notebook already has an event loop running, so await directly:

```python
from langaccess import audit_async

r = await audit_async('https://example.org')
```

`audit(url)` and `audit_many` also work in a notebook: with a loop already running they run on a
helper thread with a loop of its own.

## 12. Command line

```
langaccess https://example.org https://other.org
langaccess --json https://example.org           # one JSON object per line
langaccess --concurrency 4 url1 url2 url3 ...    # audit several URLs at once
langaccess --deep --timeout 240 https://example.org   # slower routes, capped per site
langaccess --from-file sites.txt                 # one address per line, # comments skipped
langaccess --json --output out.jsonl --from-file sites.txt
langaccess --shared-browser --concurrency 8 --from-file sites.txt   # one browser for the run
langaccess --shared-browser --no-retry-pass --from-file sites.txt   # without the second reading
langaccess --block-private-hosts --from-file addresses-from-elsewhere.txt
langaccess --store run.jsonl.gz --from-file sites.txt      # keep every page read
langaccess --resume out.jsonl --json --output out.jsonl --from-file sites.txt  # carry on
langaccess --rejudge run.jsonl.gz                # judge the stored pages again, no network
langaccess --explain https://example.org         # the rules, evidence and axes behind one classification
langaccess --explain --rejudge run.jsonl https://example.org    # the same, off a stored capture
langaccess --json --explain --from-file sites.txt          # one explanation object per site
langaccess calibrate --from-file sites.txt -n 20 # settings measured on this machine, before a run
langaccess calibrate --demo                      # one address, to see the tool work before a list
langaccess diff run_a.jsonl run_b.jsonl          # what moved between two runs of one frame
langaccess diff --json run_a.jsonl run_b.jsonl   # the same comparison as data
langaccess review run.jsonl -o review.csv        # the results that need a person, as a sheet
langaccess ingest review.csv run.jsonl           # the filled sheet, back into the run
langaccess report run.jsonl URL -o site.html     # one result, as a document about one site
langaccess report run.jsonl --all --dir reports/ # one document per address in the run
langaccess depth capture.jsonl                   # how far each language reaches into the pages read
langaccess retry run.jsonl --your-browser -o retried.jsonl   # the unreachable rows, again
langaccess --ignore-robots https://example.org   # override, with the owner's permission
langaccess --max-pages 12 --timeout 300 https://example.org   # a wider read, and clock to pay for it
langaccess --delay 1 --from-file sites.txt       # wait a second before every page fetch
langaccess --min-median-pages 2 --from-file sites.txt   # move the run-level acceptance floor
langaccess --max-thin-share 0.4 --from-file sites.txt   # move the run-level thin-reading ceiling
langaccess --strict --from-file sites.txt        # exit 9 if the finished run is a degraded one
langaccess --version
```

The human-readable output prints the two axes, the per-language breakdown, the rules by number and
title, and the note. Results print in the order the addresses were given, each as soon as the ones
before it are ready. A site that raises an error is reported as `unreachable` with the error in its
`note`; a browser that cannot be started is not a site error (exit 3, section 13).

`--shared-browser` runs the batch through `audit_many_async`, one browser for the whole run.

`--explain` replaces the summary with the working behind each classification (section 6), on a live address
or, with `--rejudge`, on a stored capture. With `--json` each site is one explanation object; the
`--output` file still receives the result row.

`--strict` changes the exit code and nothing else. The run writes every row as usual, then exits 9
when `capture_acceptance` refuses the finished run or when any row has the note written for a site
that answered nothing on every browser driver it was offered.

Every address is checked before any browser starts, whether from the command line or
`--from-file`. A string that is not an address is not audited and receives no classification; it is named on
stderr with the reason and the run exits 6 (section 13).

A string opening with a scheme token and a colon is an address only when a port number follows the
colon, so `example.org:8080/x` and `localhost:8000` are addresses and `mailto:`, `tel:`, `sms:`,
`javascript:`, `data:`, `file:`, `ftp:` and `about:` are not. Adding `https://` to `mailto:a@b.c`
would produce a URL whose user name is `mailto:a` and whose host is `b.c`. An address naming a user
or password before the host is refused for the same reason.

`--from-file` reads a UTF-8 text file with one address per line, skipping blank lines and lines
beginning with `#`; `--from-file -` reads standard input. Each of these produces one sentence on
stderr and exit 2:

- a missing path;
- a directory;
- a non-UTF-8 file;
- a file with no addresses.

`--output PATH` appends each JSON line as the result is produced, so a terminated run retains what it
finished. It needs `--json`; without it the command line says so once on stderr and continues.

`--resume PATH` continues an interrupted run. PATH is the `--output` or `--store` file the first
attempt was writing; both are flushed per row. The addresses already in it are dropped from the list
and the counts are printed: rows read, addresses skipped, addresses left. The match is on
`requested_url`, so a redirected site is not read twice; a file written before that field existed is
matched on `url`, and the number of such rows is printed. An `unreachable` row counts as done
(`retry` re-reads those).

A file another build wrote is refused: when any row in PATH names a `tool_build` other than the
running one, the command ends and prints each build with its row count. `--resume-mixed-builds`
continues and prints the same counts on stderr; rows must then be told apart by `tool_build`. Rows
written before the field existed resume as usual.

```
langaccess --resume out.jsonl --resume-mixed-builds --json --output out.jsonl --from-file sites.txt
```

`calibrate`, `diff`, `review`, `ingest`, `report`, `depth` and `retry` are the seven subcommands.
`diff`, `review`, `ingest`, `report` and `depth` read files and contact no site.

- **`calibrate`** reads a sample of the caller's list, whose results it discards (section 12.2).
- **`diff`** compares two runs (section 7); `diff --json` prints the comparison as one JSON object.
- **`review`** writes the hand-coding sheet (section 8).
- **`ingest`** reads the filled sheet back into the run (section 9).
- **`report`** renders the site report (section 10).
- **`depth`** measures language depth over a capture (section 17).
- **`retry`** reads again the rows a clean browser could not read (section 18).

### 12.1 Run settings

- **`--max-pages N`** is the base of the page budget per site, 6 by default. The crawl spends
  `N + 4` pages on an ordinary crawl and `N + 16` with `--deep` (section 14). Escalation can read past
  the budget on a site about to be called `english_only` on an insufficient search. Raising the
  budget without raising `--timeout` reads no further, since the clock runs out first.
- **`--delay SECONDS`** waits before every page fetch, immediately before the page load, so it paces
  requests rather than batches. The pause is paid out of the site's own clock: raise `--timeout` by
  roughly the delay times the page budget, or the run comes back shallow and misclassified. The command
  line warns when `--timeout` is under twenty times `--delay`.
- **`--ignore-robots`** forces `--delay` to at least one second and says so if a smaller value was
  given.
- **`--min-median-pages N`** and **`--max-thin-share SHARE`** move the run-level acceptance
  thresholds, four pages and 0.25 by default (section 12.2). `capture_acceptance` returns the
  thresholds it judged against in `min_median_pages` and `max_thin_share`, so a run that passed on
  lowered thresholds records them.

From Python, `set_acceptance(min_median_pages, max_thin_share)` and `set_page_delay(seconds)`
are process-wide settings imported from `langaccess.core`:

```python
from langaccess.core import set_acceptance, set_page_delay

set_page_delay(1.0)                                    # before every page fetch, for the process
was = set_acceptance(min_median_pages=2, max_thin_share=0.4)   # returns the pair it replaced
```

### 12.2 Calibration before a long run

A setting that reads properly on a fast connection with spare cores will exhaust its clock on a
laptop, and the run comes back sooner, looking finished, with `english_only` where a language was.
Measure the timeout on the machine that will do the run; a value copied from this document can be
wrong for another machine. Twenty addresses take a few minutes.

`langaccess calibrate` does the measurement and prints the command for the full run:

```
langaccess calibrate --from-file sites.txt -n 20      # the head of your own list
langaccess calibrate --from-file sites.txt --for 4000 # project the hours over a list this long
langaccess calibrate --demo                           # one address, before you have a list
langaccess calibrate --from-file sites.txt --json     # the whole calibration as data
```

The sample is the head of the given list, so it meets the hosts, page weights and redirects the real
run will meet, and the package ships no demo list that would load other people's sites. `--demo`
reads the author's own site.

It walks a ladder of settings and ends at the first rung `capture_acceptance` accepts:
`--timeout 120 --concurrency 4`, then `--timeout 240 --concurrency 4`, then `--timeout 480
--concurrency 2`. The clock rises first, and concurrency only comes down. Its four options:

- **`--quick`** shortens the ladder to two.
- **`--attempts N`** ends after N rungs.
- **`--delay SECONDS`** probes with the real run's pause so the projection includes it.
- **`--ignore-robots`** probes disallowed addresses and forces the same one-second minimum delay as
  the main command.

**The rung it ends on is a minimum**: the least setting that passed on the probe (twenty addresses
unless `-n` says otherwise). Confirm it on a hundred sites of the real list before committing days of
clock to it: a timeout accepted on twenty addresses can still cut many crawls short, and a short
crawl misses language pages, so classifications move toward `english_only`. Raising `--concurrency`
past what the machine can do has the same effect: at 24, a run read a median of one page per site
and reported its classifications as usual.

Each rung prints on stderr:

- seconds per site;
- how many addresses produced a result;
- how many exhausted the clock;
- how many searches were sufficient against the ceiling in force;
- the median pages against the minimum in force.

Stdout prints the chosen setting, the projected hours over `--for`
addresses or the list, and the command to run. Probe results are discarded, so every site in the
real run is read under one setting. It exits 0 when a rung was accepted and 1 when none was.

The same figures can be read by hand off an ordinary run:

```
head -20 sites.txt > calibrate.txt

langaccess --from-file calibrate.txt --json --output cal_a.jsonl \
    --shared-browser --concurrency 4 --timeout 180
```

Read four things, in this order. The first three are taken from `read_quality` on each result.

1. **How many results exhausted the clock.** `clock_exhausted` true on most sites read means the
   timeout is too short for this machine.
2. **How many searches were sufficient.** `sufficient` has to be true on more than 75% of the sites that
   produced a result, which is what the run-level acceptance check tests.
3. **The median of `pages_read`**, over the sites that produced a result. Four is the minimum.
4. **Seconds per site**, the wall clock divided by the number of addresses, which projects the full
   run.

```python
import json
rows = [json.loads(l) for l in open('cal_a.jsonl', encoding='utf-8')]
read = [r for r in rows if (r['read_quality'].get('pages_read') or 0) > 0]
print('read           ', len(read), 'of', len(rows))
print('clock ran out  ', sum(1 for r in read if r['read_quality'].get('clock_exhausted')))
print('sufficient     ', sum(1 for r in read if r['read_quality'].get('sufficient')), 'of', len(read))
print('median pages   ', sorted(r['read_quality']['pages_read'] for r in read)[len(read) // 2])
```

If the run printed no warning about the result being too shallow to compare, the settings are adequate. If
it printed one, change one thing and measure again:

| what the calibration showed | what to change |
|---|---|
| most results exhausted the clock | raise `--timeout`, and lower `--concurrency` if the machine is loaded |
| clock survived, median pages still under four | raise `--max-pages`, and raise `--timeout` with it |
| clock survived, gate accepted, too slow to finish | raise `--concurrency` a step at a time, re-measuring each step |
| `--delay` set and clocks exhausting | raise `--timeout` by about the delay times the page budget |

Raising `--concurrency` can be counterproductive: more sites at once makes each slower on a busy machine and
pushes results back into `clock_exhausted`. Re-measure after every step. At 20 seconds a site, a
thousand addresses take about six hours.

### 12.3 Cost of the wrong setting

Over twenty addresses, `--timeout 45 --concurrency 8` finished in 53 seconds: every one of the
sixteen sites that produced a result had exhausted its clock, the median site had read one page,
escalation never fired, and the run-level acceptance check refused the result. `--timeout 180 --concurrency 4`
took 470 seconds, the clock survived on fourteen of sixteen, the median site read fifteen pages, and
the check accepted it. Six of the twenty classifications differed, all the same way: `english_only` and
`machine_translate` under the short clock became `true_multilingual` under the long one, with
Spanish, Korean and Chinese found on sites the fast run had called English-only.

## 13. Exit codes

| code | meaning |
|---|---|
| 0 | the run was performed. The code states nothing about the classes: a file of addresses that all returned `unreachable` because the sites refused the crawler exits 0, because that is a result |
| 1 | `calibrate` only: the ladder ran out with no rung the run-level gate accepted, so the command has no setting to recommend and says what the last attempt refused on |
| 2 | argparse could not parse the command line; `calibrate` was given no addresses at all; or `--from-file` was given a path that does not exist, a directory, or a file that is not UTF-8 text. The path and what is wrong with it are named in one sentence on stderr |
| 3 | no browser could be started, so nothing was read. The run stops where it stands, the addresses below that point produce no result at all, and the sentence stating what to install is printed once on stderr. `retry` answers with the same code when no browser is listening where `--cdp` points, and prints the three start commands |
| 4 | a stage produced nothing: a run file holding no records, a `review --fail-on-empty` that found nothing to review, an `ingest --fail-on-empty` whose sheet applied nothing, a `report` over a record that never held a result, a `report --all` in which no record did, a `retry` over a run file holding no records |
| 5 | a review sheet that cannot be applied to the run it was given with. Nothing was written and every fault is named on stderr |
| 6 | at least one of the strings given as an address is not one. Each is named on stderr with the reason, none of them was audited, and none appears in `--json` output or in a `--store` file. The addresses that are addresses were audited as usual, and the summary line carries both counts |
| 7 | a finished file could not replace its target, because another program held it open. The new run is complete beside the target under a temporary name, the message gives that path, and renaming it over the target finishes the job |
| 8 | the run's own store stopped taking writes (disk full, path revoked); the run stops where it stands, what was appended is safe, and no site after the failure gets a row |
| 9 | `--strict` only: the run finished and wrote everything it writes, and the reading it produced is one `capture_acceptance` refuses or one in which a site answered nothing on every browser driver it was offered. The reason is printed on stderr with the counts behind it. Without `--strict` the same run exits 0, because a run full of sites that refuse a crawler is a result |

Code 9 judges the run after the end-of-batch retry of section 4: a row the retry recovered counts as
read, and one it did not counts as unread. The same list run with
`--no-retry-pass` can therefore exit 9 where the default run exits 0.

Code 3 outranks code 6, and codes 3 and 8 outrank code 9, since a run that ended early covers only part of
the list. Code 9 outranks code 6; the line naming the rejected strings is printed either way.

A run whose list contains both addresses and non-addresses ends with a line giving the denominator,
`langaccess audited 996 of the 1000 strings given; 4 were not addresses`. A rejected string is not an
`unreachable` row and is in no output file.

`depth` exits 4 on a run file containing no records and 0 on any run it could read, including one in
which no record contained pages. Its output states how many records were read, how many contained pages, and
how many contained none, naming each of the last. A pipeline tests `len(depth_run(path)['measured'])`.

## 14. Deep pass

A default crawl follows what a site declares: `hreflang` tags, links whose path names a language, and
a short list of guessed codes such as `/es`. `deep=True` (or `--deep`) also:

- requests the language's own word as a path (`/korean` as well as `/ko`);
- reads more interior pages;
- re-examines a page whose body returned empty instead of recording it unreadable.

```python
audit('https://example.org', deep=True, timeout=240)
```

Interior pages are read in either mode. Links whose path or visible text matches a keyword list
(services, programs, contact, staff, classes and similar) are followed first; when nothing matches,
the crawl falls back to ordinary shallow same-site links. A page opened that way is read one hop
further, following up to sixteen interior links from it (`INTERIOR_LIMIT`).

An ordinary audit reads `max_pages` plus `PAGE_BUDGET_EXTRA` pages, ten a site with the defaults of
6 and 4. `deep=True` raises `max_pages` to at least 14 and adds 16. An `english_only` result whose
`read_quality['sufficient']` is false, or that left an advertised locale tree unread, escalates and
reads further unless `escalate=False`.

`timeout` caps the whole audit of one site, in seconds. Set it on any run over more than a handful
of sites: a site with many language controls can otherwise take most of an hour. The crawl ends
queueing pages before the time expires and judges what it read, so a long site returns as a result
with a note and not as `unreachable`.

## 15. Sitemap

The crawl does not read the site's sitemap. A page reachable only through `sitemap.xml` is not
reachable for a visitor. C2 counts the home page, the pages it links, and pages one click further
([MEASURE.md](MEASURE.md), C2 condition 2). `READ_SITEMAP` in `langaccess.core` is `False`.

An HTML site map, an A-Z index and a search page are treated the same way. A link from the home page
whose address matches `INDEX_PAGE_RX` (`/sitemap`, `/site-map`, `/sitemap.aspx`, `/a-z`,
`/az-index`, `/search`, or a query string with `s=`, `q=` or `searchphrase=`) is not followed as a
hop. The filter applies to links from the home page only; a site-map page linked from an interior
page is not filtered at the second hop.

Setting `READ_SITEMAP` to `True` selects a more lenient search, and results taken that way
measure something other than the default. The crawl then also follows the index pages
`INDEX_PAGE_RX` names, tries `/sitemap.xml`, `/sitemap_index.xml` and `/wp-sitemap.xml` in that
order, and queues up to forty same-site addresses from the first one that answers. A sitemap index
is followed one level down and only on the same site, and documents are skipped by extension.

## 16. Crawler conduct

The crawler reads public pages one at a time within a site, with a real browser, waiting for each
page to render. It is not built for high-volume crawling; keep concurrency low on runs over many
sites.

**robots.txt is read and obeyed by default.** A disallowed address is skipped and the audit
continues; only a disallowed home page ends the audit, as a site that was not read.
`respect_robots=False` and `--ignore-robots` are overrides for a researcher who has the owner's
permission.

Divergences from [RFC 9309](https://www.rfc-editor.org/rfc/rfc9309.html):

- A robots.txt that cannot be fetched, or answers with any status other than 200, imposes no
  restrictions (the RFC requires complete disallow on a server or network error, which would turn a
  momentary error into an unread site).
- The cache stores one robots.txt per origin for the life of the process with no expiry (the RFC says
  SHOULD NOT exceed 24 hours).
- `Crawl-delay` is not honored.
- The parse limit is 512,000 bytes (RFC 9309 section 2.5's 500 kibibytes).
- The fetch timeout is five seconds.

**The crawler sends a plain browser string.** The user agent is an ordinary Chrome string, used by
the rendered read, the plain fetch and the robots.txt fetch alike. It contains no contact comment,
because some servers refuse a crawler string that names itself, and each refusal is an
`unreachable` row. It is set explicitly because headless Chromium's default names itself
`HeadlessChrome`. A site owner who wants this crawler to skip their site uses the address in section 10 of
[CONTRIBUTING.md](../CONTRIBUTING.md).

## 17. Language depth

A class answers whether a language is provided, not how far it extends: a site whose Spanish is one
page of fifteen and a site whose Spanish mirrors the whole tree both read `true_multilingual`.
`depth_of` measures that over the pages a stored capture contains.

```python
from langaccess import depth_of, depth_run, read_store

for record in read_store('capture.jsonl.gz'):
    d = depth_of(record)
    if d is None:
        continue                   # this record kept no pages, so depth is unmeasurable for it
    d['pages_read']                # the denominator, the pages this capture holds
    d['pages_by_language']         # {'English': 15, 'Spanish': 3}
    d['share']                     # {'English': 1.0, 'Spanish': 0.2}, against pages_read
    d['against_english']           # {'Spanish': 0.2}, against the English page count

run = depth_run('capture.jsonl.gz')
run['records'], run['measured'], run['no_pages']
```

```
langaccess depth capture.jsonl.gz
langaccess depth capture.jsonl.gz --json
```

The input is a capture, as `--store` and `retry --keep-pages` write. A run written by
`--json --output` contains no page markup, so every record in it lands in `no_pages`. `depth_of` returns
`None` for such a record, since zeros would claim the languages appear on no page.
`depth_run` counts and names those records, and the command line prints the three counts before any
per-site figure.

`against_english` is absent where no page has English, so take it with `.get`.
`languages_unrestricted` is present, and `True`, only where the record had no `languages` field.

The measure is over the pages the capture CONTAINS, so it inherits the crawl's page budget, routes and
unread locale addresses (`read_quality['unread_locale_links']`); a share of the read pages is not a
share of the site. A page counts for a language when `languages_in` finds it in the page's text, the
same detection the classes use, and a bilingual page counts once in each language. The count is
restricted to the record's own `languages` plus English (rule 8): a raw re-read cannot exclude the
site's own name, and without the restriction an organization named in its community's language would
show that language on every page.

No depth figure is validated; no coder ever assigned a depth. It moves no result and writes no
field.

**Which language a full vendor menu is driven to.** A switcher of `MENU_SIZE` labeled options or
more is driven in a fixed order, Spanish, Chinese, Vietnamese, Korean, Arabic, Tagalog, Russian,
French, Haitian Creole and Portuguese, then the rest in page order; otherwise the worked controls
would be the alphabetically first languages. Labels are resolved through the switcher vocabulary, so
a menu written in its own languages is ordered the same way, and an unresolved label keeps its place
behind the resolved ones. A smaller, curated switcher keeps page order. Only which control is worked
first changes: no rule reads the order, and a menu whose controls do nothing is still a dead
control. The order is `MENU_PREFERENCE`; no figure here depends on it.

## 18. Retry of unreachable rows

A bot wall that challenges a fresh headless browser seldom challenges a person's own browser, with
its own profile, history and network. `retry` attaches to that browser over the DevTools protocol
and re-reads exactly the rows a clean browser could not read.

This differs from the end-of-batch retry of section 4, which is automatic and covers only
`connection_closed`, `protocol_error` and `timeout`. `retry --your-browser` needs a person at the
machine and covers the rows where the site answered and refused.

The page is brought to the front before the challenge poll, since a background tab is throttled. A
challenge that clears loads a new document and destroys the poll's execution context; that error is
treated as the challenge clearing and the poll continues.

**Start a separate Chrome profile with `--user-data-dir`, and keep it open.** One of these, on the
platform you are on:

```
Windows  chrome.exe --user-data-dir=%TEMP%\la-retry --remote-debugging-port=9222
macOS    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
             --user-data-dir=/tmp/la-retry --remote-debugging-port=9222
Linux    google-chrome --user-data-dir=/tmp/la-retry --remote-debugging-port=9222
```

A debugging port on your everyday profile lets any local process, and any page that can connect to
127.0.0.1, read the cookies and sessions of every site you are signed in to while the window is open.
`--user-data-dir` gives the retry a profile with a real browser's fingerprint and none of your
logins. The package does not check which profile the browser uses.

```
langaccess retry run.jsonl --your-browser -o retried.jsonl
langaccess retry run.jsonl --your-browser -o retried.jsonl --timeout 180 --keep-pages
langaccess retry run.jsonl --your-browser -o retried.jsonl --cdp http://localhost:9333
```

- **`--your-browser`** is required and takes no value, so borrowing the browser is always explicit.
- **`-o/--output`** is required and is where the updated run is written.
- **`--timeout`** bounds each site and defaults to 120 seconds; a site that exceeds it remains
  `unreachable` with the timeout in its note and is counted in `timed_out`.
- **`--cdp`** is where the browser is listening, `http://localhost:9222` by default
  (`RETRY_DEFAULT_CDP`).
- **`--keep-pages`** stores the pages of the retried reads, as `--store` does.

**What the retry refuses to open.** Pointed at your own browser on your own network, an address from
a file is an instruction: `http://169.254.169.254/` is a cloud metadata service and
`http://192.168.1.1/admin` is a router. So the retry admits `http` and `https` only, ports 80 and
443 only, and refuses a private, loopback, link-local or reserved host both by literal address and
by passing `block_private_hosts=True` to every read. Scheme, port and shape are checked by
`auditable_url`, the same check the command line uses; each of the eight non-web schemes that module
names is refused with a reason naming the scheme. A refused address is never opened and is counted:
`report['refused']` contains one `(url, reason)` pair per address, and the printed summary lists them under
`refused, never opened`.

**Fields on a retried record.** Only the records `needs_human` queues as unread are
retried; everything else passes through unchanged. Every retried record has
`read_with_user_browser` set to `True`, and stores the result it replaced under `clean_room_classification`.
A `site_id` already on the record is kept.

```python
import asyncio
from langaccess import retry_unreachable_async, retry_text, write_retry

records, report = asyncio.run(
    retry_unreachable_async('run.jsonl', timeout=180, output='retried.jsonl'))
write_retry(records, 'retried.jsonl')
print(retry_text(report, output='retried.jsonl'))
```

| key of `report` | what it holds |
|---|---|
| `records` | how many records the run held |
| `unread` | how many of them a clean browser could not read |
| `retried` | how many were opened through your browser |
| `now_read` | how many came back as something other than `unreachable` |
| `still_unreachable` | how many did not |
| `timed_out` | how many of those hit `--timeout`, counted inside `still_unreachable` |
| `refused` | `(url, reason)` for every address never opened |
| `moved` | `(url, classification)` for every site that stopped being unreachable |

`retry_unreachable_async` takes the run as a path or as records, and a `browser` argument for tests.
The attached browser is never closed; the Playwright connection is closed and every context the
audit opened is closed. With `output`, each retried record is appended to `<output>.part` as it
lands, so an interrupted run retains what it read; `write_retry` then writes the whole file to a
temporary beside the destination, renames it, and removes the `.part` file. A browser that is not
listening raises `langaccess.retry.BrowserNotAttached` (not a top-level export); the command line
exits with code 3 and prints the three start commands above.

## 19. Output fields

**Join on `requested_url`, not on `url`.** `url` is where the browser ended, so a site that
redirects comes back under a name not in the input list. `requested_url` is the string the caller
gave.

One audited site is one JSON object, `Result.to_dict()`, which `--json`, `--json --output`,
`--store` and `write_records` write and `read_store` reads back. Every field below is present on
every row the current build writes, whatever the classification, except `pages`, written only when pages
were asked for. Rows from earlier builds can lack later fields, so take values with `.get` when the
writing build is unknown.

| field | what it holds | always present |
|---|---|---|
| `url` | the address that was read, which is where the browser ended up | yes |
| `requested_url` | the address as it was given, before a scheme was added and before any redirect | yes on this build, `''` on a row written before it existed |
| `classification` | `english_only`, `machine_translate`, `true_multilingual` or `unreachable` (older results can also contain `machine_translate_error`) | yes |
| `languages` | the languages the classification counted, English included | yes, and empty on an unread site |
| `evidence` | the findings, each an `Evidence` record as a dict; the fields are in section 2 | yes, and empty where nothing was found |
| `machine_translation` | the translation vendor detected, if any, whether or not it moved the class | yes, and `''` where none was |
| `pages_read` | how many pages were read | yes |
| `note` | what happened, in words, where anything did: a timeout, an error, a crawl that stopped early. Section 19.1 reduces it to one name | yes, and `''` on an ordinary reading |
| `audited_at` | when the bytes were fetched, as `2026-07-29T18:04:11Z` | yes |
| `tool_version` | which release fetched them | yes |
| `tool_build` | the first twelve hex digits of the sha256 of the `core.py` that fetched them, from `build_id()` | yes on this build, `''` on a row written before it existed |
| `judged_at` | when the rules were applied to those bytes | yes |
| `judged_version` | which release applied them. Equal to `tool_version` on a live audit, different on a re-judge | yes |
| `judged_build` | the same twelve digits for the `core.py` that applied the rules. Equal to `tool_build` on a live audit; the pair that separates two builds carrying one version label | yes on this build, `''` on a row written before it existed |
| `authorship` | the site-level axis: `authored`, `server_plugin`, `client_widget`, `unknown_widget` or `none`, the strongest present over all the evidence | yes |
| `sufficiency` | the site-level axis, 0 to 4, the highest rung the counted evidence carries | yes |
| `by_language` | `{language: {'authorship': str, 'sufficiency': int}}`, the same two axes one language at a time. It names every language the reading FOUND, a wider set than `languages`, which holds only the languages the classification counted: a language a widget produced is in `by_language` at `client_widget` and rung 0 and not in `languages` | yes, and empty where no language was found |
| `switcher_languages` | what the page's language MENU lists, which is a different question from what the site is written in. Counted by nothing | yes, and empty where no menu was found |
| `switcher_unresolved` | how many menu entries this package has no name for | yes, and 0 where there were none |
| `declared_off_site` | `{'alternates': int, 'languages': list}`: how many declared alternates resolve to another site, and which languages only an off-site alternate named | yes |
| `rules` | the numbered rules that decided this site, resolvable through `RULES` and `rule_titles` | yes |
| `criteria` | `{'access', 'language_pages', 'passages', 'widget'}`, the four criteria C1 to C4 the class is derived from ([MEASURE.md](MEASURE.md)), from `criteria_for`. `access` is `'read'`, or on an unread site its `failure_kind` (`'other'` where none applies); `language_pages` lists the languages with a counted page, authored or published translation; `passages` lists the languages found only as passages inside English pages, recorded and not counted; `widget` is `'none'`, `'works'`, `'broken'`, `'route_english'` or `'untested'`. English is in neither list, and both are sorted | yes on this build; on an `unreachable` row it holds `access` alone, and `to_dict` fills it on a Result that has none |
| `unreproducible` | the steps a re-judge could not reproduce, by reason code; see `REJUDGE_LIMITS` | yes, and empty on a live audit |
| `read_quality` | what the search was worth, as the eleven keys below | yes |
| `lang_declared` | for each page read, the language its markup declared (`html`, its `parts`, and the text direction) | yes |
| `pages` | `{url: html}`, every page the crawl read | only with `--store`, `keep_pages=True` or `to_dict(with_pages=True)` |

`read_quality` contains `pages_read`, `unread`, `unread_locale_links`, `shallow`, `budget_exhausted`,
`clock_exhausted`, `reads_timed_out`, `reads_failed`, `escalated`, `sufficient` and `lid_absent`.
`lid_absent` is whether the bundled language identifier failed to load; a result taken without it
is not comparable with one taken with it. `sufficient` is the one judgment among them: whether the
search is enough to support an ABSENCE claim, which is why `needs_human` reads it on `english_only`
only. `read_quality_of(pages_read, ...)` assembles the block, exported so a consumer building the
same record from its own counts applies the package's rule for `sufficient`.

`sufficiency` is not part of this block and does not measure how many pages were read (section 1).
A result that counted no non-English text scores 0, and `unreachable` scores 0 by construction. An
`english_only` result admits rung 1 as well as 0, but the crawl writes no rung-1 finding (see
`sufficiency_of`). The one shape where a class other than `true_multilingual` has a high rung is
rule 17: five advertised locale mirrors with no vendor marker class the site `machine_translate`
whatever rung those pages earned. Judge a run by
`read_quality`, never by a distribution of `sufficiency`.

Two commands add fields of their own, absent from an ordinary row: `retry` writes
`read_with_user_browser` and `clean_room_classification` on every record it re-read (section 18). `ingest`
adds no field; a hand coding is appended to `evidence` with the mechanism `hand_coding`, read back
with `hand_coding(record)`.

### 19.1 Failure kinds

`failure_kind` reduces `note` to one member of a closed vocabulary, so a table of unread sites can be
grouped and counted:

```python
from langaccess import failure_kind, FAILURE_KINDS

failure_kind(r)          # 'robots_disallow'
FAILURE_KINDS            # the sixteen names, in the order the patterns are tested
```

The names are `no_dns`, `robots_disallow`, `directory_profile`, `parked_domain`, `bot_wall`,
`http_403`, `http_404`, `http_status`, `timeout`, `protocol_error`, `connection_closed`,
`empty_body`, `malformed_address`, `no_page_any_driver`, `unspecified_error` and `other`. A site that
WAS read returns `''`, which is not one of the sixteen. The argument is a `Result`, a stored record as
a dict, or the note as a string. The first matching pattern wins, so a note naming two causes is
filed under the more specific one.

`protocol_error` and `connection_closed` are the two transport failures. A note names the cause, as
in `Error: net::ERR_HTTP2_PROTOCOL_ERROR (home read retried once)`, without the API call or the
address. `protocol_error` covers `net::ERR_HTTP2_PROTOCOL_ERROR` and `net::ERR_EMPTY_RESPONSE`;
`connection_closed` covers `net::ERR_CONNECTION_CLOSED` and the `Connection closed` a dying Playwright
driver writes. Nothing was refused and nothing was served, so neither is `bot_wall` or `empty_body`,
and both are in the end-of-batch retry of section 4 along with `timeout`. Only observed codes are
assigned a name; `net::ERR_NAME_NOT_RESOLVED` is NOT classed as `no_dns`.

A store written before 0.2.0 has its transport failures in `unspecified_error` and the two transport
names at 0. Group the three together when comparing such a store with a new run.

`parked_domain` and `directory_profile` both mean the address on file was never a website the
organization runs. `parked_domain` is assigned in two ways: the page matches `PARKED_RX`,
`PARKED_EXPIRED_RX` or `PARKED_SOON_RX`, or the address landed on a host in `PARKED_HOST`, the
registrar marketplace and parking hosts. `PARKED_HOST` is matched on the bare host and its `www.`
form, never on a suffix, and contains no site builder, since rule 1 includes builder addresses such as
`sites.google.com`.

`no_dns` is the one name that is a fact about the ORGANIZATION rather than the crawl: the resolver
answered that the host does not exist, and no better client recovers it. Report it apart from the
rest of `unreachable`, since nonprofit domains lapse where government domains do not. The resolver is asked only after the read failed and only where the note does not
already prove the host answered (an HTTP status, a bot wall or a robots.txt response). A resolver
that times out or errs leaves the note unchanged.

`no_page_any_driver` describes neither the site nor the crawler: a site came back with no page,
faster than a read can be taken, on every browser driver offered, and a refusing site and a dead
driver look the same. The note retains the last attempt's message, and the family is tested first so
those words (such as `HTTP 403`) do not classify the row. Set these rows aside before reading a
distribution over the rest. The unreachable class in [LIMITATIONS.md](../LIMITATIONS.md) covers what
such a distribution means; none of the sixteen is a property of the site's language access.

## 20. Worked example

A study has 50 organization websites in a text file, one address per line, and wants a table of what
each site offers, a coding round over the results the package cannot resolve, and the share of the
final table a person decided.

The audit, with one browser for the run, a cap per site, the row file that becomes the table, and
the capture that stores every page read:

```
pip install langaccess
python -m playwright install chromium
langaccess --json --output run.jsonl --store capture.jsonl.gz \
    --shared-browser --concurrency 4 --timeout 180 --from-file orgs.txt
```

The table, the queue and the second-look sheet:

```python
import pandas as pd
from langaccess import contested, hand_coding, read_store, review_queue, write_review

rows = list(read_store('run.jsonl'))
assert rows, 'run.jsonl holds no records'
df = pd.DataFrame(rows)

df['non_english'] = df['languages'].apply(lambda xs: [x for x in xs if x != 'English'])
df['n_languages'] = df['non_english'].str.len()
counts = df['classification'].value_counts().rename_axis('classification').reset_index(name='sites')
counts['share'] = counts['sites'] / len(df)
counts.to_csv('classifications.csv', index=False)
print(counts)
print(pd.crosstab(df['classification'], df['authorship']))

q = review_queue(rows)
print('%d records, %d need a person, %d settled in a shape coders often disagree on'
      % (q['records'], q['unsettled'], q['contested']))
if q['rows']:
    write_review(q, 'review.csv')

df['contested'] = df.apply(lambda r: ', '.join(contested(r.to_dict())), axis=1)
df.loc[df['contested'] != '', ['url', 'classification', 'languages', 'contested']].to_csv(
    'second_look.csv', index=False)
```

`review.csv` contains the results a coder must resolve, then the contested rows. `second_look.csv` is the
contested rows alone. `write_review` raises on an empty queue, hence the `if q['rows']` guard.

The coders fill `human_classification`, `human_languages` and `note`, and the sheet goes back into the run:

```
langaccess ingest review.csv run.jsonl -o final.jsonl
```

Then the share of the table a person decided:

```python
final = list(read_store('final.jsonl'))
coded = [r for r in final if hand_coding(r)]
print('hand coded: %d of %d results, %.1f%%'
      % (len(coded), len(final), 100.0 * len(coded) / len(final)))
```

`final.jsonl` is the file later stages read; `run.jsonl` remains the machine classification, so
`langaccess diff run.jsonl final.jsonl` compares the two. Keep the capture beside the table: it is
what `langaccess depth capture.jsonl.gz` and a re-judge under a later build read.
