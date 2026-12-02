# -*- coding: utf-8 -*-
"""The gate for a change that moves a reading without moving a constant.

`tests/test_engineering.py` freezes every constant the instrument reads, but a change to where a
constant is applied moves readings with no constant changed. This gate catches that.

Synthetic sites in `tests/fixtures/reading_corpus.json` are audited through the suite's fake
browser, and the whole reading of each (classification, languages, both axes, machine translation, rules,
pages read, note, switcher, and every piece of evidence with its fields and quote) is recorded in
`tests/fixtures/reading_expected.json`. One sha256 over all of it is `READINGS` below.
`test_the_corpus_covers_the_classes_it_was_built_from` holds the corpus to what it must cover.

A hash over the source of the deciding functions would trip on every comment edit and rename, which
teaches people to re-record without reading. This gate fires only when a reading changes.

What it cannot catch:

  Anything these sites do not exercise (for example the Somali function words, the sitemap reader,
  the time budget, the boilerplate cut, the batch driver). Close a gap by adding a site that shows
  it.

  Anything the fake browser cannot do: real layout, clicks on a collapsed switcher, challenge waits,
  DNS, robots.txt. OPEN_CLICK_MS and OPEN_SETTLE_MS decide nothing here. The chrome-removal script
  only decides text after a clicked control; its selector is held against a second implementation
  in `test_the_chrome_selector_still_names_what_it_was_written_to_name`, and the script runs against
  a real browser in `tests/test_live.py`.

  A change that moves a reading on a real site while these do not move. A pass says a change is not
  inert here; it never says a change is safe. New shapes need new fixtures.

  A change to the corpus itself.

The pages are invented, since the census capture is not distributed. Addresses are under
`.example` except two platform hosts; `test_every_address_in_the_corpus_is_a_reserved_one` keeps it
that way.
"""
import asyncio
import hashlib
import io
import json
import os
import re
from html.parser import HTMLParser

import pytest

from langaccess import core as LA
from test_engineering import _MapBrowser, _PlainClient

_FIXTURE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fixtures')
_CORPUS_PATH = os.path.join(_FIXTURE_DIR, 'reading_corpus.json')
_EXPECTED_PATH = os.path.join(_FIXTURE_DIR, 'reading_expected.json')

with io.open(_CORPUS_PATH, encoding='utf-8') as _fh:
    CORPUS = json.load(_fh)
CORPUS_BY_NAME = {f['name']: f for f in CORPUS}

# The two hosts that are not `.example`. DIRECTORY_HOST and SOCIAL_HOST list real platforms, so the
# fixtures for the directory stop and codebook rule 1 need real hosts. Their pages are invented.
_PLATFORM_HOSTS = ('www.guidestar.org', 'www.facebook.com')


# ------------------------------------------------------------- a second reading of the chrome script
#
# The fake browser answers `evaluate` with None, so it cannot run the chrome script. CHROME_SEL
# without its leading `a` would match `id="wp--skip-link--target"`, the id WordPress block themes put
# on `<main>`, and hide the whole document. The script decides the text a page reports after a
# language control is clicked, so a hidden document there is a control read as dead (rule 16).
#
# The constants come from `langaccess.core` and the skip-link phrases are read out of `_CHROME_JS`.
# The algorithm below is a second implementation of the script's three steps and can drift from the
# JavaScript; it answers which elements a selector matches. The JavaScript itself runs against a
# real browser in `tests/test_live.py`.
_SKIP_PHRASES = re.compile(re.search(r'const SKIP = /(.*?)/i;', LA._CHROME_JS).group(1), re.I)
_VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param',
         'source', 'track', 'wbr'}
# `head` is raw text because `inner_text` is taken on the body. An unterminated `<style>` needs no
# handling: HTMLParser, like a browser, treats the rest of the document as stylesheet.
_RAW = {'script', 'style', 'noscript', 'template', 'head'}
_BLOCK = {'address', 'article', 'aside', 'blockquote', 'body', 'div', 'dd', 'dl', 'dt', 'fieldset',
          'figcaption', 'figure', 'footer', 'form', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'header',
          'hr', 'li', 'main', 'nav', 'ol', 'p', 'pre', 'section', 'table', 'tr', 'ul'}
