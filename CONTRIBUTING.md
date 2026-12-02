# Contribution guide

A change to a regex, a word list or a threshold changes what a website is recorded as providing, and
papers cite a version number as a statement about how their numbers were produced. Most of the
rules below are about saying what a change did.

## 1. Tests

```
python -m pip install -e ".[test]"
pytest -q
```

That command reports **1912 passed, 8 skipped, 15
deselected**. No browser is needed, because the fifteen deselected tests are the only ones that open one.
They have the pytest marker `live`, and `pyproject.toml` deselects them by default with
`addopts = -m "not live"`. All eight skips are in the boundary test, one for each alternative that
begins on a character no word boundary applies to, and the skip reason names the alternative. A
count here that no longer matches is a bug in this file; run the suite and correct it.

To run the fifteen that open a browser and reach the network:

```
python -m playwright install chromium
pytest -m live
```

A `-m` on the command line replaces the default, so that run collects the fifteen and deselects the
rest. Do not add a live test to the default suite, because a test that depends on somebody else's website
fails on their redesign.

`tests/test_core.py` holds the detector's known-answer cases and the derivation table.
`tests/test_rules.py` is the rule registry test. `tests/test_widget_fixtures.py` holds the
corpus-backed vendor cases. `tests/test_engineering.py` holds the constant freeze test and everything
that is not the detector. `tests/test_reading_freeze.py` is the reading freeze test.
`tests/test_pattern_gates.py` holds the two tests over the wall, placeholder and widget patterns.
`tests/test_cli.py`, `tests/test_rejudge.py` and `tests/test_web.py` cover the command line, the
stored-capture re-judge and the FastAPI service.

Continuous integration runs `pytest -v` on Python 3.10 through 3.13 on every push and pull request
(`.github/workflows/test.yml`).

## 2. Freeze fingerprint

`tests/test_engineering.py` builds a single sha256 over every constant a result depends on. `_module_constants`
derives the list by reading every name `core.py` assigns at module level from the module's
own source, and the fingerprint covers all of them except those in `_FINGERPRINT_EXCLUDE`, each with
a written reason. A constant added to `core.py` is covered by default and moves the hash, and
leaving one out is an edit to the exclusion list that shows in the diff.
`test_the_frozen_constants_have_not_moved` asserts the hash against the `FREEZE` literal beside it.
`test_every_constant_is_accounted_for`, and the registry test that refuses to exclude a constant
`RULES` names as the place a rule is applied, enforce the derivation.

`LANGACCESS_FREEZE_DUMP=<path>` writes the exact listing the hash was taken over, so two revisions
can be diffed to see which constant moved.

## 3. Reading freeze

A constant fingerprint cannot detect a change that moves a result without moving a constant, such as
applying an existing window constant to a different span of text.

`tests/test_reading_freeze.py` audits a corpus of synthetic sites through the fake browser and
freezes the whole result of each one, evidence and quotes included, against
`tests/fixtures/reading_expected.json` and a single `READINGS` digest. The pages are invented,
because the census capture is not distributable; `test_every_address_in_the_corpus_is_a_reserved_one`
enforces this.

**A move in `READINGS` is always a move in what the instrument reports**, unlike `FREEZE`, which can
also move because the test widened. Treat it as steps 2 to 4 below demand. Re-record by running the
suite once with `LANGACCESS_RECORD_READINGS=1`, after reading the diff of the expected file. The top
of that file lists what the test cannot catch.

**A constant may change; the change has to be recorded.** When the hash moves:

1. Re-record `FREEZE` with the new value.
2. Write, in the commit message, which constants moved and what the change does to a result. Name
   the kind of site whose class can change, as well as the constant.
3. **Say which measured figure no longer applies.** A figure is measured against one set of these
   constants. If the change can move a class on any site, every agreement number, kappa and
   published table produced under the old value describes an instrument that no longer exists, and
   the commit message has to state this in those words. LIMITATIONS.md binds the published figure to the
   released bytes for the same reason.
4. Note the version the change ships in. A rule change takes a MAJOR version, a change to crawler
   reach that alters which pages are read takes at least a MINOR version and invalidates any figure
   measured before it, and PATCH is reserved for changes that cannot move a classification.

During a validation run under an instrument freeze, the run's manifest records the sha256 of the
source files, and the change waits for the release after the run.

## 4. Wall and placeholder patterns

`tests/test_pattern_gates.py` holds two tests over the patterns that decide, on the home read, that a
site was not read at all.

