# What langaccess measures

langaccess records four criteria for each website and derives one of four classes from them, as an
accessibility checker records success criteria and then a conformance level. The criteria are kept
in every result (`criteria`), so a study can regroup them without crawling again. The census
project's coding rules (`LANGUAGE_ACCESS_RULES.md`) state the same measure for human coders.

## Classes

| Step | Question | Answer | Class |
|---|---|---|---|
| 1 | C1: was the home page read? | no | `unreachable` |
| 2 | C2: does the site have a page in another language? | yes | `true_multilingual` |
| 3 | C4: is there a translation widget? | `works`, `untested` or `broken` | `machine_translate` |
| | | `route_english` | `english_only` |
| 4 | otherwise | | `english_only` |

C3 never changes the class. One shape is decided before step 2: mirrors of the home page at five
or more locale roots (/es, /fr, /pt...) that the home page links, with no translation system named,
are classed `machine_translate`, and C2 records no page for them. An international body's national
affiliates at /de, /se and /kr are classed the same way.

## Criteria

**C1 Access.** Could the home page be read? The value is `read`, or the reason it was not:

- the domain does not resolve
- a refusal or a timeout
- a parked domain, a placeholder of about 200 characters or less, or a home page of gambling or
  pharmacy advertising
- a bot wall or firewall block page that did not clear on its own
- `robots_disallow`: robots.txt forbids reading the site. It is reachable but was not measured,
  and a study should report it apart from failures.

**C2 Language pages.** Which languages have a page of their own on the site? A language counts when
all five of these are met:

1. *A page in the language.* At least half of the page's readable text is in the language
   (`PAGE_COVERAGE`), or the page sets the language side by side with English and the
   language's part stands on its own: at least 30% of the page and 600 characters
   (`BILINGUAL_COVERAGE`, `BILINGUAL_MIN_CHARS`). A passage inside an English page is not a page;
   it goes to C3.
2. *Found the way a visitor finds it.* The page is the home page, a page the home page links,
   or one click further. Pages found only through sitemap.xml, an HTML site map, an A-Z index or
   the site's search do not count (`READ_SITEMAP`, `INDEX_PAGE_RX`). A downloadable document is not
   a page.
3. *The site's own.* Where a translation widget is on the site, the page must have its own address
   on the site and the server must send it in the language before any script runs. A widget cannot
   put its output in the server's response. A stored translation (Weglot, TranslatePress, WPML, Polylang, Wix Multilingual, a paid GTranslate tier)
   counts like a page a person wrote. Google's proxy (`translate.goog`) and Google Translate run on
   the server (`?lang_update=`) never count. Where no widget is on the site, a page at the site's own
   address counts even when script draws it.
4. *The organization speaking.* These do not count:
   - archives, galleries, newsletters, and category and tag listings;
   - names of people, places and organizations;
   - quoted testimonials and reader comments;
   - injected spam, embedded social feeds and third-party advertising;
   - a plugin marker with no text.

   An event or calendar page cannot be a language's only page. News and blog posts count, and so
   does any page in service whatever its date.
5. *A named language.* A page the instrument cannot identify is not counted. Where a person can read
   it, that is the instrument's error on that site, reported as such.

**C3 Passages.** Which languages appear only as passages inside English pages? A passage is
connected prose with a verb; a label, a heading or a list of titles is not one. Passages are
recorded and not counted. A study that wants a passage standard can count them.

**C4 Translation widget.** Is there a tool that rewrites the page in the visitor's browser, and
does it work? A control is operated with real mouse or keyboard input, never by calling the widget
from script.

| Value | Meaning |
|---|---|
| `none` | no translation widget |
| `works` | a language was chosen and the page changed; one working language is enough |
| `route_english` | the widget's own language address returned the English page; this is checked before `broken`, as the class is |
| `broken` | a language was chosen twice and nothing changed |
| `untested` | a widget is installed but no control could be found or operated |

## Differences between the instrument and the rules

- **Widgets left untested.** About 40% of the installed widgets on a 200-site run end as
  `untested`: an empty Google element, a control off the screen, or a control under an overlay.
  They are classed `machine_translate` without having been shown to work, and C4 records this; a study
  that needs only working widgets should filter on `works`.
- **Server confirmation under a clock.** The server check of C2 condition 3 is one request per
  page and ends when the site's time is nearly spent, so a slow site can lose a page it does publish.
- **Unlinked language addresses.** The instrument also tries common language addresses (/es,
  /espanol and similar, and es.<host>) when the home page does not link them. A page found that way
  can count, though the coding rules would not count it.
- **Link limit.** The instrument follows at most 16 links from the home page, so a language page
  linked further down the list can be missed.
- **Index filtering.** The index-page filter applies to links from the home page. A site-map page
  linked from an interior page is not filtered at the second hop.
- **Social media and directory profiles** are answered `unreachable` with a note. The coding rules
  exclude them as not the organization's website.

## Census codebook rules in the criteria

| Codebook rule | Criterion |
|---|---|
| 1 Rendered pages as the unit | C2, conditions 1 and 2 |
| 2 Two clicks from the home page (amended) | C2, condition 2 |
| 3 A paragraph of connected prose (amended to a page) | C2, condition 1; C3 |
| 4 An installed widget with no visible control | C4 `untested` |
| 6 A widget with no translated route | C4 `route_english`, `broken` |
| 7 The paragraph standard in every script | C3 (passage length differs by script) |
| 8 A plugin marker without content | C2, condition 4 |
| 9 Pages still in service | C2, condition 4 |
| 10 A named language | C2, condition 5 |
| 12 Languages outside the instrument's coverage | C2, condition 5 (the instrument's error) |
| 13 Registrar parking pages | C1 |
| 14 Names of organizations, places and people | C2, condition 4 |
| 15 Locale mirrors without a vendor marker | the mirror shape under Classes |
| 16 Authored text beside a widget | C2 and C4 recorded separately; a page wins |
| 17 A bilingual line with a verb | C3 |
| 18 Archive and past-event pages | C2, condition 4 |
| 24 The organization speaking | C2, condition 4 |
| 28 Published translation by behavior | C2, condition 3 |
| 5, 11, 19-23, 25-27 | which address is the organization's website: a sampling question, outside the instrument |