_SEL_TAG = re.compile(r'^([\w-]+)')
_SEL_ATTR = re.compile(r'\[\s*([\w-]+)\s*(?:([*^$]?=)\s*"([^"]*)"\s*)?\]')


class _Node:
    __slots__ = ('tag', 'attrs', 'children', 'parent')

    def __init__(self, tag, attrs=None, parent=None):
        self.tag, self.attrs, self.children, self.parent = tag, dict(attrs or {}), [], parent

    def walk(self):
        for c in self.children:
            if isinstance(c, _Node):
                yield c
                for g in c.walk():
                    yield g

    def find(self, tag):
        return next((n for n in self.walk() if n.tag == tag), None)

    def text(self):
        return ''.join(c if isinstance(c, str) else c.text() for c in self.children)


class _TreeParser(HTMLParser):
    def __init__(self):
        HTMLParser.__init__(self, convert_charrefs=True)
        self.root = _Node('#document')
        self._at = self.root

    def handle_starttag(self, tag, attrs):
        node = _Node(tag, attrs, self._at)
        self._at.children.append(node)
        if tag not in _VOID:
            self._at = node

    def handle_startendtag(self, tag, attrs):
        self._at.children.append(_Node(tag, attrs, self._at))

    def handle_endtag(self, tag):
        node = self._at
        while node is not self.root and node.tag != tag:
            node = node.parent
        if node is not self.root:
            self._at = node.parent

    def handle_data(self, data):
        self._at.children.append(data)


def _parse(html):
    parser = _TreeParser()
    parser.feed(html or '')
    return parser.root


def _select(root, selector):
    """The elements a comma-separated list of tag-and-attribute selectors matches. Every clause of
    CHROME_SEL and the skip-link rule has this shape, so the selector tested is the module's own
    string."""
    out = []
    for one in selector.split(','):
        one = one.strip()
        if not one:
            continue
        named = _SEL_TAG.match(one)
        tag = named.group(1).lower() if named else ''
        clauses = [(m.group(1).lower(), m.group(2) or '', m.group(3) or '')
                   for m in _SEL_ATTR.finditer(one)]
        for node in root.walk():
            if tag and node.tag != tag:
                continue
            ok = True
            for name, op, want in clauses:
                got = node.attrs.get(name)
                if got is None or (op == '=' and got != want) \
                        or (op == '*=' and want not in got) \
                        or (op == '^=' and not got.startswith(want)) \
                        or (op == '$=' and not got.endswith(want)):
                    ok = False
                    break
            if ok and node not in out:
                out.append(node)
    return out


def _inner_text(node, hidden):
    """What a browser lays out, to the extent this matters: block elements break the line."""
    parts = []

    def go(n):
        if n in hidden or n.tag in _RAW:
            return
        block = n.tag in _BLOCK
        if block:
            parts.append('\n')
        for c in n.children:
            parts.append(c) if isinstance(c, str) else go(c)
        if block:
            parts.append('\n')

    go(node)
    lines = [' '.join(x.split()) for x in ''.join(parts).split('\n')]
    return '\n'.join(x for x in lines if x)


def _chrome_free_text(html, selector, min_items, share, label_max):
    root = _parse(html)
    hidden = set(_select(root, selector))
    for anchor in _select(root, 'a[href^="#"]'):
        label = anchor.text().strip()
        if len(label) <= 60 and _SKIP_PHRASES.match(label):
            hidden.add(anchor)
    for lst in _select(root, 'ul, ol'):
        items = [c for c in lst.children if isinstance(c, _Node) and c.tag == 'li']
        if len(items) < min_items:
            continue
        linky = 0
        for li in items:
            whole, link = li.text().strip(), li.find('a')
            if link is None or len(whole) > label_max:
                continue
            if len(link.text().strip()) >= len(whole) - 2:
                linky += 1
        if linky >= share * len(items):
            hidden.add(lst)
    return _inner_text(root.find('body') or root, hidden)


