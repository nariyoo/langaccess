<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/nariyoo/langaccess/main/figures/logo_lockup_dark.png">
  <img src="https://raw.githubusercontent.com/nariyoo/langaccess/main/figures/logo_lockup.png" alt="langaccess" width="360">
</picture>

[![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![Code](https://img.shields.io/badge/code-MIT-green.svg)](https://opensource.org/license/mit)
[![Bundled model](https://img.shields.io/badge/bundled%20model-CC--BY--SA--3.0-orange.svg)](LICENSES/lid.176.CC-BY-SA-3.0.txt)

langaccess audits the language accessibility of a website. Given a URL, the tool renders the site
in a headless browser and classifies, for each language present, the form of access provided:
English-only content, machine translation, or text authored by the site itself. Each finding is
returned with the URL and quoted text that support it, so any result can be verified without
repeating the crawl.

![One site through the instrument, the City of Ann Arbor's home page. langaccess, a Python package, reads it two ways: Playwright drives a headless Chromium through up to 10 pages from the home menus, and the plain server document is fetched. Choosing Español in the site's language menu changes the page through the GTranslate widget, while the server still sends "Welcome to Ann Arbor" in English. The criteria record access read, no page in another language, no passages, and a working widget, and the class is machine_translate. A result record keeps the class, the widget and the pages read.](https://raw.githubusercontent.com/nariyoo/langaccess/main/figures/system.png)

*Figure: one run on www.a2gov.org, with screenshots of that site. Logos are trademarks of their owners.*

langaccess is built on two libraries.
[Playwright](https://github.com/microsoft/playwright-python) renders each page in a headless
browser (real Chrome where installed, otherwise the Chromium it manages), and
[fastText](https://github.com/facebookresearch/fastText)'s
[`lid.176`](https://fasttext.cc/docs/en/language-identification.html) names the language of a passage
the package's own rules do not cover. Text is read from the rendered DOM, not from source markup,
since a translation widget rewrites the DOM and leaves the markup alone.

The package supplies the crawl and the judgment:

- which pages to open and in what order
- the language controls to operate
- the separation of widget output from text the site wrote
- the length and script thresholds a finding has to clear
- a record of how thorough the search was, so that the absence of a language can be told apart
  from a failure to look for it

`lid.176` is redistributed under CC BY-SA 3.0 and its license text ships with the wheel.

## 1. Installation

```
pip install langaccess
python -m playwright install chromium
```

Python 3.10 or newer is required. The second command is needed on a machine without Playwright's
browsers. An installed Google Chrome is used where present, with Playwright's Chromium as the
fallback. Where neither is present, `audit` raises `BrowserUnavailable` and the command line prints
the reason on stderr and exits with code 3 rather than reporting every site as unreachable.

Three extras are available:

- **`langaccess[web]`**: adds the FastAPI front end under `web/`.
- **`langaccess[frame]`**: adds pandas for `to_frame`.
- **`langaccess[test]`**: adds the test dependencies.

## 1.1 First run

`langaccess demo` judges four invented sites that ship inside the package, one in each class
(`english_only`, `machine_translate`, `true_multilingual` and `unreachable`). No browser starts and
no address is fetched.

```
langaccess demo
```

`calibrate --demo` reads one real address, the author's own site, to check that a browser, the
model and the crawl function on this machine. The site has a Google Translate widget offering eleven
languages and Korean text on its archive pages. The probe reports timing and depth and discards its
results; the main command reads the same address for its classification.

```
langaccess calibrate --demo        # probe the demo address, print settings for this machine
langaccess https://nariyoo.com     # the same address, read for its classification

https://nariyoo.com/
  class     machine_translate
  evidence  authorship authored   sufficiency 0 none
  languages English
    English          authored       4 section
    Korean           authored       0 none
  widget    Google Translate   pages read 15
  search    enough to rest an absence claim on  (budget_exhausted)
  switcher  offers 11: Arabic, Chinese, Hindi, Japanese, Korean, Nepali, Portuguese, Spanish, Tagalog, Thai, Vietnamese
  rules     12 a named language for true_multilingual; 13 archive and past-event pages; 14 an installed widget with no visible control
```

The eleven menu entries are recorded as the widget's offer, and widget output is not text the site
wrote; the Korean is on archive pages, which rule 13 excludes from the reading. Below the `rules`
line, the command also prints each piece of evidence with its mechanism, language and words (section 2.4).

Before a long run, measure the settings on your own list with
`langaccess calibrate --from-file sites.txt -n 20`, and read the result against section 12.2 of
[docs/USAGE.md](https://github.com/nariyoo/langaccess/blob/main/docs/USAGE.md#122-calibration-before-a-long-run).

## 2. Quickstart

### 2.1 One address

```python
from langaccess import audit

r = audit('https://example.org')
r.classification      # 'english_only' | 'machine_translate'
                      #  | 'true_multilingual' | 'unreachable'
r.languages           # ['Chinese', 'English', 'Spanish']
r.by_language         # {'Spanish': {'authorship': 'authored', 'sufficiency': 3}, ...}
r.switcher_languages  # ['French', 'Spanish', 'Vietnamese']
r.read_quality        # {'pages_read': 15, 'sufficient': True, 'escalated': False, ...}
r.evidence            # [Evidence(mechanism='inline_text', url='...', quote='...'), ...]
```

- **`languages`**: lists the languages the classification counted, English among them. Where
  English is absent, the site is written only in another language.
- **`by_language`**: reports each language separately, so a site with Spanish the organization
  published and Vietnamese a widget produced shows one result of each.
- **`switcher_languages`**: lists what the page's language menu offers, separate from the languages
  the site is written in. On a site with a widget the list is the widget's offer, and
  `machine_translation` names the vendor.
- **`read_quality`**: reports pages read, why the crawl ended, and whether the search was deep
  enough for a claim that a language is absent.
- **`declared_off_site`**: reports where the page's declared alternates pointed: how many name an
  address on another site, and which languages no alternate on this site named. A second domain of
  the organization's own and a lapsed address now serving somebody else look the same in a
  document, so the language is reported either way and `review` puts the ambiguous results in
  front of a person.

### 2.2 Many addresses

`audit_many` reads a list of addresses through one browser instance and opens every site in its own
browser context, so cookies, cache and widget state do not pass from one site to the next. Passing
`store=` writes every page the crawl read to a capture file.

```python
from langaccess import audit_many

results = audit_many(urls, concurrency=4, timeout=120, store='run.jsonl')
```

Results come back in input order. A site that times out or fails is returned as a `Result` with the
failure in its `note`, and the rest of the list continues.

### 2.3 Stored captures

A capture taken with `store=` can be judged again with no network access, to check a rule change
over a whole run or to code a validation sample twice against one capture of each site.

```python
from langaccess import rejudge, rejudge_store

r = rejudge('run.jsonl', 'https://example.org/')
r.classification   # judged over the stored pages
r.unreproducible   # the steps of a live audit a stored capture cannot carry

all_results = rejudge_store('run.jsonl')
```

Re-judgment calls the same functions as the live audit, so the two cannot diverge in their
judgment logic.

A store holds the full HTML of pages other people wrote. Publishing it redistributes entire websites
and is not covered by this package's license. Publish results, counts and short quoted passages with
their addresses, and keep the store private.

### 2.4 Explanation

`explain` judges nothing itself. It arranges what a result recorded:

- the numbered rules that fired, by pipeline stage
- the evidence behind each, with its address and quoted words
- the authorship and sufficiency of each language
- how much reading the classification is based on

```python
from langaccess import explain, explain_text

print(explain_text(r))
x = explain(r)     # the same arrangement as a dict
x['rules']['tested_not_fired']   # the one negative finding the record supports
```

A rule absent from a result has not been shown not to apply, so rules are reported in five states,
and only the rules `classification_rules` asks on every call are reported as tested and not fired.
`explain` accepts a live `Result`, a re-judged one, and the dict a stored run holds.

### 2.5 Run comparison

`diff_runs` compares two runs over the same addresses and reports, per site, classification changes,
languages gained and lost, and authorship changes.

```python
from langaccess import diff_runs, diff_text

d = diff_runs('before.jsonl', 'after.jsonl')
print(diff_text(d))
d['unreachable']['toward']   # the sites that stopped being readable, reported first and on their own
d['sites']['only_in_a']      # addresses in one run and not the other, counted and named
d['moved']                   # every site that changed, with both results of each
```

Movement toward `unreachable` is never netted against the rest, so a change that makes sites
unreadable cannot hide inside a favorable total, and an address present in only one run is never
dropped.

### 2.6 Hand-coding queue

For some results the class alone is not enough: a site recorded `unreachable` was not read at all, and an
`english_only` classification whose `read_quality` reports `sufficient: False` is based on too shallow a search.
`review` hands those results out as a work queue, and `ingest` reads the finished sheet back. Each
queued row says what is unsettled about it in one sentence a coder can act on.

```
langaccess review run.jsonl -o review.csv     # one row per site a person has to decide
langaccess ingest review.csv run.jsonl        # the filled sheet, back into the run
```

```python
from langaccess import needs_human, contested, review_queue, ingest_review, hand_coding

needs_human(r)                  # unreachable, a thin absence claim, an unnameable translation
                                # control, or no class at all
contested(r)                    # settled, in a shape coders often disagree on
q = review_queue('run.jsonl')
q['records'], q['unsettled']    # what was scanned, beside what needs a person
q['contested']                  # settled results a second look is worth, counted apart
records, report = ingest_review('review.csv', 'run.jsonl')
```

`contested` flags results close to the class boundaries on which coders most often disagree. It
applies no correction and changes no result.

Each row lists:

- the address
- the class assigned
- why it is unsettled
- when it was read
- the pages read and why the crawl ended
- the languages found
- the language menu, with the count of entries this package cannot name
- the quoted words behind each finding

A human classification wins over the machine's and is recorded as evidence with mechanism `hand_coding`,
recording the classification it replaced and the coder and date where the sheet supplies them, so a reader
can ask what share of a figure came from a person. A sheet naming an address the run does not hold
is rejected whole, with every fault named. A queue that finds nothing says so, and exits non-zero on
request.

### 2.7 Site report

`report` renders one result as one document for the organization whose site was read. It contains:

- the class, with a sentence saying what it means
- the languages, one at a time
- every quotation, with its address
- the numbered rules that decided it
- what the search covered and did not
- the date and version

```
langaccess report run.jsonl https://example.org -o example.html
langaccess report run.jsonl --all --dir reports/
```

```python
from langaccess import report, report_text, write_report

print(report_text(r))
write_report(r, 'example.html')   # one HTML file, fetching nothing from anywhere
```

The document states its limits:

- the package makes no determination of compliance with any federal or state law, with any
  regulation made under one, or with any professional guidance on interpretation
- it sets no threshold at which a site becomes adequate
- it does not judge translation quality
- a website is not a service
- an absence covers only the pages read
- a result does not apply to later dates

A record that never held a result raises `NothingToReport`.

### 2.8 Command line

```
langaccess https://example.org
langaccess --deep --timeout 240 https://example.org
langaccess --json --output out.jsonl --from-file sites.txt
langaccess --explain https://example.org
langaccess calibrate --from-file sites.txt -n 20
langaccess diff run_a.jsonl run_b.jsonl
langaccess review run.jsonl -o review.csv
langaccess ingest review.csv run.jsonl
langaccess report run.jsonl https://example.org -o example.html
langaccess depth capture.jsonl
langaccess retry run.jsonl --your-browser -o retried.jsonl
```

`depth` reports how far each language extends into the pages a capture holds, and `retry` re-opens
the `unreachable` rows through a browser you are driving yourself; see
[docs/USAGE.md](https://github.com/nariyoo/langaccess/blob/main/docs/USAGE.md), sections 17 and 18.

## 3. Classes

`english_only`. No non-English text was found on the routes the crawl follows. The claim is bounded
by those routes, and the bound is recorded in `read_quality` on every result.

`machine_translate`. The site offers a translation widget that rewrites the page in the visitor's
browser, and publishes no page in another language. Widget output is not the site's own text and is
unavailable whenever the widget does not load, so it is reported apart from the class below.
`criteria['widget']` records whether the widget worked:

- **`works`**: a language was chosen and the page changed.
- **`untested`**: no control could be found or operated.
- **`broken`**: a language was chosen twice and the page did not change.

`broken` describes what this automated browser
obtained on that date and does not change the class, since most sites it calls broken translate
when a person chooses a language. Results from earlier versions may contain a separate class,
`machine_translate_error`, which `review` still queues.

`true_multilingual`. The site publishes a page in another language: a page mostly in that language,
or one that sets it beside English where that part stands on its own, at the site's own address
and, where a widget is on the site, in the document the server sent. A page an organization wrote and
a page a translation system stores and serves (Weglot, TranslatePress, WPML) are alike here (rule 18).
A passage in another language inside an English page does not make a site multilingual; it is
recorded in `criteria['passages']`.

Every result also includes `criteria`, the four observations the class is derived from: `access`,
`language_pages`, `passages` and `widget`. A study can regroup them, for instance counting a passage
in another language as provision.
[docs/MEASURE.md](https://github.com/nariyoo/langaccess/blob/main/docs/MEASURE.md) states the four
criteria, the order the class is derived in, and where the instrument differs from the coding rules.

`unreachable` is a read outcome, not a form of access. The site was not read, because of a domain
that no longer resolves, a bot wall, a timeout, a parked domain, or an empty response, so nothing is
established about its languages. `failure_kind` names which of sixteen reasons it was; one of them,
a domain that does not resolve, is a fact about the organization rather than about the crawl.

The class names are nominal. They are printed in a fixed order so tables from different runs line
up, and that order is not a ranking. Scoring them as integers in a model is a misuse:
`english_only` and `machine_translate` have the same `sufficiency` value and differ only
on whether a widget was found, and `unreachable` is not a level of anything. The `authorship`
values are ordered by how directly the organization produced the text; the order does not measure
how well anyone is served.

## 3.1 Codebook

Every result names the numbered rules that decided it, in `Result.rules`. `RULES` is the registry
those numbers index; each entry states the rule's heading, the test it applies, and the objects in
`langaccess.core` that apply it, so a number in a table of results resolves without the coding
document. The argument for each rule is in the paper.

The numbers run 1 to 18 in the order the pipeline applies them. The stage column can be renamed;
the numbers cannot, since stored results and the coded standard hold them as integers.

<!-- codebook: generated from RULES, do not edit by hand -->
| # | stage | rule | criterion |
|---|---|---|---|
| 1 | Site identity | social media profiles | a Facebook, Instagram, LinkedIn, X/Twitter, YouTube, TikTok or Threads address is excluded; a site-builder address is not |
| 2 | Site identity | registrar parking pages | a registrar sales page, an expired-domain notice, an under-construction placeholder or a home page taken over by gambling or pharmacy advertising is unreachable, as a bot wall is |
| 3 | Pages in the reading | rendered pages as the unit | a downloadable document or an off-site form is not the site; what a visitor reads in the browser is |
| 4 | Pages in the reading | two clicks from the home page | the home page, a page linked from it, and a page linked from one of those |
| 5 | Pages in the reading | pages still in service, whatever their date | a page still served counts whatever its date; the archive shapes of rule 13 are the exception |
| 6 | Text against label | a paragraph of connected prose | four distinct function words inside one 500-character window of connected prose, or a run of sentences the language identifier reads in one language, so a tagline, a menu label or a list of titles does not clear it |
| 7 | Text against label | the paragraph standard in every script | rule 6 in any writing system, with the character count set per script |
| 8 | Text against label | names of organizations, places and people | an organization, place or personal name is evidence of no language, in either direction |
| 9 | Text against label | a bilingual line with a verb | a bilingual line with a verb meets the paragraph standard, and a verbless label does not |
| 10 | Evidence and its rung | authored text beside a widget | text a widget could not have produced counts against it, at the rung the page it sits on earns |
| 11 | Evidence and its rung | a plugin marker without content | a plugin marker counts only beside non-English content, never alone |
| 12 | Evidence and its rung | a named language for true_multilingual | true_multilingual only where the language can be named |
| 13 | Evidence and its rung | archive and past-event pages | a past-event write-up, a newsletter, a gallery caption or an index of old posts carries no reading |
| 14 | Site class | an installed widget with no visible control | a widget installed with no control rendering still classes the site machine_translate |
| 15 | Site class | an advertised locale route in English | a locale route the site itself advertises that returns the English page classes the site english_only; the server answered, whatever the browser |
| 16 | Site class | a worked control without effect | a control of a named widget that was operated and changed nothing is recorded as C4 broken; the class stays machine_translate, since a failed click says what this client obtained and not what the site offers. With no vendor named there is no widget to have failed |
| 17 | Site class | five locale mirrors without a vendor marker | five or more mirrored locale routes with no vendor marker read as machine translation; four do not |
| 18 | Site class | published translations | a page in another language at the site’s own address that the server sends, before any script runs, is the site’s published page whatever widget sits on the home page; a widget’s in-browser output, Google’s proxy and Google run on the server (lang_update) are machine translation |
<!-- end codebook -->

`rule_titles(r.rules)` turns the numbers into these titles, and the command line prints both. Rule
12 is a scoring rule with no object behind it: a language the instrument cannot name remains in the
denominator and does not qualify a site as `true_multilingual`.

## 4. Scope

A classification is not a determination of compliance with any federal or state law, with any
regulation made under one, or with any professional guidance on interpretation, and the package
sets no threshold at which a site becomes adequate. It does not assess translation quality, so
fluent and clumsy authored Spanish are classified alike. It does not measure whether a person can
obtain help, which depends on the telephone line, the intake desk, the interpreter roster and the
hours at which someone answers, none of which a crawler reads. Who receives service in which
language is a question for survey, administrative and interview data; a website classification
records what an organization published, at what address, on the day it was read.

The baseline is English. Every rule asks what a site offers in addition to English, the rules were
written and their agreement measured on United States websites, and the word lists cover languages
spoken by immigrant populations in the United States. Another default language, such as Welsh and
English or Finnish and Swedish, would mean rebuilding the English entry, the direction of the
`machine_translate` class and the word lists, and the agreement figures below would not
apply. LIMITATIONS.md states the limits of a classification within this scope.

## 5. Accuracy

Under the measure of section 3, the release build was scored on a held-out sample of 500 United States websites, coded after the build was frozen. Each site was
coded by operating it in a browser. A random 100 were coded twice; the two codings agreed on 96,
and the other four were adjudicated.

| Classes | Sites | Agreement [95% CI] | Cohen's kappa [95% CI] |
|---|---|---|---|
| Three: `english_only`, `machine_translate`, `true_multilingual` | 468 | 0.934 [0.910, 0.955] | 0.895 [0.856, 0.929] |
| Four, with `unreachable` | 500 | 0.918 [0.892, 0.942] | 0.877 [0.839, 0.913] |

The three-class row excludes sites that either side recorded as `unreachable`. The run took 3 hours 54 minutes for the 500 sites, four at a
time.

## 6. Limitations

[LIMITATIONS.md](https://github.com/nariyoo/langaccess/blob/main/LIMITATIONS.md) states what a
reader must know to interpret a result, including what the figures above cover. The measurement
behind each limit accompanies the paper.

## 7. Documentation

These files are in the source distribution, not the wheel; `pip download --no-binary :all: langaccess`
retrieves them.

- [docs/USAGE.md](https://github.com/nariyoo/langaccess/blob/main/docs/USAGE.md), the full Python and command line reference, including crawler conduct
- [LIMITATIONS.md](https://github.com/nariyoo/langaccess/blob/main/LIMITATIONS.md), the limits of the instrument
- [CONTRIBUTING.md](https://github.com/nariyoo/langaccess/blob/main/CONTRIBUTING.md), the procedure for reporting a misclassified site

## 8. Citation

Cite the software, with the version, because a classification is the output of one rule set.
[CITATION.cff](https://github.com/nariyoo/langaccess/blob/main/CITATION.cff) holds the record. Each
version is archived as a GitHub release and a PyPI distribution of the same number. No DOI is
assigned, and the accompanying paper is not published yet.

### Methods wording

Adapt this, filling in the values from your own run:

> Website language access was classified with langaccess 0.3.0, build BUILD (Yoo, 2026), which
> renders each site in a headless browser, reads up to N pages per site, and assigns one of four
> classes from the text it finds and the translation machinery it detects. Sites were audited
> between DATE and DATE. Of the N sites, N could not be read and are reported as `unreachable` and
> not as English-only. On a held-out sample of 500 sites coded in a browser, the package agreed
> with the coding on 93% of sites across the three substantive classes.

Four clauses are most often omitted, and each changes what the numbers mean.

**Report `unreachable` as its own row.** A bot wall, a lapsed domain and a timed-out server are all recorded
here, and folding them into a substantive class puts a measurement error inside a finding (see the
unreachable section of LIMITATIONS.md).

**Name the crawl budget.** A Spanish page four clicks deep is found by a run that reads twenty pages
and missed by one that reads five. `Result.read_quality` records the number for each site, and
`capture_acceptance` says whether the search was too shallow for an absence claim.

**Give the dates.** Sites are rebuilt, plugins are added and removed, and domains lapse, so a
classification describes a site on one day.

**Name the build.** Two builds can classify one stored capture differently, so tables produced by
different builds are not comparable. A released version, here 0.3.0, names one rule set. A working copy taken between releases names none; a study
running from source records the revision it ran. Every result also records `tool_build` (the code
that read the site) and `judged_build` (the code that applied the rules), each the first twelve hex
digits of the sha256 of `core.py` as installed; `build_id()` returns the value for a document. The
version label alone does not identify an instrument (LIMITATIONS.md section 8).

A reviewer who asks which rules produced a class should receive `Result.rules`, the numbered
codebook rules that fired, and the evidence records with the URL and quoted text behind each
finding.

## 9. Related work

**Web accessibility auditors.** Auditors such as [axe-core](https://github.com/dequelabs/axe-core)
check the language declaration: WCAG success criterion 3.1.1 asks that the language of a page be
programmatically determinable, and the axe-core rules test whether a `lang` attribute is present and
valid, so a widget that rewrites `lang="en"` to `lang="es"` passes while adding no authored Spanish.
[ACT rule ucwvc8](https://www.w3.org/WAI/standards-guidelines/act/rules/ucwvc8/proposed/) compares the
declared tag against the language of the text; it is absent from axe-core, and the most complete
implementation relies on a caller-supplied oracle it does not ship and is labeled experimental. The models also differ: every axe finding is a property of a node in the rendered
tree, while the difference between the served and rendered documents belongs to no node, and axe
accepts an element or selector as context, never an address; a second fetch, a crawl and a
sitemap read have no place in it.

**Federal positions on machine translation.** The Department of Justice said in 2011 that "The use of machine or automatic
translations is strongly discouraged even if a disclaimer is added"
([archived](https://web.archive.org/web/20250714055740id_/https://www.lep.gov/sites/lep/files/resources/081511_Language_Access_CAQ_TA_Guidance.pdf),
because lep.gov is
[suspended](https://www.justice.gov/crt/limited-english-proficiency)), and the Attorney General's
[memorandum of 14 July 2025](https://www.justice.gov/ag/media/1407776/dl?inline=) encourages
"responsible use of artificial intelligence and machine translation" instead. Executive Order 14224
revoked EO 13166 ([90 FR 11363](https://www.federalregister.gov/documents/full_text/text/2025/03/06/2025-03694.txt))
and the 2002 LEP Guidance was rescinded
([90 FR 15721](https://www.federalregister.gov/documents/full_text/text/2025/04/15/2025-06366.txt)),
while Title VI stands. This package takes no position on whether machine translation satisfies any
obligation.

**Language identification.** fastText's `lid.176` decides the language of passages the package's
own word lists do not cover, subject to a minimum confidence and the orthographic checks (license in
section 10).

Prior audits of organizational websites, work on detecting machine-translated text, and the full
reference list are in the paper.

## 10. License

MIT. See LICENSE. Every line of code in this package is under those terms.

One shipped file is not code and is not MIT. `src/langaccess/data/lid.176.ftz` is fastText's
lid.176 language identification model, distributed by its authors under CC-BY-SA 3.0 and
redistributed here byte for byte under that license.
`LICENSES/lid.176.CC-BY-SA-3.0.txt` holds the attribution, the source, the sha256 of the shipped
bytes and the full license text. A built wheel includes it next to the MIT LICENSE at
`langaccess-<version>.dist-info/licenses/LICENSES/lid.176.CC-BY-SA-3.0.txt`, and both are named as
`License-File` in the metadata.
