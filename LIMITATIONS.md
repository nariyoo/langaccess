# Limitations

## 1. Accuracy

Under the measure of this release (README section 3, docs/MEASURE.md) the instrument agrees with
browser coding of a held-out sample of 500 sites on 0.934 of them across the three substantive
classes (kappa 0.895, n = 468) and on 0.918 across all four (kappa 0.877, n = 500); README section 5
has the table.

- **Pages the crawl does not find.** The most common miss is a language page one or two clicks
  from home among many links, most often in Chinese, Vietnamese or French. On large city sites the
  page can be two levels down a menu (Government, then City Clerk, then Public Meetings) with no
  language word in its link. Finding such pages would mean requesting every page within two clicks,
  often a hundred or more, and the crawl keeps the number of requests to a site small.
- **Unlinked language addresses.** The instrument also tries common language addresses (/es,
  /espanol, es.<host>) that the home page does not link, which the coding rules would not count.
- **Server confirmation under a clock.** Under a widget, a page counts only where a request for the
  server's response confirms its language; a page the site publishes can be lost when the site's time limit is spent.
- **Untested widgets.** A site with a translation widget is `machine_translate`
  whether or not the control could be operated. About 40% of installed widgets on a 200-site run end
  with `criteria['widget'] == 'untested'`: a control drawn only after some other interaction, a
  Google element that never renders a control, or a control hidden from view. A study that needs
  working widgets only can filter on `works`.

## 2. Scope

A result describes what an automated browser obtained on the date recorded. Whether a language
control works depends on the site and the client together, so a result records what this client
could read.

A classification is not a determination of compliance with any federal or state law, with any
regulation made under one, or with any professional guidance on interpretation, and the package
sets no threshold at which a site becomes adequate. It does not assess translation quality, so
fluent and clumsy authored Spanish are classified alike.

Whether a person can obtain help turns on the telephone line, the intake desk, the interpreter
roster and the hours at which someone answers, none of which a crawler reads. An organization whose
site reads `english_only` may serve people in six languages by telephone.

## 3. Absence claims

`english_only` is the only outcome that asserts an absence, and the assertion is bounded by the
routes that were read. Every result includes `read_quality`, which
records the pages read, the reason reading ended, and whether the search was deep enough for an
absence claim.

## 4. Unreachable

`unreachable` means the instrument did not read the site. It says nothing about the organization,
with one exception: a domain that does not resolve (`failure_kind` `no_dns`) is an organization
whose website lapsed. Report that share apart from the rest; section 19.1 of USAGE.md lists the
failure names.

Most of the rest is a host that refuses automated clients, typically HTTP 403 with a body too short
to be a page, and such a host refuses every client this package can drive. `retry --your-browser`
re-reads the unread rows through a browser a person is running (USAGE.md section 18). A host whose
robots.txt disallows crawling is obeyed and recorded as `robots_disallow`, which a study should
report apart from failures.

Report the `unreachable` count as its own row in every table, and use the sites that were read for
the denominator of every rate. Do not fold `unreachable` into `english_only`; merging them biases the
English-only rate upward by the share of sites behind a bot wall.

## 5. Run settings

A run given too little clock raises no error. It finishes early, returns a full set of
classifications, and the classifications lean out of `true_multilingual` and toward `english_only` and
`machine_translate`. `langaccess calibrate` walks a ladder of settings over a sample of the caller's
own list and ends at the first one the run-level acceptance check accepts. The sample is twenty
addresses by default, so the printed setting is the least one twenty sites accepted, and a longer
list can need more (USAGE.md section 12.2).

`read_quality` records how much was read: the share of crawls whose clock ran out and the median
pages read. `sufficiency` does not; it scores the non-English text a crawl found and is 0 wherever
it found none.

## 6. Language coverage

The inventories name 89 languages besides English: 21 non-English function-word lists, 18 writing
systems, 13 further languages resolved inside a script by the letters or grammatical words that distinguish
them, and 37 more names the bundled lid.176 identifier supplies. The counts are computed from the
tables in `langaccess.core`.

A language in none of the inventories cannot be reported. Igbo, S'gaw Karen, Marshallese, Chuukese,
Samoan, Tongan and Hawaiian have no function-word list, no script of their own and no label in
lid.176. A S'gaw Karen page is written in the Myanmar range and comes back with no language named,
not as Burmese.

Dari is reported as Persian, because lid.176 has no separate label. Bosnian, Croatian and Serbian in
Latin script are reported under one joint label.

The identifier is asked about a sentence of at least 140 characters and names a language only where
two such sentences are present. Sentences of ordinary organizational prose are 90 to 130 characters long,
so a short notice in Dutch, Finnish, Estonian, Czech, Slovak, Slovenian, Swahili, Malay, Yoruba,
Uzbek, Pashto or Sorani Kurdish is not reported. A line that does not end with a period, question
mark or exclamation mark is not read this way, and neither is text in capitals.

A language identified by its script needs a run of that script and one of its grammatical particles, in
place of the verb codebook rule 9 asks a bilingual line for. A coordinating conjunction alone does
not satisfy it, so a page whose only non-English text is a list of names or titles joined by a
conjunction reports nothing.

## 7. Text from other authors

Who produced the non-English text is decided by fetching the page again with no script executed and
testing whether that text is in what the server sent. A working translator whose fingerprint is not
in the package can be missed, and such a site reads `english_only` with `unknown_widget` beside it.

**Site-builder text.** A locale page of a Wix site renders the builder's own strings in that locale
whether or not the organization published anything; `PLACEHOLDER_HOOK`, `PLACEHOLDER_TESTID` and
`PLACEHOLDER_TEXT` remove the empty state before the text is read.

**TranslatePress.** The plugin counts as the organization's own second language only in its manual
mode. With DeepL or Google attached it mirrors the whole site automatically, and the two modes
cannot be told apart from the page, so some `true_multilingual` sites running it will be automatic
mirrors.

**Feeds and testimonials.** Embedded social feeds are removed by their vendor's container before the
text is read. A quoted testimonial in a container the theme names (`testimonial`, `review`, comment
threads, `<blockquote>`, `<q>`, a `<figure>` with `<cite>`) is recorded in `evidence` with mechanism
`testimonial` and not counted. A testimonial published as bare paragraphs is still counted, and a
bilingual mission statement inside a `<blockquote>` is not counted.

**Injected advertising.** A page with three or more distinct gambling or pharmacy terms
(`INJECT_TERMS`) is read for English only. Advertising without those terms passes, so check by hand
any single unexplained language on a small site; the evidence record includes the quoted block.

## 8. Build identity

Results produced by different builds are not comparable. Every result names its build: `tool_build`
is the first twelve hex digits of the sha256 of `core.py` as installed when the pages were fetched,
and `judged_build` the same for the `core.py` that applied the rules. The two are equal on a live
audit and differ on a re-judge; `build_id()` returns the value for a document that has to quote it.
Two results are comparable on a class only where their `judged_build` agree. A version label alone
does not identify a build. The fields are `''` on records written before they existed.