def _read(fixture):
    """Audit one fixture through the fake browser, with the resolver answered from the fixture.

    The audit asks a real resolver whether guessed locale subdomains exist, which would make the
    reading depend on the machine and on NXDOMAIN hijacking. The fixture's address map answers
    instead, deterministically.
    """
    pages = {u: tuple(v) for u, v in fixture['pages'].items()}
    hosts = {u.split('/')[2] for u in pages}

    async def resolves(host, cache, timeout=None):
        return host in hosts

    real = LA._resolves
    LA._resolves = resolves
    try:
        browser = _MapBrowser(pages, plain=_PlainClient(dict(fixture.get('plain', {}))))
        return asyncio.run(LA._audit_async(fixture['url'], browser=browser))
    finally:
        LA._resolves = real


def _reading(r):
    """Everything about a Result that describes the site.

    Run fields (`audited_at`, `tool_version`, and the builds, which hash `core.py` and would move
    on any comment edit) are left out, as is `pages`, the input echoed back. This is an allowlist,
    so a new `Result` field is left out of the digest until it is named here.
    """
    return {
        'classification': r.classification,
        'languages': list(r.languages),
        'authorship': r.authorship,
        'sufficiency': r.sufficiency,
        'machine_translation': r.machine_translation,
        'by_language': r.by_language,
        'rules': sorted(r.rules),
        'pages_read': r.pages_read,
        # Includes whether the crawl escalated. Escalation changes no class here, so without this
        # field switching it off would move nothing in this file.
        'read_quality': r.read_quality,
        'note': r.note,
        'switcher_languages': list(r.switcher_languages),
        'switcher_unresolved': r.switcher_unresolved,
        # Where the declaration pointed; `offsite_alternate_only` has a non-empty one.
        'declared_off_site': dict(r.declared_off_site or {}),
        'evidence': [{'mechanism': e.mechanism, 'url': e.url, 'language': e.language,
                      'sufficiency': e.sufficiency, 'authorship': e.authorship,
                      'server_html': e.server_html, 'server_plugin': e.server_plugin,
                      'rules': sorted(e.rules), 'quote': e.quote} for e in r.evidence],
    }


_CACHE = {}


def _readings():
    """Every fixture read once per process; several tests use the same audits."""
    if not _CACHE:
        for f in CORPUS:
            _CACHE[f['name']] = _reading(_read(f))
    return _CACHE


def _dump(readings):
    return json.dumps(readings, ensure_ascii=False, indent=1, sort_keys=True) + '\n'


def _digest(readings):
    return hashlib.sha256(_dump(readings).encode('utf-8')).hexdigest()


# **A change to this value is a change to what the instrument reports.** It can only move because a
# reading moved. When it does, say which fixture moved and from what to what, name the shape of real
# site that shares that shape, and say which measured figure no longer applies, as CONTRIBUTING.md
# asks for FREEZE. `test_every_fixture_reads_as_it_did` prints the field-level difference.
# Re-record by running the suite once with LANGACCESS_RECORD_READINGS=1, which rewrites
# tests/fixtures/reading_expected.json, then paste the digest it reports here.
READINGS = 'c70b2a30436ccb306d1db9f0922889a0c071d377124652f65e1e854b6fb6eb24'


def _expected():
    with io.open(_EXPECTED_PATH, encoding='utf-8') as fh:
        return json.load(fh)


@pytest.mark.parametrize('name', sorted(CORPUS_BY_NAME))
def test_every_fixture_reads_as_it_did(name):
    """One test per site, so a failure names the site and the field rather than a hash."""
    got, want = _readings()[name], _expected()[name]
    moved = sorted(k for k in want if got.get(k) != want[k])
    assert moved == [], (
        '%s reads differently than it did.\n  what this fixture is for: %s\n%s'
        % (name, CORPUS_BY_NAME[name]['why'],
           '\n'.join('  %s\n    was: %r\n    now: %r' % (k, want[k], got.get(k)) for k in moved)))