**The boundary test** compares every alternative of the eight patterns with the same alternative
behind a left word boundary, over `tests/fixtures/pattern_boundary.json`. An alternative that
matches inside a longer word needs either the boundary or an entry in `INTENDED_DIFFERENCE` with
the reason and a `covered` flag saying whether the pattern as a whole would lose a match, which the
test checks. It catches `parked (?:courtesy of|by)` matching inside `sparked by`, or `captcha`
inside `reCAPTCHA`. A new alternative in any of the eight patterns also needs a string
in that corpus which it matches, or `test_every_alternative_is_exercised_by_the_corpus` fails and
names it.

**The unreachable ward** freezes what `is_wall` and `is_parked` catch over 31 synthetic pages,
against a `WARD` digest, and reports the two direction counts when it fires. A pattern change is
allowed and requires these steps:

1. Count both directions over real sites; the 31 synthetic pages are the test's corpus, never the
   measurement. Judge a capture store written with `langaccess --store` once under the current
   patterns and once under the changed ones, and count how many pages become unreachable and how
   many become readable.
2. Write both numbers into the freeze note as two numbers. A net figure hides the toward-unreachable
   count, the one that costs an organization its language access on the record; lead with that
   number.
3. Re-record with `LANGACCESS_RECORD_WARD=1`, read the diff of `tests/fixtures/ward_expected.json`,
   and paste the digest the test reports.

## 5. Classification rules and registry

The rules were written for the Immigrant Support Map organization census, and the human and model
coders code from the same set. The release numbering is 1 to 18 in pipeline order; the development
numbering, under which the validation records were written, corresponds one for one through the table in
the freeze note in `tests/test_engineering.py`. `RULES` in `langaccess/core.py` holds one record per
rule, with its number, a short title, the rule's heading verbatim, and `enforced_in`, the names of
the objects in that module where the rule is applied.

**A rule must have a record, and a record must resolve.** `tests/test_rules.py` enforces four things:

- the registry covers exactly the numbers 1 to 18, so a rule nobody wrote and a rule somebody
  deleted both fail;
- every rule either names at least one enforcement site or says in words why it cannot be in code;
- every name in `enforced_in` resolves to a real object in the module;
- every record states the rule's heading verbatim, so a retitling or a renumbering fails a test.

A rule that no code can apply takes `not_in_code` with the reason written out, never an empty
`enforced_in` on its own. Retired development numbers remain retired in that numbering, because stored
development-era records use them.

## 6. New widget fingerprint

A vendor pattern says that a site is running translation machinery, and under rule 14 a widget that
never renders is still a widget, so a pattern that fires on the wrong bytes can move a site to
`machine_translate` on a JSON key or an English word (`crowdin` matches "overcrowding").

**A new or widened pattern needs corpus evidence.** A proposal has to include:

1. **A count of distinct organizations the pattern adds**, measured over a real capture, not a count
   of pages or hits. A pattern that adds zero organizations over one already present does not
   ship, and the measured zero belongs in the comment so nobody adds it again from a vendor list.
2. **A count of what it names wrongly.** Read the context of the matches. If the pattern matches an
   English word, a product key, or an ordinary hyperlink to a translation service, say how many of
   the matches are of that kind. A bare "Translate this site" link to translate.google.com is not an
   installed widget.
3. **The right list.** `MT_NAME` names a machine translation. `AMBIGUOUS_NAME` says only that
   translation machinery is present; Wix Multilingual and UserWay belong there, because neither
   marker establishes that a machine wrote the second language. `CLIENT_SIDE_WIDGET` is narrower and
   means the vendor's output cannot be in the server response, on which the authorship judgment depends; a
   vendor that can be deployed as a server-side proxy, such as Weglot, does not go on it.
   `WIDGET_KIND` records what each marker establishes, because detecting a vendor and classifying it
   are different claims.
4. **A fixture case, from the capture.** `tests/fixtures/widget_fixtures.json` holds 24 cases, each
   with an `id`, an opaque `case` handle, the `url`, the `why` in prose, the `languages` found per
   document and channel, and `matches`, the exact matched bytes with 100 characters of context either
   side, per document and page. A case names the organization by its address only: no EIN, no
   registry number and no contact details, since an address and a quote are the only identifiers this
   package publishes. `document` says what the bytes are, `server` or `rendered`. The file is copied
   into the package so the test does not depend on the capture being reachable. Add the expected
   answer to the `EXPECTED` table in `tests/test_widget_fixtures.py`, including cases where the
   expected answer is that nothing is named.