def test_the_readings_digest_has_not_moved():
    """The single value a person re-records, and the one that belongs in a release note."""
    readings = _readings()
    if os.environ.get('LANGACCESS_RECORD_READINGS'):
        with io.open(_EXPECTED_PATH, 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(_dump(readings))
    assert _digest(readings) == READINGS, (
        'the instrument reads these pages differently than it did. Run the suite once with '
        'LANGACCESS_RECORD_READINGS=1 to rewrite the expected file, read the diff of that file, and '
        'record the new digest with a note saying which reading moved and why.')


def test_the_run_fields_are_not_in_the_record():
    """Nothing that describes the run enters the record. The builds hash `core.py`, so holding
    them would force a re-record on every comment edit."""
    r = _read(CORPUS[0])
    assert r.tool_build and r.tool_build == r.judged_build, 'the fixture audit has to stamp them'
    record = _reading(r)
    for f in ('audited_at', 'tool_version', 'tool_build', 'judged_at', 'judged_version',
              'judged_build', 'pages'):
        assert f not in record, '%s describes the run, not the site' % f


def test_the_corpus_covers_the_classes_it_was_built_from():
    """What the corpus must cover, so that editing a fixture cannot silently drop a class after
    one re-record: every classification, every authorship value, four sufficiency rungs, the listed rules
    and languages.
    """
    readings = _readings().values()
    classifications = {r['classification'] for r in readings}
    from langaccess.review import CLASSIFICATIONS
    # tied to the published set, so a new class cannot arrive unnoticed. machine_translate_error
    # needs a clicked control and this fake browser cannot click; it is covered in test_engineering
    # (test_a_dead_control_reaches_machine_translate_error_without_a_real_browser).
    assert classifications == set(CLASSIFICATIONS) - {'machine_translate_error'}, (
        'the corpus no longer reaches every classification it can: %s' % sorted(classifications))
    authorship = {r['authorship'] for r in readings}
    assert authorship == {LA.AUTHOR_NONE, LA.AUTHOR_AUTHORED, LA.AUTHOR_SERVER_PLUGIN,
                          LA.AUTHOR_CLIENT_WIDGET, LA.AUTHOR_UNKNOWN_WIDGET}, (
        'the corpus no longer reaches every authorship: %s' % sorted(authorship))
    assert set(authorship) == set(LA.AUTHORSHIP_ORDER), (
        'the axis gained or lost a value and this floor did not move with it, which is how a value '
        'leaves the gate with nobody deciding that')
    rungs = {r['sufficiency'] for r in readings}
    assert rungs == {LA.SUFF_NONE, LA.SUFF_NOTICE, LA.SUFF_PAGE, LA.SUFF_SECTION}, (
        'the corpus no longer reaches these rungs: %s' % sorted(rungs))
    rules = {n for r in readings for n in r['rules']}
    # Rules 3 (rendered pages) and 5 (pages still in service) are not fired by any fixture, and 16
    # (a worked control without effect) cannot be, since it needs a click. `directory_profile` is
    # held by its note and classification, not by a rule number. 18 is widget_over_authored_page.
    assert rules == {1, 2, 4, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 17, 18}, (
        'the corpus fires a different set of codebook rules than it was built to fire: %s'
        % sorted(rules))
    languages = {lang for r in readings for lang in r['languages']}
    # Swahili exercises the auxiliary langid path; Tigrinya the resolution inside the Ethiopic
    # range; Nepali and Assamese the SCRIPT_FUNC_EDGE boundary in Devanagari and Bengali script;
    # Punjabi, Gujarati, Tamil and Telugu the four Brahmic ranges on locale routes.
    assert languages == {'English', 'Spanish', 'Japanese', 'Chinese', 'Ukrainian', 'Persian',
                         'Urdu', 'Swahili', 'Tigrinya', 'Nepali', 'Assamese',
                         'Punjabi', 'Gujarati', 'Tamil', 'Telugu', 'Armenian', 'Oromo',
                         'Lithuanian'}, (
        'the corpus no longer reads these languages: %s' % sorted(languages))


def test_the_corpus_holds_a_reading_the_review_queue_asks_a_person_about_for_its_declaration():
    """The off-site observation is read by `review`, the consumer that acts on it.
    `offsite_alternate_only` is the one fixture naming a language no on-site address named."""
    from langaccess.review import OFF_SITE_DECLARATION, unsettled_kind
    rd = _readings()
    off = rd['offsite_alternate_only']
    assert off['declared_off_site'] == {'alternates': 1, 'languages': ['Turkish']}
    assert off['languages'] == ['English'], 'the crawl found nothing but English on this site'
    queued = sorted(n for n, r in rd.items()
                    if unsettled_kind(dict(r, url='https://%s.example/' % n))
                    == OFF_SITE_DECLARATION)
    assert queued == ['offsite_alternate_only'], (
        'the corpus reaches the off-site queue kind on %s, and it is written to reach it on one'
        % (queued or 'nothing'))
    control = rd['onsite_alternate_declares']
    assert control['declared_off_site'] == {'alternates': 0, 'languages': []}


def test_the_chrome_selector_still_names_what_it_was_written_to_name():
    """The chrome selector, through the second implementation above, on the skip-link wrapper
    fixture: the result is narrower than the body, and the wrapper survives with its Spanish. The
    last line checks the page reading, taken off the served document, finds the Spanish too.
    """
    fixture = CORPUS_BY_NAME['skip_link_target_wrapper']
    html, body = fixture['pages'][fixture['url']][0], fixture['pages'][fixture['url']][1]
    main = _chrome_free_text(html, LA.CHROME_SEL, LA.CHROME_LIST_MIN_ITEMS, LA.CHROME_LIST_SHARE,
                             LA.CHROME_LABEL_MAX)
    assert main and main != body, (
        'the chrome-free text of this page is the whole page, so nothing in it is furniture and the '
        'selector decides nothing here')
    assert 'Skip to content' in body and 'Skip to content' not in main
    assert 'id="wp--skip-link--target"' in html
    assert 'El Centro de Bienvenida' in main
    assert _readings()['skip_link_target_wrapper']['languages'] == ['English', 'Spanish']


def test_the_corpus_holds_a_document_whose_attribute_carries_a_greater_than():
    """An attribute value with a literal `>` is the shape that tests the tag stripper. The input is
    asserted as well as the answer, so a fixture edit cannot drop the character unnoticed."""
    carriers = sorted(f['name'] for f in CORPUS
                      for h in list(f['pages'].values()) + list(f.get('plain', {}).values())
                      for doc in ([h[0]] if isinstance(h, list) else [h])
                      if re.search(r'''=\s*"[^"<]*>[^"<]*"''', doc))
    assert 'attribute_greater_than_over_the_floor' in carriers, (
        'no fixture carries an attribute value with a literal greater-than sign, so the corpus '
        'cannot tell the tag stripper from a character class: %s' % carriers)
    rd = _readings()
    over, prose = (rd['attribute_greater_than_over_the_floor'],
                   rd['attribute_greater_than_in_the_prose'])
    # leaked markup must not lift a page over the length floor
    assert over['classification'] == 'unreachable' and over['pages_read'] == 0
    # nor enter the rung or a quote on a page whose prose is real
    assert prose['classification'] == 'true_multilingual'
    assert prose['by_language']['Spanish'] == {'authorship': 'authored',
                                               'sufficiency': LA.SUFF_PAGE}
    assert all('class=' not in e['quote'] and 'data-' not in e['quote']
               for e in prose['evidence']), 'markup reached a quoted piece of evidence'


def test_the_corpus_holds_a_site_of_each_shape_the_english_reading_can_take():
    """English only, Spanish only (English absent from `languages`), and bilingual."""
    rd = _readings()
    only_english = rd['english_only']
    assert only_english['languages'] == ['English'], (
        'a site written only in English has to say English and nothing else: %s'
        % only_english['languages'])

    only_spanish = rd['unique_word_outside_the_window']
    assert only_spanish['languages'] == ['Spanish'], (
        'a site written only in Spanish has to say Spanish and NOT English, which is the half of '
        'this that carries information: %s' % only_spanish['languages'])
    assert 'English' not in only_spanish['by_language']

    for name in ('authored_spanish_page', 'bilingual_notice'):
        assert rd[name]['languages'] == ['English', 'Spanish'], (
            '%s is a bilingual site and has to name both: %s' % (name, rd[name]['languages']))
        assert set(rd[name]['by_language']) == {'English', 'Spanish'}

    # the English row's axes come from the same machinery as every other language's
    assert rd['english_only']['by_language']['English'] == {'authorship': 'authored',
                                                            'sufficiency': LA.SUFF_PAGE}
    # a site that was not read reports no English
    assert rd['bot_wall']['by_language'] == {} and rd['bot_wall']['languages'] == []

    # English is reported and never counted, so no English evidence is on any Result.
    stray = sorted(name for name, r in rd.items()
                   if any(e['language'] == 'English' for e in r['evidence']))
    assert stray == [], (
        'English evidence reached Result.evidence on %s, which is the list every classification, rule and '
        'axis is derived from' % stray)
    assert only_english['classification'] == 'english_only'
    assert rd['authored_spanish_page']['classification'] == 'true_multilingual'


def test_the_corpus_holds_a_page_whose_second_language_is_inside_a_social_feed():
    """A feed embed is someone else's writing, identified by its container.

    The document has the Spanish, the reader without the containers does not, and the site reads
    `english_only`. Only the plain-client route is exercised; `tests/test_core.py` holds the
    selector and the byte reader to one list of containers.
    """
    fixture = CORPUS_BY_NAME['social_feed_container']
    doc = list(fixture['plain'].values())[0]
    assert 'id="sb_instagram"' in doc and 'class="sbi_item"' in doc, (
        'the fixture no longer carries a feed container, so nothing in it is a feed')
    assert 'Spanish' in LA.languages_in(LA._text_from_html(doc)), (
        'the feed in this fixture carries no Spanish, so removing it proves nothing')
    assert 'Spanish' not in LA.languages_in(LA._page_text(doc))
    reading = _readings()['social_feed_container']
    assert reading['classification'] == 'english_only' and reading['languages'] == ['English']


def test_the_corpus_holds_the_shapes_a_browser_does_not_lay_out():
    """The reading is the served document, so text a browser does not lay out is read.

    Two positive fixtures (paired language-tagged spans, and a `display:none` panel as tabs,
    accordions and carousels leave): the document has the Spanish, the recorded browser text does
    not, and the site reads true_multilingual with the Spanish quoted and server-confirmed.

    The control is a hidden English mobile menu, present in most themes, which yields no evidence.
    """
    rd = _readings()
    for name, host in (('hidden_language_span_pair', 'hidden-span'),
                       ('display_none_language_panel', 'hidden-panel')):
        fixture = CORPUS_BY_NAME[name]
        doc, browser_text = fixture['pages'][fixture['url']][:2]
        assert 'Nuestro centro' in doc, (
            '%s no longer carries Spanish in its document, so hiding it proves nothing' % name)
        assert 'Nuestro centro' not in browser_text, (
            '%s records a browser text that already carried the Spanish, so the fixture no longer '
            'models a page whose markup keeps it out of the layout' % name)
        assert 'Nuestro centro' in LA._page_text(doc)
        reading = rd[name]
        assert reading['classification'] == 'true_multilingual'
        assert reading['languages'] == ['English', 'Spanish']
        quoted = [e for e in reading['evidence'] if e['language'] == 'Spanish']
        assert len(quoted) == 1 and 'Nuestro centro' in quoted[0]['quote']
        assert quoted[0]['server_html'], 'the server ships it, which is what authorship turns on'

    control = CORPUS_BY_NAME['hidden_english_mobile_menu']
    doc = control['pages'][control['url']][0]
    assert 'display:none' in doc and 'Volunteer' in doc, (
        'the control no longer carries a hidden menu, so it controls for nothing')
    assert 'Volunteer' in LA._page_text(doc), 'the reader does read it; that is the point'
    assert rd['hidden_english_mobile_menu']['classification'] == 'english_only'
    assert rd['hidden_english_mobile_menu']['languages'] == ['English']
    assert rd['hidden_english_mobile_menu']['evidence'] == []


def test_the_corpus_holds_a_page_whose_only_second_language_is_a_quoted_testimonial():
    """A testimonial is someone else's writing, identified by its container.

    As with the feed, the Spanish is in the document and not in the reading, and the site reads
    `english_only`. Unlike the feed, the quotation remains on the record at rung 1.
    """
    fixture = CORPUS_BY_NAME['quoted_testimonial_only']
    doc = list(fixture['plain'].values())[0]
    assert 'class="testimonial-card"' in doc, (
        'the fixture no longer carries a testimonial container, so nothing in it is a testimonial')
    assert 'Spanish' in LA.languages_in(LA._text_from_html(doc)), (
        'the testimonial in this fixture carries no Spanish, so removing it proves nothing')
    assert 'Spanish' not in LA.languages_in(LA._page_text(doc))
    reading = _readings()['quoted_testimonial_only']
    assert reading['classification'] == 'english_only' and reading['languages'] == ['English']
    quoted = [e for e in reading['evidence'] if e['mechanism'] == LA.MECH_TESTIMONIAL]
    assert [(e['language'], e['sufficiency'], e['authorship']) for e in quoted] == [
        ('Spanish', LA.SUFF_TOKEN, LA.AUTHOR_NONE)], (
        'the quotation has to stay on the record, or this is a reading that vanished')
    assert reading['by_language']['Spanish']['sufficiency'] == LA.SUFF_NONE


def test_the_corpus_holds_the_page_the_container_rule_must_not_take():
    """Spanish testimonials beside the organization's own Spanish paragraph. The paragraph is
    outside the containers and is the counted evidence; a container widened to swallow it would
    move this fixture.
    """
    fixture = CORPUS_BY_NAME['own_paragraph_beside_testimonials']
    doc = list(fixture['plain'].values())[0]
    assert 'class="testimonial-card"' in doc and 'Nuestro centro ofrece' in doc
    reading = _readings()['own_paragraph_beside_testimonials']
    # Under rule 3 a passage inside an English page is recorded (criteria C3) but does not make
    # the site true_multilingual.
    assert reading['classification'] == 'english_only'
    counted = [e for e in reading['evidence'] if e['mechanism'] == 'inline_text']
    assert [e['language'] for e in counted] == ['Spanish'], (
        "the organization's own paragraph is what the classification rests on")
    assert 'Nuestro centro ofrece' in counted[0]['quote']
    assert any(e['mechanism'] == LA.MECH_TESTIMONIAL for e in reading['evidence'])


def test_every_address_in_the_corpus_is_a_reserved_one():
    """No page captured from a real organization may enter the corpus. `.example` is reserved by
    RFC 2606; the two platform hosts are explained at `_PLATFORM_HOSTS`."""
    for f in CORPUS:
        addresses = [f['url']] + sorted(f['pages']) + sorted(f.get('plain', {}))
        for a in addresses:
            host = a.split('/')[2]
            assert host.endswith('.example') or host in _PLATFORM_HOSTS, (
                '%s carries the address %s, which is neither a reserved name nor one of the two '
                'platforms the corpus names on purpose' % (f['name'], a))


def test_every_fixture_says_what_it_is_for():
    """A fixture nobody can read is a fixture nobody will fix when it fails."""
    thin = sorted(f['name'] for f in CORPUS if len(f.get('why', '').strip()) < 40)
    assert thin == [], 'these fixtures do not say what they pin: %s' % thin