5. The freeze note above, because every one of these lists is in the fingerprint.

## 7. Misclassified sites

A misclassified site is the most useful thing to report, and the report needs nothing but an
address.

Open an issue with the address and, optionally, what you expected to find or where you saw the
second language. Issues are not checked automatically; the check runs locally in one command.

A report should give the address, what a visitor who does not read English can
do on that site and where, and the classification this package returned. Run `langaccess --json <url>` and paste
the output, or `langaccess --store run.jsonl <url>` and keep the capture, which holds every page that
was read. The evidence records name the URL and the quoted words behind each finding, and `rules`
names by number the rules that decided it; `rule_titles(r.rules)` turns those numbers into titles,
so a report can quote the rule it disagrees with.

Two answers are common and are not defects. A site behind a bot wall comes back `unreachable`, which
is not a claim that it has no language access. And a widget's output is not counted as the
organization's own provision; if you think the organization wrote a second language and this tool
called it machine translation, say where the text is and whether it survives with JavaScript
disabled, since the classification turns on that test.

Check `LIMITATIONS.md` first: a report of something known to be outside what the crawler reads is still useful,
but it is a different report from a defect.

## 8. Pull requests

Keep them small and separable. A change to the judgment and a change to packaging do not belong in
one commit, because one of them invalidates a figure and the other cannot.

Every pull request should say which kind it is: a change that cannot move any classification, a change to
crawler reach that alters which pages are read, or a change to a coding rule. The second and third
require the freeze note above. The third also requires the written rules to have been changed first,
since this package applies rules it does not define.

Comments say what a thing does and, where it is not obvious from the code, why, in a sentence.
History belongs in CHANGELOG.md and commit messages.

## 9. Release procedure

The version is set in every file before the CHANGELOG section is dated and committed, because the
distribution is built from the tag, and the public export runs after that commit, because it
exports the private tree at HEAD.

1. **The suite green.** `pytest -q` from the repository root, and the counts in section 1 corrected
   if they moved.
2. **`python tools/set_version.py <version>`.** With no argument it reports what each file says.
   With a version it rewrites `__version__` in `src/langaccess/__init__.py`, the one place
   `pyproject.toml` reads the version from, and the three files that quote it in a form a pattern
   can find unambiguously: `CITATION.cff`, the version `tests/test_cli.py` asserts the command line
   prints, and a fixture's `tool_version` in `tests/test_review.py`. Nothing is written unless every
   file is found and every occurrence is unambiguous. It then names the four files where the version
   is prose and edited by hand, `README.md`, `LIMITATIONS.md`, `docs/USAGE.md` and `pyproject.toml`,
   and prints the test count this file claims, to be checked against step 1.
3. **The CHANGELOG section.** `[Unreleased]` becomes `[<version>] - <date>`, dated the day of the
   release.
4. **One commit**, and the tag `v<version>` on it.
5. **The distribution, built from the tag.** `git archive v<version>` extracted into an empty
   directory, `python -m build` there, then `twine check --strict dist/*`. Building from the archive
   keeps untracked files out of the distribution.
6. **The public export.** `python tools/export_public.py --public <path>` reports what would change
   and writes nothing; `--apply` copies every file git tracks in the private tree at HEAD, less what
   its `EXCLUDE` list names, into the public working copy, removes from that copy any tracked file
   the export does not include, and prints the public repository's `git status`. It writes no commit
   and pushes nothing. Read that status, then commit in the public copy as Nari Yoo.
7. **The push and the upload are the maintainer's own acts**, and the procedure ends before them:
   the push of the branch and the tag, the GitHub release, and `twine upload`. The GitHub release and
   the PyPI distribution are the archive of a version; no DOI is assigned, and `CITATION.cff` contains
   none, for the reason given at the top of that file.

## 10. Support

For a question about a result, use the issue form above. For anything else, open an issue on
`https://github.com/nariyoo/langaccess`, or write to Nari Yoo at `nariyoo@umich.edu`.

If you are a site owner and want this crawler kept off your site, robots.txt is read and obeyed by
default, and an email to the address above is enough. The user agent does not name this project
(section 16 of `docs/USAGE.md` gives the reason); the traffic is identified by its conduct: robots.txt obeyed, one page at a time within a site, and a
handful of pages per address.
