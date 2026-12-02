# -*- coding: utf-8 -*-
"""Known-answer tests for the language detector.

A detector whose failure mode is silence needs cases with known answers: a function-word list
written without accents, or a backspace byte where a word boundary was meant, both look like a
site with no non-English content.

These tests are pure functions (languages_in, _routes, precedence, regex health) and touch no
network and launch no browser. Browser-dependent tests live in tests/test_live.py, marked `live`
and skipped by default.
"""
import collections
import re
import time

import asyncio
import pytest

from langaccess import core as LA


LANGUAGE_CASES = [
    # --- a real sentence in the language proves the language
    ('es prose', 'Nuestros servicios para la comunidad son gratuitos. Recursos e información para familias.',
     ['Spanish']),
    ('hu prose', 'A szolgáltatásaink ingyenesek. Jelentkezés a magyar tanfolyamra. Oktatás gyerekeknek.',
     ['Hungarian']),
    ('ko prose', '본 기관은 이민자 가정을 위해 무료 법률 상담과 통역 서비스를 제공하고 있습니다. 문의해 주세요.',
     ['Korean']),
    # English is read like every other Latin-script language, so this names itself. The four cases
    # below name NOTHING: a name, a language menu, one greeting and an address do not contain four
    # distinct function words of any one language inside one window.
    ('en prose', 'Our services for the community are free. Resources and information for families.',
     ['English']),
    # --- text that must name no language
    ('org name only', 'Casa Buena Community Center, 123 Main Street, Suite 4', []),
    ('menu of languages', 'English 한국어 (Korean) ខ្មែរ (Khmer) ภาษาไทย (Thai) Tiếng Việt हिन्दी 中文', []),
    ('one greeting', 'Bienvenidos! Welcome to our organization. We serve families across the county.', []),
    ('address only', 'Oficina: 500 Main St. Tel 555-1234', []),
    # --- a script is named by its language, not by itself
    ('hindi prose', 'हमारी संस्था प्रवासी परिवारों को निःशुल्क कानूनी सहायता और अनुवाद सेवाएं प्रदान करती है।', ['Hindi']),
    ('russian prose', 'Наша организация предоставляет бесплатную юридическую помощь семьям иммигрантов.',
     ['Russian']),
]

LINK_CASES = [
    # the case is the SHAPE: a mailto whose local part contains a language word
    ('mailto is not a route', 'href="mailto:russian-school@example.org"', False),
    ('path names a language', 'href="https://x.org/contact-chinese/"', True),
    ('file names a language', 'href="/forms/spanish-intake.pdf"', True),
    ('foreign domain is not a route', 'href="https://www.hungarianweekly.example/articles/x"', False),
]

CLASSIFICATION_CASES = [
    # (has widget, has own-language evidence) -> classification
    ('widget alone', True, False, 'machine_translate'),
    # Rule 3: a passage inside an English page is recorded (criteria C3) but does not make a site
    # true_multilingual; a page written in the language does.
    ('widget and one own paragraph', True, True, 'machine_translate'),
    ('own writing alone', False, True, 'english_only'),
    ('neither', False, False, 'english_only'),
]


@pytest.mark.parametrize('name,text,want', LANGUAGE_CASES, ids=[c[0] for c in LANGUAGE_CASES])
def test_languages_in(name, text, want):
    assert LA.languages_in(text) == want


@pytest.mark.parametrize('name,html,want', LINK_CASES, ids=[c[0] for c in LINK_CASES])
def test_routes(name, html, want):
    # a language-named path or filename is a route worth trying; a mailto link or an unrelated
    # foreign-language domain name is not, even though it may contain a language word
    hit = bool([u for u in LA._routes(html, 'https://x.org/')
                if not u.endswith(('/es', '/es/', '/espanol', '/zh', '/zh-hans', '/ko', '/vi', '/ar',
                                   '/ru', '/fr', '/ht', '/pt'))])
    assert hit == want


@pytest.mark.parametrize('name,widget,own,want', CLASSIFICATION_CASES, ids=[c[0] for c in CLASSIFICATION_CASES])
def test_classification_precedence(name, widget, own, want):
    # exercises the rule the tool applies, not a re-implementation of it in the test
    ev = [LA.Evidence('inline_text', 'u', 'q', 'Spanish')] if own else []
    assert LA.classification_for(ev, 'Google Translate' if widget else '') == want


WIDGET_EVIDENCE_CASES = [
    # (mechanism, with a widget present, classification) -- a widget manufactures routes and controls, so
    # under one they are not evidence that it is doing anything more than translating
    ('translated_page', True, 'machine_translate'),
    # a control clicked, the page swapped in place: the widget is working, so machine translation
    ('language_control', True, 'machine_translate'),
    # a single own-mechanism item under a widget does not make the site multilingual
    ('inline_text', True, 'machine_translate'),
    ('translation_plugin', True, 'machine_translate'),
    # with no widget in the page, every mechanism counts
    ('translated_page', False, 'true_multilingual'),
    ('language_control', False, 'true_multilingual'),
]


@pytest.mark.parametrize('mech,widget,want', WIDGET_EVIDENCE_CASES,
                         ids=[f'{m}-{"widget" if w else "no widget"}' for m, w, _ in WIDGET_EVIDENCE_CASES])
def test_widget_cannot_be_outvoted_by_what_it_makes(mech, widget, want):
    ev = [LA.Evidence(mech, 'https://x.org/es', 'texto', 'Spanish')]
    assert LA.classification_for(ev, 'Google Translate' if widget else '') == want


ROUTE_HOST_CASES = [
    ('own path names a language', 'https://x.org/', '<a href="/programas-espanol">x</a>',
     'https://x.org/programas-espanol', True),
    ('another company on LinkedIn', 'https://x.org/',
     '<a href="https://www.linkedin.com/company/spanish-american-committee/">in</a>',
     'linkedin.com', False),
    ('www and bare host are one site', 'https://www.x.org/',
     '<a href="https://x.org/contact-spanish">x</a>', 'https://x.org/contact-spanish', True),
]


@pytest.mark.parametrize('name,base,html,needle,want', ROUTE_HOST_CASES,
                         ids=[c[0] for c in ROUTE_HOST_CASES])
def test_routes_stay_on_the_organizations_own_site(name, base, html, needle, want):
    # a page on someone else's domain is not evidence about this organization's website, however
    # its path reads
    assert any(needle in u for u in LA._routes(html, base)) is want


CYRILLIC_CASES = [
    # the Cyrillic range alone cannot name a language; calling all of it Russian misreads
    # Ukrainian, Bulgarian and Serbian
    ('ukrainian', 'Наша школа запрошує дітей на заняття з української мови. Ми працюємо щосуботи.',
     'Ukrainian'),
    ('bulgarian', 'Асоциацията на българските училища обединява училища, които преподават български език.',
     'Bulgarian'),
    ('russian', 'Наша организация предоставляет бесплатную юридическую помощь семьям иммигрантов.',
     'Russian'),
    ('serbian', 'Наша организација пружа бесплатну правну помоћ породицама сваки дан.', 'Serbian'),
]


@pytest.mark.parametrize('name,text,want', CYRILLIC_CASES, ids=[c[0] for c in CYRILLIC_CASES])
def test_cyrillic_is_named_by_its_own_language(name, text, want):
    assert LA.languages_in(text) == [want]


PARAGRAPH_CASES = [
    # the rules ask for a paragraph, not a label: Spanish titles scattered through an English page
    # are not one
    ('titles scattered through an English page',
     'Annual Report 2025 Informe Anual de AVANCE 2025 Publications Declaracion sobre las Revelaciones '
     + ('english filler text here ' * 60) + ' Resources Guia para nuestros programas', False),
    ('one Spanish paragraph',
     'Nuestros servicios para la comunidad son gratuitos. Ofrecemos informacion y recursos para las '
     'familias que necesitan ayuda con este proceso, y todos pueden hacer una cita.', True),
]


@pytest.mark.parametrize('name,text,want', PARAGRAPH_CASES, ids=[c[0] for c in PARAGRAPH_CASES])
def test_a_paragraph_not_a_label(name, text, want):
    assert bool(LA.languages_in(text)) is want


LOCALE_CASES = [
    # Rule 28: under a widget, the address's shape does not decide it.
    # A page the server sends in the language is the site's published page; the same page seen only
    # after the widget ran is the widget's output.
    'https://x.org/es', 'https://x.org/es/', 'https://es.x.org/', 'https://x.org/?lang=es',
    'https://x.org/know-your-rights-conozca-sus-derechos',
]


@pytest.mark.parametrize('url', LOCALE_CASES)
def test_a_locale_mirror_is_not_the_organizations_own_page(url):
    sent = [LA.Evidence('translated_page', url, 'texto en espanol', 'Spanish', server_html=True)]
    seen = [LA.Evidence('translated_page', url, 'texto en espanol', 'Spanish')]
    assert LA.classification_for(sent, 'Google Translate') == 'true_multilingual'
    assert LA.classification_for(seen, 'Google Translate') == 'machine_translate'


def test_interior_pages_are_same_site_and_not_documents():
    html = ('<a href="/about-us">About</a><a href="/teachers/anna">Anna</a>'
            '<a href="/flyer-espanol.pdf">Folleto</a>'
            '<a href="https://elsewhere.org/programs">Programs</a>')
    got = LA._interior(html, 'https://x.org/')
    assert 'https://x.org/about-us' in got and 'https://x.org/teachers/anna' in got
    assert not any('.pdf' in u for u in got)          # a document is not the website
    assert not any('elsewhere.org' in u for u in got)  # someone else's site is not this one


def test_the_widget_selector_names_the_common_widgets():
    for marker in ('google_translate_element', 'weglot', 'gtranslate', 'conveythis'):
        assert marker in LA.WIDGET_SEL


def test_deep_paths_are_only_tried_when_asked():
    """The default configuration is the published one, so the deeper routes must not leak into
    it; asking for them must add them."""
    html = '<a href="/about">About</a>'
    shallow = LA._routes(html, 'https://x.org/')
    deep = LA._routes(html, 'https://x.org/', deep=True)
    assert 'https://x.org/korean' not in shallow
    assert 'https://x.org/korean' in deep
    assert 'https://x.org/espanol' in shallow          # the short list is tried by default
    assert set(shallow) < set(deep)


def test_deep_paths_are_well_formed():
    assert len(LA.DEEP_PATHS) == len(set(LA.DEEP_PATHS))
    assert all(p.startswith('/') and ' ' not in p for p in LA.DEEP_PATHS)
    assert not set(LA.DEEP_PATHS) & set(LA.TRY_PATHS)   # no path fetched twice


def test_audit_takes_deep_and_timeout():
    """A run over many sites must be able to cap the time spent on one site."""
    import inspect
    for fn in (LA.audit, LA.audit_async):
        params = inspect.signature(fn).parameters
        assert 'deep' in params and 'timeout' in params
        assert params['deep'].default is False and params['timeout'].default is None


def test_func_regexes_are_healthy():
    """Every language's regex must match the first word of its own function-word list.

    Guards against an unfolded (accented) word list that never matches a folded page, and a literal
    backspace byte (\\x08) in place of a word-boundary \\b, which switches a regex off.
    """
    bad = [k for k, r in LA.FUNC_RX.items()
           if '\x08' in r.pattern or not r.search(LA._fold(LA.FUNC[k].split()[0]))]
    assert bad == []


# A control is a language name and nothing else. A sentence that happens to contain one is not a switcher,
# and clicking every link whose text mentions Spanish would walk the whole site.
import pytest
from langaccess.core import LANGLABEL


@pytest.mark.parametrize('label,is_control', [
    ('Español', True), ('中文', True), ('한국어', True), ('Spanish', True), ('Tagalog', True),
    ('Home', False), ('EN', False), ('Read more in Spanish about our services', False),
    ('Español para familias inmigrantes', False),
])
def test_language_control_label(label, is_control):
    assert bool(LANGLABEL.match(label)) is is_control


AUX_CASES = [
    # langid fills only what the package's own lists cannot express
    ('a Lithuanian paragraph',   # this one the package's own list covers
     'Musu mokykla kviecia vaikus i lietuviu kalbos pamokas. Mes dirbame kiekviena sestadieni ir '
     'visi vaikai yra bendruomenes dalis, todel labai svarbu dalyvauti kartu su seima.', True),
    # False here means langid must not put a NAME on English prose. English has a list of its own,
    # so `languages_in` answers 'English'; the assertion below ignores that reading.
    ('an English paragraph',
     'Our services for the community are free. Resources and information for families. We help '
     'everyone who comes to our office each week of the year.', False),
    ('an organization name and an address', 'Casa Buena Community Center, 123 Main Street', False),
]


@pytest.mark.parametrize('name,text,want', AUX_CASES, ids=[c[0] for c in AUX_CASES])
def test_langid_fills_only_the_gaps(name, text, want):
    assert bool([n for n in LA.languages_in(text) if n != 'English']) is want


def test_the_auxiliary_never_overrides_a_language_the_lists_cover():
    """A language the lists already judge must not be re-judged by langid."""
    spanish = ('Nuestros servicios para la comunidad son gratuitos. Ofrecemos informacion y '
               'recursos para las familias que necesitan ayuda con este proceso.')
    assert LA.languages_in(spanish, aux=False) == LA.languages_in(spanish, aux=True)
    # whatever langid says, a name the lists already own is never taken from it
    assert not set(LA._aux_languages(spanish, LA.COVERED)) & LA.COVERED


WALL_CASES = [
    ('cloudflare', 'Just a moment... Checking your browser before accessing', True),
    ('site connection check',
     'example.org Checking the site connection security This page requires cookies to be '
     'enabled in your browser settings. Please check this setting and try again.', True),
    ('captcha', 'Please complete the captcha to continue', True),
    ('an ordinary page', 'Welcome to our organization. We serve immigrant families across the county '
                         'with legal help, English classes and case management.', False),
    ('a page that merely mentions cookies',
     'We use cookies on this site to improve your experience. Our services for the community are '
     'free and open to everyone.', False),
]


@pytest.mark.parametrize('name,text,want', WALL_CASES, ids=[c[0] for c in WALL_CASES])
def test_an_interstitial_is_not_the_site(name, text, want):
    """Reading an interstitial as the page reports english_only for a site that was never read,
    which is the confusion the unreachable class exists to prevent."""
    assert bool(LA.WALL_RX.search(text)) is want


def test_a_widget_that_translates_nothing_is_not_machine_translation():
    """A widget route that comes back word for word in English translated nothing, so nothing is
    claimed. A Google Translate widget publishes no route and rewrites the page in place, so finding
    no translated route says only that the tool never exercised it."""
    assert LA.classification_for([], 'Weglot', route_was_english=True) == 'english_only'
    assert LA.classification_for([], 'Google Translate') == 'machine_translate'
    produced = [LA.Evidence('translated_page', 'https://x.org/es', 'texto', 'Spanish',
                            server_html=True)]
    # rule 28: a translation at the site's own address that the server sends is published text,
    # whoever's system made it
    assert LA.classification_for(produced, 'Weglot') == 'true_multilingual'


def test_a_plugin_marker_alone_is_not_content():
    """A translation plugin marker with no non-English text is not content."""
    marker_only = [LA.Evidence('translation_plugin', 'https://x.org/', 'wpml', '')]
    assert LA.classification_for(marker_only, '') == 'english_only'
    with_text = marker_only + [LA.Evidence('translated_page', 'https://x.org/es/', 'texto', 'Spanish')]
    assert LA.classification_for(with_text, '') == 'true_multilingual'
    # a passage inside an English page is recorded, not counted (rule 3)
    passage = marker_only + [LA.Evidence('inline_text', 'https://x.org/', 'texto', 'Spanish')]
    assert LA.classification_for(passage, '') == 'english_only'


SCRIPT_PARAGRAPH_CASES = [
    ('a Khmer heading', 'ព័ត៌មានអំពីវ៉ាក់សាំង COVID-19 Video Collection', False),
    ('a Khmer sentence',
     'មជ្ឈមណ្ឌលវប្បធម៌កម្ពុជាផ្តល់ថ្នាក់រៀនភាសាខ្មែរ និងកម្មវិធីសម្រាប់យុវជននៅក្នុងសហគមន៍របស់យើង។', True),
    ('a Chinese nav row', '社区服务 志愿者 捐赠 联系我们', False),
    ('a Chinese sentence', 'ACSC致力于通过评估、导航和协助亚裔老年社区成员的社交需求，为他们提供全面的支持服务。', True),
]


@pytest.mark.parametrize('name,text,want', SCRIPT_PARAGRAPH_CASES,
                         ids=[c[0] for c in SCRIPT_PARAGRAPH_CASES])
def test_the_paragraph_standard_applies_to_every_script(name, text, want):
    """Short titles in a non-Latin script are not a paragraph: every script is held to the
    paragraph standard Latin is."""
    assert bool(LA.languages_in(text)) is want


# ------------------------------------------------------------------ Spanish against Portuguese
#
# The two thinnest unique-word lists in the package, and the pair the subtraction cannot separate on
# words alone. The tests pin the measurement, not the mechanism: a shared word licenses neither, and
# the two orthographic marks keep true Portuguese readings once `dos` is shared.

# a real Spanish paragraph whose every function word is one Portuguese also uses
SHARED_SPANISH = ('Este taller esta abierto para toda la familia y cada persona del barrio que '
                  'quiera venir a los ninos y a los mayores.')
# the same paragraph in Portuguese
SHARED_PORTUGUESE = ('Este encontro esta aberto para toda a familia e cada pessoa do bairro que '
                     'queira vir.')


def test_a_word_two_languages_share_licenses_neither():
    """`dos` is also the Spanish numeral, so it must be shared: unique to Portuguese, it licenses a
    Portuguese reading off Spanish prose."""
    es = set(LA._fold(LA.FUNC['Spanish']).split())
    pt = set(LA._fold(LA.FUNC['Portuguese']).split())
    assert 'dos' in es and 'dos' in pt
    assert 'dos' in LA._SHARED
    assert not LA.FUNC_ONLY_RX['Portuguese'].search('dos')
    assert not LA.FUNC_ONLY_RX['Spanish'].search('dos')
    # a Spanish sentence counting to two
    spanish = ('No hay dos personas que experimenten el duelo de la misma manera, y cada familia '
               'puede pedir ayuda con este proceso cuando la necesite.')
    assert LA.languages_in(spanish, aux=False) == ['Spanish']


def test_english_shares_no_word_with_another_language():
    """The English list must be disjoint from every other list.

    `_SHARED` is counted over the non-English lists, so English cannot thin any language's
    unique-word license. A word in both English and German would be unique to German by the count
    and would still license English off German prose. For this reason `once` (Turkish) and `take`
    (Ukrainian) are not in the English list.
    """
    english = set(LA._fold(LA.FUNC['English']).split())
    others = set()
    for name, words in LA.FUNC.items():
        if name != 'English':
            others |= set(LA._fold(words).split())
    assert english & others == set(), (
        'these English words are also in another language list, so `_SHARED` no longer describes '
        'the language they were taken from: %s' % sorted(english & others))
    assert english & LA._SHARED == set()
    # and therefore English's own license is its whole list and can never be the binding test
    assert set(LA._fold(LA.FUNC['English']).split()) - LA._SHARED == english


def test_adding_english_left_every_other_languages_licence_where_it_was():
    """`_SHARED` is what the non-English lists share with EACH OTHER, and each language licenses
    itself on the rest of its words.

    Recomputed from the dict rather than compared with a recorded list, so the test states the rule
    instead of a snapshot of it.
    """
    # The count is asserted so that a new list fails here and is checked against every other
    # language's license.
    twenty = {k: v for k, v in LA.FUNC.items() if k != 'English'}
    assert len(twenty) == 21
    counted = collections.Counter(w for v in twenty.values()
                                  for w in set(LA._fold(v).split()))
    assert LA._SHARED == {w for w, c in counted.items() if c > 1}
    for name, words in twenty.items():
        own = set(LA._fold(words).split()) - LA._SHARED
        assert own, '%s has no word of its own' % name
        assert LA.FUNC_ONLY_RX[name].pattern == (
            r'\b(?:' + '|'.join(sorted(own)) + r')\b'), (
            '%s no longer licenses itself on the words it licensed itself on' % name)


def test_english_is_read_by_the_paragraph_rule_like_every_other_latin_language():
    """Four distinct function words inside one window, and a label or an address is not a page."""
    assert LA.languages_in('Our services for the community are free and open to all families '
                           'across the county every week of the year.', aux=False) == ['English']
    # below the four-distinct-words floor, which is what keeps a nav label out
    assert LA.languages_in('Home About Contact Donate', aux=False) == []
    assert LA.languages_in('Casa Buena Community Center, 123 Main Street, Suite 4',
                           aux=False) == []
    # a Spanish paragraph names Spanish and NOT English, which is the informative half
    assert LA.languages_in(
        'Nuestros servicios para la comunidad son gratuitos. Ofrecemos informacion y recursos '
        'para las familias que necesitan ayuda con este proceso.', aux=False) == ['Spanish']


def test_english_needs_no_orthographic_licence_and_is_not_in_the_pair_system():
    """ORTHO_ONLY is the Spanish-Portuguese pair machinery and English is not part of it.

    `languages_in` asks for an orthographic mark only when the unique-word test fails, and English's
    cannot fail while its list is disjoint from the others, so plain ASCII English prose is read on
    words alone.
    """
    assert 'English' not in LA.ORTHO_ONLY
    plain = ('Our office provides free legal help to immigrant families across the county every '
             'day of the week and anyone can make an appointment with a caseworker.')
    assert not re.search(r'[^\x00-\x7f]', plain), 'the fixture has to be plain ASCII'
    assert LA.languages_in(plain, aux=False) == ['English']


def test_a_mark_one_of_the_pair_writes_licenses_the_reading_the_words_cannot():
    """The second license, and both languages of the pair, on prose with no unique word."""
    assert LA.languages_in(SHARED_SPANISH, aux=False) == []
    assert LA.languages_in(SHARED_SPANISH.replace('ninos', 'niños'), aux=False) == ['Spanish']
    assert LA.languages_in(SHARED_PORTUGUESE, aux=False) == []
    assert LA.languages_in(SHARED_PORTUGUESE + ' Mais informação e apoio.',
                           aux=False) == ['Portuguese']


def test_the_mark_has_to_be_inside_the_window_that_fired():
    """A mark elsewhere on a long page (a name in a donor list, a passage in another language)
    licenses nothing; the mark has to be inside the window whose words fired."""
    far = SHARED_SPANISH + (' filler ' * 200) + ' niños'
    assert LA.languages_in(far, aux=False) == []
    assert LA.languages_in(SHARED_SPANISH + ' niños', aux=False) == ['Spanish']


def test_the_portuguese_mark_is_the_cedilla_form_and_not_the_bare_tilde():
    """Vietnamese writes ã and õ, and a country dropdown lists `São Tomé & Príncipe`, so the bare
    tilde cannot be the Portuguese mark."""
    country_list = SHARED_PORTUGUESE + ' Samoa San Marino São Tomé & Príncipe Saudi Arabia'
    assert LA.languages_in(country_list, aux=False) == []
    assert LA.ORTHO_ONLY['Portuguese'].search('informação')
    assert LA.ORTHO_ONLY['Portuguese'].search('Percepções')
    assert not LA.ORTHO_ONLY['Portuguese'].search('São Paulo')
    assert not LA.ORTHO_ONLY['Portuguese'].search('CẢNH BÁO HÃY CẨN THẬN')


def test_only_the_measured_pair_has_a_mark_list():
    """A mark list for a language whose words are not shared would be a rule with nothing behind it,
    so only the Spanish-Portuguese pair has one."""
    assert sorted(LA.ORTHO_ONLY) == ['Portuguese', 'Spanish']


def test_the_offset_map_reproduces_the_fold():
    """`_fold_offsets` is only correct if its text is `_fold`'s own, and the reason it exists at all
    is that NFKD is not length-preserving: the ligature expands, the decomposed letter contracts."""
    cases = ['ﬁne', '½ cup', '①', 'ﾊ', 'café', 'niño',
             'ação', '', ' ', 'क्ष', SHARED_SPANISH, SHARED_PORTUGUESE,
             SORANI_PROSE, KURMANJI_PROSE, PASHTO_PROSE]
    for t in cases:
        folded, idx = LA._fold_offsets(t)
        assert folded == LA._fold(t), repr(t)
        assert len(idx) == len(folded)
        assert all(0 <= i < len(t) for i in idx)
        assert idx == sorted(idx)
    # and the drift it protects against is real rather than theoretical
    drifty = 'oﬁcina ½ hora niños'
    assert len(LA._fold(drifty)) != len(drifty)


def test_the_spans_agree_with_the_yes_or_no():
    """`_paragraph_spans` is the same search as `_in_one_paragraph` reporting where it landed, and a
    reading depends on the two agreeing."""
    for text in (SHARED_SPANISH, SHARED_PORTUGUESE, 'nothing here at all',
                 'para para para para', SHARED_SPANISH + ' ' * 900 + SHARED_SPANISH):
        folded = LA._fold(text)
        for name, rx in LA.FUNC_RX.items():
            hits = [(m.start(), m.group(0).lower()) for m in rx.finditer(folded)]
            assert bool(LA._paragraph_spans(hits)) is LA._in_one_paragraph(hits), (name, text[:40])


def test_a_classification_of_multilingual_has_to_name_the_language():
    """A true_multilingual classification with no language recorded is a claim a reader has no way to
    check."""
    unnamed = [LA.Evidence('translation_plugin', 'https://x.org/', 'wpml', '')]
    assert LA.classification_for(unnamed, '') == 'english_only'
    named = [LA.Evidence('translated_page', 'https://x.org/servicios', 'texto', 'Spanish')]
    assert LA.classification_for(named, '') == 'true_multilingual'


NOT_A_WEBSITE_CASES = [
    ('a Facebook page', 'www.facebook.com', True),
    ('an Instagram page', 'instagram.com', True),
    ('a builder subdomain the org runs', 'someorg.wordpress.com', False),
    ('an ordinary domain', 'example.org', False),
]


@pytest.mark.parametrize('name,host,want', NOT_A_WEBSITE_CASES, ids=[c[0] for c in NOT_A_WEBSITE_CASES])
def test_a_social_page_is_not_the_organizations_website(name, host, want):
    """A social page's language handling belongs to the platform. A site-builder subdomain is the
    organization's own site; it has simply not bought a domain."""
    assert bool(LA.SOCIAL_HOST.match(host)) is want


PARKED_CASES = [
    ('a registrar sales page', 'This domain is for sale. Inquire about this domain today.', True),
    ('a parking service', 'This webpage was generated by the domain owner using Sedoparking', True),
    ('an ordinary page', 'Welcome to our community center. We offer free legal help and ESL classes.',
     False),
    ('a page that mentions selling', 'Our thrift store sells donated clothing to fund our programs.',
     False),
]


@pytest.mark.parametrize('name,text,want', PARKED_CASES, ids=[c[0] for c in PARKED_CASES])
def test_a_parked_domain_is_not_the_site(name, text, want):
    """Reporting english_only for a registrar's sales page says something about an organization's
    website that was never checked, the same confusion a bot wall would cause."""
    assert bool(LA.PARKED_RX.search(text)) is want


JAPANESE_CASES = [
    # a Japanese sentence alternates kana and kanji; read as separate scripts, neither forms a
    # long enough run
    ('a Japanese sentence',
     'さくら日本語学校は、日本語を母語とする子どもたちのために国語教育を提供しています。', ['Japanese']),
    ('a Chinese sentence with no kana',
     'ACSC致力于通过评估、导航和协助亚裔老年社区成员的社交需求，为他们提供全面的支持服务。', ['Chinese']),
]


@pytest.mark.parametrize('name,text,want', JAPANESE_CASES, ids=[c[0] for c in JAPANESE_CASES])
def test_japanese_is_kana_and_kanji_together(name, text, want):
    assert LA.languages_in(text) == want


def test_rule_six_belongs_to_route_based_widgets_only():
    """Weglot and GTranslate serve a translated page at a real address, so one of their routes
    coming back in English shows the widget translates nothing. The Google Translate element
    publishes no address and rewrites the page in place, so a /es guess returning English shows
    only that there is no /es."""
    assert LA.ROUTE_WIDGET.search('<script src="cdn.weglot.com/weglot.min.js">')
    assert LA.ROUTE_WIDGET.search('gtranslate_wrapper')
    assert not LA.ROUTE_WIDGET.search('<div id="google_translate_element"></div>')


LABEL_CASES = [('中文版', True), ('中文', True), ('한국어 페이지', True), ('Español', True),
               ('Home', False), ('Read more in Spanish about our services', False)]


@pytest.mark.parametrize('label,want', LABEL_CASES, ids=[c[0] for c in LABEL_CASES])
def test_a_language_name_with_a_suffix_is_still_a_control(label, want):
    """A language name with a suffix, such as 中文版, is still a control; an exact match on 中文
    misses it."""
    assert bool(LA.LANGLABEL.match(label)) is want


def test_the_audit_body_has_no_undefined_names():
    """A name bound only on a branch some sites take fails there and nowhere else, and the
    NameError is recorded as an unreachable site rather than as a crash."""
    import ast, builtins, inspect, textwrap
    tree = ast.parse(textwrap.dedent(inspect.getsource(LA._audit_async)))
    bound, used = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            (bound if isinstance(node.ctx, ast.Store) else used).add(node.id)
        elif isinstance(node, ast.arg):
            bound.add(node.arg)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bound.add(node.name)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            bound.update((a.asname or a.name).split('.')[0] for a in node.names)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            bound.add(node.name)
    unknown = {n for n in used - bound if not hasattr(builtins, n) and not hasattr(LA, n)}
    assert not unknown, f'names used but never bound in _audit_async: {sorted(unknown)}'


def test_the_pages_are_handed_back_only_when_asked_for():
    """Reading a site with a real browser is the expensive part. A caller that wants to derive
    social links or contacts from the same read should not have to fetch it again, but a caller
    that only wants the classification should not receive megabytes of HTML in a JSON line."""
    import inspect
    for fn in (LA.audit, LA.audit_async):
        p = inspect.signature(fn).parameters
        assert 'keep_pages' in p and p['keep_pages'].default is False
    r = LA.Result(url='https://x.org/')
    assert r.pages == {}
    r.pages['https://x.org/'] = '<html>...</html>'
    assert 'pages' not in r.to_dict()
    assert 'pages' in r.to_dict(with_pages=True)


# ---------------------------------------------------------------- guessed vs published locale route
def test_guessed_locale_routes_are_marked():
    """A route invented from TRY_PATHS is a guess; one the page links to is not.

    The difference decides what an English response means: a guessed /es that comes back in
    English under a widget that rewrites the page in place says nothing about the site.
    """
    html = '<html><body><a href="/es/">Espanol</a></body></html>'
    guessed = set()
    urls = LA._routes(html, 'https://x.org/', guessed=guessed)
    assert 'https://x.org/es' in {u.rstrip('/').lower() for u in urls}
    assert 'https://x.org/es' not in guessed          # the page links to it
    assert 'https://x.org/ko' in guessed              # nothing links to this one


def test_a_page_with_no_language_links_guesses_everything():
    guessed = set()
    LA._routes('<html><body><a href="/about">About</a></body></html>', 'https://x.org/',
                 guessed=guessed)
    assert 'https://x.org/es' in guessed


# ---------------------------------------------------------------- langid needs corroboration
def test_aux_language_needs_two_blocks():
    """One block naming a language is langid noise; the reading has to repeat."""
    filler = 'x' * 10
    one = ('The organization serves families across the county and the surrounding region here. '
           + filler + '. ')
    # a block long enough to be classified, repeated so the same language lands twice
    sw = ('Shirika letu linatoa huduma za msaada kwa familia zote katika mkoa wetu na maeneo '
          'yanayozunguka kwa lugha ya Kiswahili kila siku ya wiki bila malipo yoyote kwa wale '
          'wanaohitaji msaada wa haraka. ')
    assert 'Swahili' not in LA._aux_languages(one + sw, covered=set())
    assert 'Swahili' in LA._aux_languages(one + sw + sw, covered=set())


def test_aux_never_overrides_a_covered_language():
    sw = ('Shirika letu linatoa huduma za msaada kwa familia zote katika mkoa wetu na maeneo '
          'yanayozunguka kwa lugha ya Kiswahili kila siku ya wiki bila malipo yoyote kwa wale '
          'wanaohitaji msaada wa haraka. ')
    assert LA._aux_languages(sw + sw, covered={'Swahili'}) == []


def test_bosnian_greeting_is_read():
    """One ordinary sentence of Bosnian is a paragraph.

    The address block below has the shape of a real capture and none of its identifying detail.
    """
    t = ('NBICC bosanski dzemat 4187 North Clearbrook Avenue Ashford IN USA top of page Menu '
         'Donate Log In Esselamu alejkum i dobro dosli na zvanicnu web stranicu dzemata Northside '
         'Bosnian Islamic Community Center Ashford USA Join Us ') * 2
    assert 'Bosnian/Croatian/Serbian' in LA.languages_in(t)


def test_english_boilerplate_stays_english():
    """the guard on every word-list change: an ordinary English page names no language but English

    It guards in both directions: a list that names another language here is too loose, and an
    English list that cannot read this page reads nothing.
    """
    t = ('Welcome home. We provide free services to families in our community every day of the week '
         'and we do not charge anyone for help with housing, food, or legal questions. Contact us '
         'to make an appointment with a caseworker at any of our offices. ') * 3
    assert LA.languages_in(t) == ['English']


# ---------------------------------------------------------------- widget, mirror and archive rules
def test_under_a_widget_an_authored_page_and_an_authored_notice_both_count():
    """A whole page in the language at the organization's own address is a service, even under a
    widget; a notice inside an English page is recorded but does not make the site multilingual
    (rule 3)."""
    page = [LA.Evidence('translated_page', 'https://x.org/legal-assistance-spanish', 'asistencia', 'Spanish',
                        server_html=True)]
    frag = [LA.Evidence('inline_text', 'https://x.org/', 'Declaracion sobre', 'Spanish')]
    assert LA.classification_for(page, 'Weglot') == 'true_multilingual'
    assert LA.classification_for(frag, 'Google Translate') == 'machine_translate'
    assert LA.classification_for(frag * 2, 'Google Translate') == 'machine_translate'


def test_a_locale_mirror_is_counted_at_the_front_door_only():
    """Five languages of one deep page is a platform translating what it was pointed at; five
    front doors is a platform. This pins where the count is taken."""
    front = [LA.Evidence('translated_page', f'https://x.org/{c}', 'texto', l)
             for c, l in (('es', 'Spanish'), ('fr', 'French'), ('pt', 'Portuguese'),
                          ('it', 'Italian'), ('nl', 'Dutch'))]
    deep = [LA.Evidence('translated_page', f'https://x.org/{c}/school/riverbend', 'texto', l)
            for c, l in (('es', 'Spanish'), ('fr', 'French'), ('de', 'German'),
                         ('it', 'Italian'), ('nl', 'Dutch'))]
    assert LA.classification_for(front, '') == 'machine_translate'
    assert LA.classification_for(deep, '') == 'true_multilingual'


def test_five_locale_mirrors_without_a_marker_are_machine_translation():
    """Five locale mirrors are a platform signature and four are not. The rule overrides the
    recorded axes outright, so the threshold is the conservative one."""
    ev = [LA.Evidence('translated_page', 'https://x.org/es', 'Iniciar sesion', 'Spanish'),
          LA.Evidence('translated_page', 'https://x.org/fr', 'Etre implique', 'French'),
          LA.Evidence('translated_page', 'https://x.org/pt', 'Se envolver', 'Portuguese'),
          LA.Evidence('translated_page', 'https://x.org/de', 'Mitmachen', 'German'),
          LA.Evidence('translated_page', 'https://x.org/it', 'Partecipa', 'Italian')]
    assert LA.classification_for(ev, '') == 'machine_translate'
    assert LA.classification_for(ev[:4], '') == 'true_multilingual'     # four is not a platform signature


def test_a_mirror_count_needs_locale_routes():
    """Three languages at ordinary addresses is an organization writing, not a platform mirroring."""
    ev = [LA.Evidence('translated_page', 'https://x.org/nuestros-programas', 'texto', 'Spanish'),
          LA.Evidence('translated_page', 'https://x.org/nos-programmes', 'texte', 'French'),
          LA.Evidence('translated_page', 'https://x.org/nossos-programas', 'texto', 'Portuguese')]
    assert LA.classification_for(ev, '') == 'true_multilingual'


def test_an_archive_page_does_not_carry_the_reading():
    """A paragraph on an archive page (past events) does not make the site multilingual."""
    old = [LA.Evidence('translated_page', 'https://x.org/category/past_events/', 'Weihnachtsfeier', 'German')]
    live = [LA.Evidence('translated_page', 'https://x.org/services/legal/', 'Rechtsberatung', 'German')]
    assert LA.classification_for(old, '') == 'english_only'
    assert LA.classification_for(live, '') == 'true_multilingual'


def test_news_is_not_an_archive():
    """A current announcement often lives at /news/, so the archive path list leaves it out."""
    ev = [LA.Evidence('translated_page', 'https://x.org/news/nueva-clinica', 'texto', 'Spanish')]
    assert LA.classification_for(ev, '') == 'true_multilingual'


def test_a_bare_label_is_not_a_paragraph():
    """"Board Interest Form / Formulario de Interes" is a noun phrase, not a sentence."""
    label = 'Board Interest Form / Formulario de Interes ' * 6
    assert LA.languages_in(label) == []


def test_the_sites_own_links_are_read_before_invented_ones():
    """A fixed page budget spent on guesses is a page of the organization's own not read, so
    published routes and interior links come before invented ones."""
    html = ('<a href="/es/">Espanol</a><a href="/services/immigration">Immigration</a>'
            '<a href="/youth-programs">Youth</a>')
    guessed = set()
    routes = LA._routes(html, 'https://x.org/', deep=True, guessed=guessed)
    published = [u for u in routes if u.rstrip('/').lower() not in guessed]
    interior = LA._interior(html, 'https://x.org/')
    invented = [u for u in routes if u.rstrip('/').lower() in guessed]
    order = published + interior + invented
    assert order.index('https://x.org/es/') < order.index('https://x.org/services/immigration')
    assert order.index('https://x.org/services/immigration') < order.index('https://x.org/korean')
    assert order.index('https://x.org/youth-programs') < order.index('https://x.org/spanish')


def test_a_lunar_date_line_is_not_a_chinese_paragraph():
    """A lunar date printed over an English page is CJK text with nothing a reader can take a
    service from."""
    t = ('7/29/2026 (丙午年[马] 农历二零二六年六月十六 星期三) Create an account Log In Web Mail Home '
         'HVCA Chinese School Chinese Cultural Resources Membership Contact Us ') * 2
    assert 'Chinese' not in LA.languages_in(t)


def test_real_chinese_prose_still_reads_even_with_a_date_in_it():
    t = ('本會成立於一九八二年，為華人移民家庭提供中文學校、法律諮詢轉介與社區服務。'
         '我們每週六上午開課，歡迎新生報名，詳情請洽辦公室。') * 2
    assert 'Chinese' in LA.languages_in(t)


def test_three_advertised_front_doors_settle_it_without_reading_them():
    """The rule counts advertised locale front doors, so the classification does not depend on how many
    of them fit in the page budget."""
    ev = [LA.Evidence('translated_page', 'https://x.org/es', 'Iniciar sesion', 'Spanish')]
    assert LA.classification_for(ev, '') == 'true_multilingual'
    assert LA.classification_for(ev, '', advertised_roots=5) == 'machine_translate'


def test_a_wordpress_category_listing_is_an_archive():
    """A /category/ listing is a listing of old posts and is an archive; a single current post at
    /news/ is still read."""
    cat = [LA.Evidence('translated_page', 'https://x.org/category/members-news/', 'Sommerfest', 'German')]
    news = [LA.Evidence('translated_page', 'https://x.org/news/nueva-clinica', 'texto', 'Spanish')]
    letter = [LA.Evidence('translated_page', 'https://x.org/afab-may-newsletter/', 'INVITATION', 'French')]
    assert LA.classification_for(cat, '') == 'english_only'
    assert LA.classification_for(letter, 'Google Translate') == 'machine_translate'
    assert LA.classification_for(news, '') == 'true_multilingual'


def test_hreflang_is_read_whichever_attribute_comes_first():
    """HTML does not fix attribute order, and /pt is a locale route with or without a trailing
    slash. Asserted on the PUBLISHED set, because /fr and /pt are also in TRY_PATHS and would pass a
    weaker assertion as guesses."""
    html = ('<link rel="alternate" hreflang="es-es" href="https://x.org/es"/>'
            '<link rel="alternate" href="https://x.org/fr" hreflang="fr-fr"/>'
            '<link rel="alternate" href="https://x.org/pt" hreflang="pt-cv"/>'
            '<link rel="alternate" href="https://x.org/en" hreflang="en-us"/>'
            '<link rel="alternate" href="https://x.org/" hreflang="x-default"/>')
    guessed = set()
    routes = LA._routes(html, 'https://x.org/', guessed=guessed)
    published = [u for u in routes if u.rstrip('/').lower() not in guessed]
    assert {u for u in published if LA.LOCALE_ROOT.search(u)} == {
        'https://x.org/es', 'https://x.org/fr', 'https://x.org/pt'}
    assert not any(u.rstrip('/').endswith('/en') for u in published)


def test_a_locale_code_can_end_the_path():
    guessed = set()
    got = LA._routes('<a href="https://x.org/pt">PT</a>', 'https://x.org/', guessed=guessed)
    assert 'https://x.org/pt' in got and 'https://x.org/pt' not in guessed


LOCALE_SHAPES = [
    ('https://x.org/es', True), ('https://x.org/es/', True), ('https://x.org/sw/', True),
    ('https://x.org/zh-hans/', True), ('https://x.org/fil/', True), ('https://es.x.org/', True),
    ('https://x.org/?lang=es', True),
    # a widget serving a deep page under its locale prefix is still the widget's output, so this
    # one IS a locale route; only rule 17's front-door count uses the narrower LOCALE_ROOT
    ('https://x.org/es/school/ai-hwa', True),
    ('https://x.org/services/', False),
    # three letters and not a language: reading /web/ as a locale route would discount the site's
    # own pages beneath it
    ('https://x.org/web/', False), ('https://x.org/web/oktatas/hungarian-classes', False),
    ('https://x.org/api/v2/', False), ('https://x.org/wp/', False),
    ('https://x.org/legal-assistance-spanish', False), ('https://x.org/', False),
]


@pytest.mark.parametrize('url,want', LOCALE_SHAPES, ids=[u for u, _ in LOCALE_SHAPES])
def test_a_bare_short_first_segment_is_a_locale_route(url, want):
    """A widget serves whatever it was configured for, so any bare short first segment is a locale
    route, not only the codes of an enumerated list."""
    assert bool(LA.LOCALE_ROUTE.search(url)) is want


def test_a_national_affiliate_at_a_locale_path_is_not_this_site_multilingual():
    """National affiliates at /de, /se and /kr are front doors too; missing codes would let other
    organizations' pages make the site multilingual."""
    ev = [LA.Evidence('translated_page', f'https://x.org/{c}', 'text', l)
          for c, l in (('de', 'German'), ('se', 'Swedish'), ('kr', 'Korean'),
                       ('it', 'Italian'), ('nl', 'Dutch'))]
    assert all(LA.LOCALE_ROOT.search(e.url) for e in ev)
    assert LA.classification_for(ev, '') == 'machine_translate'


def test_a_language_needs_its_own_script():
    """langid can answer Urdu for an English navigation bar in capitals. Urdu is written in Arabic
    script; text with none of it cannot be Urdu, whatever a classifier says."""
    nav = ('HOME ABOUT ABOUT NEWS STAFF BOARD OF DIRECTORS JOURNEY OF HOPE AWARD WORK WITH US '
           'HISTORY ANNUAL REPORTS CONTACT DONATE VOLUNTEER ') * 4
    assert 'Urdu' not in LA.languages_in(nav)
    assert LA._script_allows('Urdu', 'یہ اردو میں ایک جملہ ہے') is True
    assert LA._script_allows('Urdu', 'this is english') is False
    assert LA._script_allows('Spanish', 'esto es espanol') is True     # no script requirement


def test_interior_falls_back_when_no_link_matches_a_keyword():
    """A site's Spanish may be at a path no keyword list has, such as /mirador; a filter that
    matches nothing must not leave the crawl with no interior pages."""
    html = ('<a href="/mirador">Mirador</a><a href="/colmena">Colmena</a>'
            '<a href="/almendra">Almendra</a>')
    got = LA._interior(html, 'https://x.org/')
    assert 'https://x.org/mirador' in got
    # and the keyword filter still leads when it does match
    html2 = html + '<a href="/services/immigration">Immigration Services</a>'
    assert LA._interior(html2, 'https://x.org/')[0] == 'https://x.org/services/immigration'


def test_the_keyword_free_fallback_stays_shallow():
    deep = '<a href="/a/b/c/d/e">Deep</a><a href="/about-x">Shallow</a>'
    got = LA._interior(deep, 'https://x.org/')
    assert 'https://x.org/a/b/c/d/e' not in got


# ---------------------------------------------------------------- refusals, widgets and interior links
# Each case pins a CLASS of defect: no site name, domain or path appears in any of the rules.
import re as _re

FOUR_OH_THREE = ('Server Error 403 Forbidden You do not have permission to access this document. '
                 "That's what you can do Reload Page Back to Previous Page Home Page")


REFUSAL_CASES = [
    ('a bare 403 body', FOUR_OH_THREE, True),
    ('a 500 page', 'Server Error. Please try again later.', True),
    ('a permission refusal', 'You do not have permission to view this directory or page.', True),
    ('an authorization refusal', 'Not authorized. An API key is required.', True),
    ('a blocked request', 'Request blocked. Your request was identified as automated traffic.', True),
    ('a throttle', 'Rate limited: too many requests from this address.', True),
    ('an ordinary page mentioning permission',
     'We provide free legal help to immigrant families. You do not need permission to attend our '
     'weekly English classes, and every service is open to everyone in the community.', False),
]


@pytest.mark.parametrize('name,text,want', REFUSAL_CASES, ids=[c[0] for c in REFUSAL_CASES])
def test_a_refusal_is_not_an_english_page(name, text, want):
    """A server saying no is a site that was not read, which is unreachable and never english_only."""
    assert bool(LA.WALL_RX.search(text)) is want


def test_the_google_translate_loader_is_still_the_google_widget():
    """The element's own markers only exist after its script has run, and a consent gate means it
    never does. The loader that installs it is in the page either way, and rule 14 says a
    widget that never appears is still a widget."""
    consent_gated = ('<script>function googleTranslateElementInit2(){}</script>'
                     '<script src="https://translate.google.com/translate_a/element.js'
                     '?cb=googleTranslateElementInit2"></script>')
    assert 'goog-te' not in consent_gated and 'google_translate_element' not in consent_gated
    named = [nm for nm, pat in LA.MT_NAME if _re.search(pat, consent_gated, _re.I)]
    assert named[:1] == ['Google Translate']


def test_an_ordinary_translate_link_is_not_an_installed_widget():
    """A hyperlink offering Google Translate is not a widget in the page. The proxy marker
    translate.goog must not match as a substring of translate.google.com, or MT_RX and MT_NAME
    disagree about the same page."""
    link = '<a href="https://translate.google.com/?sl=en&tl=es">Translate this page</a>'
    assert not LA.MT_RX.search(link)
    assert not [nm for nm, pat in LA.MT_NAME if _re.search(pat, link, _re.I)]
    assert LA.MT_RX.search('<a href="https://x-org.translate.goog/services">es</a>')


def test_a_classification_does_not_ship_the_languages_it_rejected():
    """Languages the classification rejected are not shipped: a machine_translate row listing the mirrors'
    languages would claim what its classification denies."""
    ev = [LA.Evidence('translated_page', 'https://x.org/de', 'text', 'German'),
          LA.Evidence('translated_page', 'https://x.org/se', 'text', 'Swedish'),
          LA.Evidence('translated_page', 'https://x.org/kr', 'text', 'Korean'),
          LA.Evidence('translated_page', 'https://x.org/it', 'text', 'Italian'),
          LA.Evidence('translated_page', 'https://x.org/nl', 'text', 'Dutch')]
    assert LA.classification_for(ev, '') == 'machine_translate'
    # the no-widget branch counts them, so they are the classification's own languages
    assert [e.language for e in LA.counted_evidence(ev, '')] == [
        'German', 'Swedish', 'Korean', 'Italian', 'Dutch']
    # under a widget the same three are the widget's own output and are rejected, so none is shipped
    assert LA.counted_evidence(ev, 'Google Translate') == []
    # an unnamed language is not shippable either, for the same reason rule 12 exists
    assert LA.counted_evidence([LA.Evidence('inline_text', 'https://x.org/', 'q', '')], '') == []


def test_counted_evidence_is_what_the_classification_used():
    """The helper and the rule cannot disagree, because the rule is written on the helper."""
    archived = LA.Evidence('translated_page', 'https://x.org/category/past_events/', 'q', 'German')
    live = LA.Evidence('translated_page', 'https://x.org/services/legal/', 'q', 'German')
    assert LA.counted_evidence([archived], '') == []
    assert LA.counted_evidence([archived, live], '') == [live]


def test_an_interior_page_carries_sixteen_links_not_eight():
    """The site-wide nav comes first in every page's HTML, so a cap of eight would return the same
    nav links from every page and no second hop."""
    html = ''.join(f'<a href="/services/{i}">Service {i}</a>' for i in range(30))
    got = LA._interior(html, 'https://x.org/')
    assert len(got) == 16
    assert 'https://x.org/services/11' in got


def test_a_link_written_in_the_language_is_read_first():
    """PAGE_KW is an English vocabulary, so the link most likely to lead to non-English content is
    exactly the one it drops. Promotion is on a LETTER outside ASCII, not on another word list."""
    html = (''.join(f'<a href="/about-{i}">About {i}</a>' for i in range(20))
            + '<a href="/servicios-de-inmigracion-y-ciudadania">'
              'Servicios Legales de Inmigraci&oacute;n</a>')
    got = LA._interior(html, 'https://x.org/')
    assert got[0] == 'https://x.org/servicios-de-inmigracion-y-ciudadania'
    # a curly apostrophe and an en-dash are punctuation and promote nothing
    quiet = '<a href="/about-us">Who we are – our team’s story</a>'
    assert LA._interior(quiet, 'https://x.org/') == ['https://x.org/about-us']


def test_a_hash_router_site_has_interior_pages_after_all():
    """Every internal link on a single-page site is a fragment; dropping them spends the whole
    budget on guessed paths that 404."""
    html = ('<a href="#quienes-somos">Quienes somos</a><a href="#visitanos">Visitanos</a>'
            '<a href="#dar">Dar</a><a href="#english">English</a><a href="#top">Top</a>'
            '<a href="#quienes-somos">Quienes somos</a>')
    assert LA._interior(html, 'https://x.org/') == [
        'https://x.org/#quienes-somos', 'https://x.org/#visitanos',
        'https://x.org/#dar', 'https://x.org/#english']
    # a site with real interior links does not fall back to its fragments
    assert LA._interior(html + '<a href="/services">Services</a>',
                        'https://x.org/') == ['https://x.org/services']


def test_a_guessed_locale_route_follows_the_path_the_site_was_audited_at():
    """An organization audited at a subpath is not at the domain root, so guesses are made under
    the subpath as well as the root."""
    got = LA._routes('<a href="/about">About</a>', 'https://x.org/someorg-erie/')
    assert 'https://x.org/someorg-erie/es' in got
    assert 'https://x.org/es' in got          # the root guesses are kept as well
    # a site audited at the root gets root guesses only
    assert all(u.count('/') == 3 for u in LA._routes('<a href="/about">About</a>', 'https://x.org/'))


def test_a_guess_cannot_walk_into_a_strangers_site_on_a_shared_host():
    """sites.google.com hosts every Google Site, so a host-only test would aim one organization's
    guess at another's site. _same_site knows a builder host by its path."""
    base = 'https://sites.google.com/view/someorg/home'
    got = LA._routes('<a href="/view/someorg/about">About</a>', base)
    assert 'https://sites.google.com/es' not in got
    assert 'https://sites.google.com/view/someorg/home/es' in got


def test_language_coverage_at_known_ratios():
    """Script-aware on purpose. A Latin-script language is measured on the windows around its
    function words and a script on the share of characters, so the two are not one number, and a
    single measure would downgrade real pages in one direction or the other."""
    es = ('Nuestros servicios para la comunidad son gratuitos. Ofrecemos informacion y recursos '
          'para las familias que necesitan ayuda con este proceso, y todos pueden hacer una cita. ')
    en = ('Our office provides free legal help to immigrant families across the county every day of '
          'the week. Call us to make an appointment with a caseworker today. ')
    zh = 'ACSC致力于通过评估导航和协助亚裔老年社区成员的社交需求，为他们提供全面的支持服务。'
    assert LA.language_coverage(es * 3, 'Spanish') > 0.9
    assert LA.language_coverage(en * 9 + es, 'Spanish') < 0.35
    assert LA.language_coverage(zh, 'Chinese') > 0.7
    assert LA.language_coverage(en * 5 + zh, 'Chinese') < 0.2
    assert 0.0 <= LA.language_coverage(en, 'Spanish') <= 1.0
    # a language with neither a word list nor a range here cannot be measured, and a coverage that
    # cannot be measured must never quietly downgrade a page
    assert LA.language_coverage(en, 'Chin') is None
    assert LA.language_coverage('', 'Spanish') is None


def test_a_low_coverage_interior_finding_is_a_notice_and_a_high_one_is_a_page():
    """A single notice inside an otherwise English page is a notice wherever the page sits; the
    coverage cut tells a notice from a page."""
    frag = [LA.Evidence('inline_text', 'https://x.org/services/immigration/', 'aviso', 'Spanish')]
    page = [LA.Evidence('translated_page', 'https://x.org/legal-assistance-spanish', 'asis', 'Spanish',
                        server_html=True)]
    assert LA.sufficiency_of(frag[0]) == LA.SUFF_NOTICE
    assert LA.sufficiency_of(page[0]) == LA.SUFF_PAGE
    # rule 3: only the page rung counts
    assert LA.classification_for(frag, 'Google Translate') == 'machine_translate'
    assert LA.classification_for(frag * 2, 'Google Translate') == 'machine_translate'
    assert LA.classification_for(page, 'Google Translate') == 'true_multilingual'
    # with no widget in the page a notice is still a notice: recorded (C3), not counted
    assert LA.classification_for(frag, '') == 'english_only'


def test_a_dated_post_address_is_told_from_a_page():
    """A sitemap of a site with a blog is mostly posts, and a post is not what this is looking for."""
    assert LA.DATED_POST.search('https://x.org/2019/07/our-summer-picnic/')
    assert LA.DATED_POST.search('https://x.org/blog/2026/12')
    assert not LA.DATED_POST.search('https://x.org/services/immigration/')
    assert not LA.DATED_POST.search('https://x.org/2019-annual-report')


# ---------------------------------------------------------------- widening what is read
# Every widening below comes with the narrowing that keeps it from firing on a site that is
# correctly english_only, and each case pins the CLASS of defect.

# ---- the non-English half of a bilingual site, outside an English keyword list
def test_the_shallow_links_are_added_to_the_keyword_ones_not_swapped_for_them():
    """A bilingual site links its own half in its own language, at a path the builder invented.

    A link like <a href="/blank-1">关于</a> matches an English keyword list on neither half, so
    non-keyword links are read alongside keyword ones, not only when no keyword matched.
    """
    html = ('<a href="/about">About</a><a href="/services">Services</a><a href="/news">News</a>'
            '<a href="/contact">Contact</a><a href="/staff">Staff</a>'
            '<a href="/blank-1">关于</a><a href="/blank-2">Gallery</a>')
    got = LA._interior(html, 'https://x.org/')
    assert 'https://x.org/blank-1' in got, 'the non-keyword link is dropped when keywords matched'
    assert 'https://x.org/blank-2' in got
    assert got[0] == 'https://x.org/blank-1'      # the non-ASCII label still leads
    assert 'https://x.org/services' in got        # and the keyword pages are still read


# ---- the site root when the entry URL has a path
def test_a_site_recorded_at_a_path_still_has_its_front_door_read():
    """A site recorded at <host>/us/about/<name>/ has its root read too; "/" matches no keyword,
    so nothing else queues it."""
    assert LA._site_root('https://x.org/us/about/someorg/') == 'https://x.org/'
    assert LA._site_root('https://x.org/') == ''            # already the front door
    assert LA._site_root('https://x.org') == ''
    # on a shared host the front door belongs to the platform, not to this organization
    assert LA._site_root('https://sites.google.com/view/someorg/home') == ''


# ---- a locale mirror on a SUBDOMAIN
def test_a_locale_mirror_on_a_subdomain_is_probed():
    """A Spanish site at es.<host> may be declared in no hreflang, and TRY_PATHS only asks for
    <host>/es."""
    got = LA._subdomain_probes('https://www.example.org/')
    assert 'https://es.example.org/' in got and 'https://ko.example.org/' in got
    assert len(got) == len(LA.SUBDOMAIN_LOCALES)
    assert all(u.startswith('https://') and u.endswith('/') for u in got)
    assert LA._subdomain_probes('https://es.example.org/') == []       # already on the mirror
    # a builder host's subdomains belong to other organizations
    assert LA._subdomain_probes('https://sites.google.com/view/someorg/home') == []
    # these are guesses and not routes the SITE published, so _routes must not return them
    assert not any('es.x.org' in u for u in LA._routes('<a href="/about">A</a>', 'https://x.org/'))


# ---- a language name inside a short label
LANGLABEL_RELAXED = [
    ('En Español', True),                 # the label on a link to a whole Spanish site
    ('View in Korean', True),
    ('Español', True),
    ('Read more in Spanish about our services', False),      # a sentence, not a switcher
    ('Español para familias inmigrantes', False),
    ('Home', False),
]


@pytest.mark.parametrize('label,want', LANGLABEL_RELAXED, ids=[c[0][:18] for c in LANGLABEL_RELAXED])
def test_a_language_name_inside_a_short_label_is_a_control(label, want):
    """A language name inside a short label such as `En Español` is a control. The length cap
    keeps a sentence mentioning Spanish from being read as a switcher."""
    assert bool(LA.LANGLABEL.match(label)) is want
    assert len('Read more in Spanish about our services') > LA.LANGLABEL_MAX


# ---- the CJK run threshold
CJK_RUN_CASES = [
    # rule 9: a line with a verb in it is a paragraph, here twenty-one characters
    ('a Japanese question with a verb', '日本と各国はどのような対策を取っているのか？', True),
    # the counter-example: a navigation row or an organization name in a header is shorter
    ('a Chinese navigation row', '社区服务 志愿者 捐赠 联系我们 关于我们', False),
]


@pytest.mark.parametrize('name,text,want', CJK_RUN_CASES, ids=[c[0] for c in CJK_RUN_CASES])
def test_the_cjk_paragraph_threshold_sits_between_a_sentence_and_a_nav_row(name, text, want):
    assert bool(LA.languages_in(text)) is want
    assert LA.SCRIPT_RUN['Japanese'] == LA.SCRIPT_RUN['Chinese'] == 18


def test_a_middle_dot_does_not_break_a_cjk_phrase():
    """日本語上級者・ネイティブ向け交流会 is one phrase, so the middle dot is a separator inside a run
    and does not split it into runs of 6 and 10."""
    kanji = r'[぀-ヿ一-鿿]'
    assert LA._longest_run('日本語上級者・ネイティブ向け交流会', kanji) >= 16
    assert '・' in LA.SCRIPT_SEP and '（' in LA.SCRIPT_SEP and '）' in LA.SCRIPT_SEP


# ---- a locale query parameter
def test_a_locale_in_the_query_string_is_a_route():
    """A locale query parameter is collected as a route, as LOCALE_ROUTE already recognizes it.
    Large institutional sites on Salesforce and ServiceNow route their languages this way."""
    html = ('<a href="/portal?language=es_MX">Apply</a>'
            '<a href="/help?foo=1&amp;locale=vi">Get help</a>'
            '<a href="/portal?language=en_US">Apply</a>'
            '<a href="/plain">Plain</a>')
    guessed = set()
    got = LA._routes(html, 'https://x.org/', guessed=guessed)
    assert 'https://x.org/portal?language=es_MX' in got
    assert 'https://x.org/help?foo=1&locale=vi' in got     # &amp; is the same character to a reader
    assert not any('en_US' in u for u in got)              # English is not another language
    assert 'https://x.org/portal?language=es_mx' not in guessed  # the page links it; it is no guess


# ---- link ranking before truncation
def test_the_best_sixteen_links_are_read_and_not_the_first_sixteen():
    """Links are ranked before truncation: truncating in document order works on a small site and
    cuts a Language Services page far down a large one."""
    html = (''.join('<a href="/about-%d">About %d</a>' % (i, i) for i in range(40))
            + '<a href="/ogm/services/statewide-language-access">Language Services</a>')
    got = LA._interior(html, 'https://x.org/')
    assert got[0] == 'https://x.org/ogm/services/statewide-language-access'
    assert len(got) == LA.INTERIOR_LIMIT
    # document order is the tiebreak among equal links
    plain = ''.join('<a href="/about-%d">About %d</a>' % (i, i) for i in range(20))
    assert LA._interior(plain, 'https://x.org/') == ['https://x.org/about-%d' % i for i in range(16)]


LINK_SCORE_ORDER = [
    ('a language name in the label', '<a href="/p1">Español</a>', 'https://x.org/p1'),
    ('a locale route', '<a href="/p2?lang=vi">Apply</a>', 'https://x.org/p2?lang=vi'),
    ('language-access vocabulary', '<a href="/p3">Interpretation</a>', 'https://x.org/p3'),
    ('a non-ASCII label', '<a href="/p4">Información</a>', 'https://x.org/p4'),
]


@pytest.mark.parametrize('name,link,want', LINK_SCORE_ORDER, ids=[c[0] for c in LINK_SCORE_ORDER])
def test_a_named_link_outranks_an_earlier_generic_one(name, link, want):
    """Every rank above the keyword one has to beat a keyword link that came first in the page."""
    html = ''.join('<a href="/about-%d">About %d</a>' % (i, i) for i in range(20)) + link
    assert LA._interior(html, 'https://x.org/')[0] == want


def _non_english(text, **kw):
    """`languages_in` with English dropped, for the cases that are about a different language.

    A fixture's English scaffolding names English too. Tests about English itself, or about a page
    naming NOTHING, assert on `languages_in` directly.
    """
    return [n for n in LA.languages_in(text, **kw) if n != 'English']


# ---- rule 8, a name is not content
# An invented organization name: a Cyrillic run of 45 characters with no Cyrillic function word,
# and the one-letter preposition `у` inside it.
UKR_NAME = 'Український Громадський Освітній Центр у Гринвіллі'


def test_an_organizations_own_name_is_not_evidence_of_a_language():
    """A 45-character Cyrillic name under an English "About Us" clears the 40-character
    threshold, and no character count can tell a name from prose, so raising the threshold is not
    the fix."""
    page = ('About Us ' + UKR_NAME + ' Our mission is to serve the community with classes and '
            'events every week of the year.')
    # The name has no Cyrillic function word, so the script-word gate declines it on its own;
    # without the gate it reads as Ukrainian.
    assert _non_english(page, script_words=False) == ['Ukrainian']
    assert _non_english(page) == []
    assert _non_english(page, exclude=[UKR_NAME]) == []
    # the same name, read off the page's own markup rather than handed in
    html = ('<html><head><title>Home | ' + UKR_NAME + '</title>'
            '<meta property="og:site_name" content="' + UKR_NAME + '"></head>'
            '<body><h1>About Us</h1><img class="logo" alt="' + UKR_NAME + '" src="l.png">'
            '</body></html>')
    assert UKR_NAME in LA._site_names(html)
    assert _non_english(page, exclude=LA._site_names(html)) == []


def test_excluding_the_name_does_not_take_the_writing_with_it():
    """A page with the name AND a paragraph is still a page in the language."""
    prose = (UKR_NAME + ' Наш центр пропонує курси української мови для дітей та дорослих '
             'щосуботи вранці, і всі заняття безкоштовні для родин громади.')
    assert LA.languages_in(prose, exclude=[UKR_NAME]) == ['Ukrainian']


def test_a_name_buried_in_a_sentence_is_not_the_whole_sentence():
    """A run is a name only when the name is most of it; a whole sentence containing the
    organization's name is still a sentence in its language."""
    names = [LA._name_key('Casa de Colibri Azul')]
    assert LA._is_name('Casa de Colibri Azul', names) is True            # the name itself
    assert LA._is_name('Casa de Colibri Azul, Inc.', names) is True      # the name plus a small affix
    sentence = 'Casa de Colibri Azul ofrece servicios de salud y ayuda legal para las familias de aqui'
    assert LA._is_name(sentence, names) is False                      # the name plus a whole sentence


def test_the_sector_caveat_fires_only_on_a_government_true_multilingual():
    """The government caveat comes from the sector a caller stamped and never reclassifies. It
    reads a Result or the dict `to_dict` returns."""
    gov_tm = LA.Result(url='https://x.gov/', classification='true_multilingual', sector='government')
    assert LA.sector_caveat(gov_tm)
    assert LA.sector_caveat(gov_tm.to_dict()) == LA.sector_caveat(gov_tm)
    assert LA.sector_caveat(
        LA.Result(url='https://x.gov/', classification='english_only', sector='government')) == ''
    assert LA.sector_caveat(
        LA.Result(url='https://x.org/', classification='true_multilingual', sector='nonprofit')) == ''
    assert LA.sector_caveat(
        LA.Result(url='https://x.org/', classification='true_multilingual')) == '', 'no sector, no caveat'
    # the government label a caller actually writes: variants of "government" and the census frame's
    # own level names (counties, places, state), not just the exact string
    for lab in ('Government', 'local government', 'Federal', 'counties', 'places', 'State', 'city'):
        assert LA.sector_caveat(
            LA.Result(url='https://x.gov/', classification='true_multilingual', sector=lab)), lab


def test_the_result_repr_is_concise_and_does_not_flood_a_notebook():
    """The repr names the four fields a reader wants and leaves out `pages` (whole documents); the
    record itself, `to_dict()`, is untouched."""
    r = LA.Result(url='https://x.org/land', requested_url='https://x.org',
                  classification='true_multilingual', languages=['English', 'Spanish'],
                  evidence=[{}, {}, {}], pages_read=7,
                  pages={'https://x.org/': '<html>' + 'x' * 100000 + '</html>'})
    text = repr(r)
    assert text == ("Result('https://x.org' classification=true_multilingual "
                    "languages=[English, Spanish] evidence=3 pages_read=7)")
    assert 'html' not in text and len(text) < 200, 'the whole page leaked into the repr'
    assert 'pages' in r.to_dict(with_pages=True), 'the full record is unchanged'


def test_a_zero_width_joiner_inside_an_autonym_still_resolves():
    """'Espa‍nol' renders exactly as 'Espanol'. Format-category characters are stripped from
    LABELS before the comparison; page text keeps them, where SCRIPT_SEP has its own rule."""
    assert LA._langlabel('Espa‍nol') is not None
    assert LA._lookup_language(LA.LANG_TOKEN, 'espa‍nol') == 'Spanish'
    assert LA._lookup_language(LA.LANG_TOKEN, 'espanol') == 'Spanish', 'the plain form still works'


def test_a_three_letter_iso_declaration_is_a_declaration():
    """lang="spa" is a valid, conforming declaration. The 639-2/3 table is for `_declares` only,
    never the crawl, because `may` is Malay and `ben` is Bengali and every date archive would become
    a locale link."""
    assert LA._declares(['spa'], 'Spanish')
    assert LA._declares(['vie'], 'Vietnamese')
    assert LA._declares(['kor'], 'Korean')
    assert LA._declares(['zho-Hans'], 'Chinese'), 'a region subtag does not defeat it'
    assert not LA._declares(['spa'], 'Korean')
    assert 'may' not in LA.LANG_CODE and 'ben' not in LA.LANG_CODE, (
        'three-letter codes must stay out of the crawl-facing vocabulary')


def test_the_quote_comes_from_the_window_that_fired():
    """A page can have one stray Spanish word in its header and its qualifying passage thousands of
    characters later; the quote shows the passage."""
    stray = 'Our services para the county. '                      # one Spanish word, no window
    filler = 'The center offers classes and legal help to families every week. ' * 40
    passage = ('Ofrecemos clases de ingles para las familias de la comunidad y toda la ayuda es '
               'gratuita para cada persona.')
    q = LA._quote(stray + filler + passage, 'Spanish')
    assert 'Ofrecemos' in q or 'familias de la comunidad' in q, q
    assert 'Our services' not in q


# Do not filter names by dropping Title-cased function words: that erases true readings on the
# Title-Case bilingual content organization sites use.


def test_languages_in_is_unchanged_for_a_caller_that_passes_no_names():
    """The default has to be the reading every stored row was taken with."""
    for _n, text, want in LANGUAGE_CASES:
        assert LA.languages_in(text) == LA.languages_in(text, exclude=()) == want


def test_a_two_letter_name_cannot_silence_a_page():
    """A short key is inside every run on the page, so anything shorter than NAME_KEY_MIN is not
    a name this can test against."""
    es = ('Nuestros servicios para la comunidad son gratuitos. Ofrecemos informacion y recursos '
          'para las familias que necesitan ayuda con este proceso.')
    assert LA.languages_in(es, exclude=['a', 'de', '.']) == ['Spanish']


# ---- a navigation column repeated across pages
UKR_NAV = 'Про нас Фестиваль Особливості Стати Спонсором Спонсори Паркінг Програма Контакти'


def test_a_navigation_column_repeated_across_pages_is_not_prose():
    """`_longest_run` joins whitespace-separated menu labels into one run, so a single-language nav
    bar reads as one long run."""
    # The script-word gate does NOT catch this one: the label row contains a Cyrillic function word.
    # Cross-page repetition identifies it, so both guards are needed.
    assert LA.languages_in(UKR_NAV) == ['Ukrainian']       # what one page on its own still says
    pages = [UKR_NAV + '\nWelcome to page %d of our festival, with the schedule and directions.' % i
             for i in range(4)]
    boiler = LA._boilerplate(pages)
    assert UKR_NAV in boiler
    assert _non_english(LA._drop_boilerplate(pages[0], boiler)) == []
    assert 'Welcome to page 0' in LA._drop_boilerplate(pages[0], boiler)


def test_boilerplate_needs_three_pages_before_it_can_be_measured():
    """A one-page or two-page audit has nothing to compare, so it is left unchanged."""
    pages = [UKR_NAV + '\nPage %d' % i for i in range(4)]
    assert LA._boilerplate(pages[:1]) == set()
    assert LA._boilerplate(pages[:2]) == set()
    assert LA._boilerplate(pages[:3])
    assert LA.BOILERPLATE_MIN_PAGES == 3


def test_a_segment_on_half_the_pages_is_not_boilerplate_yet():
    """More than half, so a paragraph two of four pages happen to share is still the site's own."""
    shared = 'Ofrecemos servicios legales gratuitos para las familias de nuestra comunidad.'
    pages = [shared + '\nOne', shared + '\nTwo', 'Three\nalone', 'Four\nalone']
    assert shared not in LA._boilerplate(pages)
    assert LA._drop_boilerplate(pages[0], LA._boilerplate(pages)).startswith('Ofrecemos')


def test_dropping_no_boilerplate_leaves_the_text_the_audit_always_read():
    raw = 'One line\n  Another  line \n\nThird'
    assert LA._drop_boilerplate(raw, set()) == ' '.join(raw.split())


# ---- a platform's own content is not the organization's
PLATFORM_SITE_CASES = [
    ('the platform own help page', 'https://e-clubhouse.org/faq.php', False),
    ('another page of the same club', 'https://e-clubhouse.org/sites/someclub_ga/contact.php', True),
    ('another club on the platform', 'https://e-clubhouse.org/sites/somewhere_else/', False),
]


@pytest.mark.parametrize('name,url,want', PLATFORM_SITE_CASES,
                         ids=[c[0] for c in PLATFORM_SITE_CASES])
def test_a_club_platforms_own_pages_are_not_the_clubs(name, url, want):
    """The platform serves clubs at /sites/<club> and its own pages at the root, and the root's
    content belongs to the platform, not to the club whose address was audited."""
    assert LA._same_site('https://e-clubhouse.org/sites/someclub_ga/', url) is want


PARENT_HOST_CASES = [
    # a portal hosting several organizations at several subdomains
    ('the state portal a county sits on', 'https://examplecounty.nebraska.gov/',
     'https://www.nebraska.gov/agencies/', False),
    ('the county own interior page', 'https://examplecounty.nebraska.gov/',
     'https://examplecounty.nebraska.gov/departments/', True),
    ('a state agency listing from another county', 'https://othercounty.wv.gov/',
     'https://www.wv.gov/policies', False),
    ('a site builder own pages', 'https://someorg.wordpress.com/',
     'https://wordpress.com/abuse/es', False),
    # an organization's own domain, which is the branch's reason for existing. The three hosts
    # below stand for a foundation, a county and a university whose parents are not in
    # SUFFIX_HOST, so each reads its own parent as its own site.
    ('the organization own parent domain', 'https://power.parentorg.example/',
     'https://parentorg.example/en/about', True),
    ('a Spanish mirror reaching its own site', 'https://es.countyseat.example/',
     'https://countyseat.example/', True),
    ('a university a centre belongs to', 'https://centre.university.example/',
     'https://www.university.example/events/', True),
    ('www is not a subdomain', 'https://www.example.org/', 'https://example.org/', True),
    ('a child of the site', 'https://example.org/', 'https://es.example.org/', True),
]


@pytest.mark.parametrize('name,base,url,want', PARENT_HOST_CASES,
                         ids=[c[0] for c in PARENT_HOST_CASES])
def test_a_portal_a_subdomain_hangs_off_is_not_the_site(name, base, url, want):
    """`_same_site` reads the parent of a subdomain as the same site, which is right on an
    organization's own domain and wrong on a host serving many organizations. SUFFIX_HOST holds
    parents that host three or more organizations at three or more subdomain labels."""
    assert LA._same_site(base, url) is want


# An explicit port in the host tests. SUFFIX_HOST, SHARED_HOST and SOCIAL_HOST hold bare hosts, so
# a netloc with a port must not slip past them.
#
# Both directions are here. A port the scheme already means is dropped, so a guard written for a
# host matches every way of writing that host. A port the scheme does not mean is KEPT, because two
# services on two ports of one host are not one site.
PORT_CASES = [
    # the portal pair, in the four ways the two addresses can include the port
    ('the portal with the port on both', 'https://examplecounty.nebraska.gov:443/',
     'https://www.nebraska.gov:443/agencies/', False),
    ('the portal with the port on the link', 'https://examplecounty.nebraska.gov/',
     'https://www.nebraska.gov:443/agencies/', False),
    ('the portal with the port on the base', 'https://examplecounty.nebraska.gov:443/',
     'https://www.nebraska.gov/agencies/', False),
    ('the portal with no port at all', 'https://examplecounty.nebraska.gov/',
     'https://www.nebraska.gov/agencies/', False),
    # a default port is the same address written twice, so the site still reads its own pages
    ('the site itself under an explicit 443', 'https://example.org:443/',
     'https://example.org:443/about', True),
    ('an explicit 443 against a bare address', 'https://example.org:443/',
     'https://example.org/about', True),
    ('an explicit 80 on http', 'http://example.org:80/', 'http://example.org/about', True),
    ('a subdomain reaching its own parent under a port', 'https://blog.example.org:443/',
     'https://example.org:443/about', True),
    ('http and https of one host', 'https://example.org:443/', 'http://example.org:80/about', True),
    # a port the scheme does not mean is a different service
    ('a nonstandard port is not the same site', 'https://example.org:8080/',
     'https://example.org/about', False),
    ('a nonstandard port against itself', 'https://example.org:8080/',
     'https://example.org:8080/about', True),
    ('443 on http is not http default', 'http://example.org:443/', 'http://example.org/about',
     False),
    ('80 on https is not https default', 'https://example.org:80/', 'https://example.org/about',
     False),
    # the shared-host branch, which searches inside the host
    ('one builder site is not another under a port', 'https://sites.google.com:443/view/org/',
     'https://sites.google.com:443/view/other/', False),
    ('a builder site reaching its own pages under a port', 'https://sites.google.com:443/view/org/',
     'https://sites.google.com:443/view/org/about', True),
]


@pytest.mark.parametrize('name,base,url,want', PORT_CASES, ids=[c[0] for c in PORT_CASES])
def test_an_explicit_port_does_not_defeat_the_host_tests(name, base, url, want):
    assert LA._same_site(base, url) is want


def test_a_social_page_is_a_social_page_with_the_port_written_in():
    """SOCIAL_HOST is anchored at both ends and holds bare hosts, so the port is removed before
    the match; otherwise rule 1 would read a platform page as the organization's website."""
    for netloc in ('www.facebook.com', 'www.facebook.com:443', 'instagram.com:443'):
        assert LA.SOCIAL_HOST.match(
            LA._bare_host(LA.urlsplit('https://%s/someorg' % netloc))), netloc
    assert not LA.SOCIAL_HOST.match(
        LA._bare_host(LA.urlsplit('https://www.facebook.com:8443/someorg'))), (
        'a nonstandard port is a different service and the anchored host test should not reach it')


def test_the_default_port_table_holds_only_what_the_scheme_means():
    assert LA.DEFAULT_PORT == {'http': '80', 'https': '443'}


def test_the_suffix_hosts_are_parents_and_not_whole_sites():
    """Every entry is a host a site can hang OFF, so none may swallow a site sitting at it.

    The set applies to the linked host in the parent branch alone, so a site audited at one of
    these addresses (a state portal when the state is the unit) still reads its own pages.
    """
    assert LA._same_site('https://www.nebraska.gov/', 'https://www.nebraska.gov/agencies/') is True
    assert LA._same_site('https://www.nebraska.gov/',
                         'https://examplecounty.nebraska.gov/') is True
    assert all('.' in h and not h.startswith('.') for h in LA.SUFFIX_HOST)


def test_a_guess_cannot_walk_onto_a_club_platforms_root():
    got = LA._routes('<a href="/sites/someclub_ga/about.php">About</a>',
                     'https://e-clubhouse.org/sites/someclub_ga/')
    assert 'https://e-clubhouse.org/es' not in got
    assert 'https://e-clubhouse.org/sites/someclub_ga/es' in got


# ---- a third-party directory profile is not the organization's website
DIRECTORY_CASES = [
    ('a profile on an arts directory',
     'https://www.creativeground.org/profile/riverbend-chinese-language-school', True),
    ('a member school on an association directory',
     'https://www.tcml-mandarin.org/school/riverbend-chinese-school-in-ashford', True),
    ('a funder-platform profile', 'https://app.candid.org/profile/0000000', True),
    # the rule reads the `/ein/` path segment the aggregator publishes every row under
    ('a 990 aggregator', 'https://getholdings.com/nonprofits/ein/000000000', True),
    # both halves are required, because a false exclusion loses a real site
    ('the directory host at its own front door', 'https://www.tcml-mandarin.org/', False),
    ('a profile path on an ordinary domain', 'https://x.org/profile/our-team', False),
    ('an ordinary organization', 'https://example.org/about', False),
]


@pytest.mark.parametrize('name,url,want', DIRECTORY_CASES, ids=[c[0] for c in DIRECTORY_CASES])
def test_a_directory_profile_is_not_the_organizations_website(name, url, want):
    """Rule 5: a crawl from a directory profile reads the directory's own pages, not the
    organization's."""
    assert LA._directory_profile(url) is want


# ---- county addressing is not a language
#
# A two-letter first host label is not a language just for its length. `co.<county>.<state>.us`
# and `ci.<city>.<state>.us` are the standard United States locality host forms, `co` is the ISO
# 639-1 code for Corsican, and `ci` is not a code at all.
LOCALE_ROUTE_CASES = [
    ('a county host', 'https://co.riverbend.ne.us/', False),
    ('a county host with www', 'https://www.co.ashford.nh.us/departments/', False),
    ('a city host', 'https://ci.clearbrook.mn.us/public_works/airport.php', False),
    ('a .us host whose first label is not two letters', 'https://riverbendcountymo.us/', False),
    # a department subdomain outside .us: caught because the two letters are not a language code
    ('a public works subdomain', 'https://pw.examplecounty.example/', False),
    ('an environmental justice subdomain', 'https://ej.examplejustice.example/', False),
    ('a country code that is not a language code', 'https://cn.example.org/', False),
    # the department PATH, which is a code followed by three letters and never a locale
    ('a tax department path', 'https://www.examplecounty.example/tr-tax/', False),
    ('an information technology path', 'https://www.examplecounty-sc.example/it-gis', False),
    # everything a locale route actually looks like
    ('a locale subdomain', 'https://es.example.org/', True),
    ('a script subdomain', 'https://zh-hans.example.org/', True),
    ('a locale path', 'https://example.org/es/servicios', True),
    ('a region path', 'https://example.org/zh-cn/about', True),
    ('a script path', 'https://example.org/zh-hans/about', True),
    ('a locale parameter', 'https://example.org/?lang=es', True),
    ('the Google Translate proxy host', 'https://example-org.translate.goog/x', True),
]


@pytest.mark.parametrize('name,url,want', LOCALE_ROUTE_CASES, ids=[c[0] for c in LOCALE_ROUTE_CASES])
def test_a_two_letter_segment_needs_more_than_its_length(name, url, want):
    assert bool(LA.LOCALE_ROUTE.search(url)) is want


def test_the_host_branch_reads_only_the_two_letter_part_of_the_code_list():
    """`ISO639` itself is untouched: the host branch is its two-letter part and the path branch is
    all of it, so a three-letter code still routes on a path and never on a host."""
    assert set(LA.ISO639_HOST) == {c for c in LA.ISO639 if len(c) == 2}
    assert LA.LOCALE_ROUTE.search('https://example.org/spa/inicio')
    assert not LA.LOCALE_ROUTE.search('https://spa.example.org/')


# ---- a plain fetch after a 403 to the browser
def test_the_text_of_a_document_fetched_without_a_browser():
    """The plain-fetch rescue has no renderer, so it extracts text from the markup itself."""
    html = ('<html><head><style>body{color:red}</style></head><body><nav>Home</nav>'
            '<script>var x = "not text";</script>'
            '<p>日本語のページです</p></body></html>')
    text = LA._text_from_html(html)
    assert 'not text' not in text and 'color:red' not in text
    assert '日本語のページです' in text
    assert 'Home' in text


# ---------------------------------------------------------------- function words in script runs
# A script run must contain function words, the way Latin does.
#
# A Latin-script language needs four distinct function words inside one window, which a name
# cannot satisfy; `script_words=True` asks a script run the same question, so a run of N characters
# alone (a name, a navigation column, a lunar date line) is not prose.

SCRIPT_WORD_CASES = [
    # ---- must NOT fire: a name, a menu, a nav column, a date line
    ('a Ukrainian organization name under an English heading',
     'About Us ' + UKR_NAME + ' Our mission is to serve the community with classes and events '
     'every week of the year.', False),
    ('a Ukrainian navigation column with no particles',
     'Головна Фестиваль Особливості Спонсори Паркінг Програма Контакти Галерея Новини', False),
    ('a Korean navigation column', '홈 소개 프로그램 후원 문의 오시는길 자료실 공지사항 갤러리 회원가입 로그인', False),
    ('a Chinese navigation row', '社区服务 志愿者 捐赠 联系我们 关于我们 新闻动态 活动预告', False),
    ('a lunar date line over an English page',
     '7/29/2026 (丙午年[马] 农历二零二六年六月十六 星期三) Create an account Log In Web Mail Home '
     'OACA Chinese School Chinese Cultural Resources Membership Contact Us', False),
    ('a menu of language autonyms',
     'English 한국어 (Korean) ខ្មែរ (Khmer) ภาษาไทย (Thai) Tiếng Việt हिन्दी 中文', False),
    # ---- must STILL fire: the rules' own positive exemplars, one per script
    ('real Ukrainian prose',
     'Наша школа запрошує дітей на заняття з української мови. Ми працюємо щосуботи вранці.', True),
    ('real Russian prose',
     'Наша организация предоставляет бесплатную юридическую помощь семьям иммигрантов.', True),
    ('real Bulgarian prose',
     'Асоциацията на българските училища обединява училища, които преподават български език.', True),
    ('the Khmer sentence in rule 9',
     'នៅតែត្រូវការជំនួយ? ទាក់ទងមកយើងខ្ញុំតាមទំព័រហ្វេសប៊ុក', True),
    ('the Khmer contact sentence',
     'មជ្ឈមណ្ឌលវប្បធម៌កម្ពុជាផ្តល់ថ្នាក់រៀនភាសាខ្មែរ និងកម្មវិធីសម្រាប់យុវជននៅក្នុងសហគមន៍របស់យើង។', True),
    ('the Chinese prose case',
     'ACSC致力于通过评估、导航和协助亚裔老年社区成员的社交需求，为他们提供全面的支持服务。', True),
    ('Chinese prose in traditional characters',
     '本會成立於一九八二年，為華人移民家庭提供中文學校、法律諮詢轉介與社區服務。我們每週六上午開課，歡迎新生報名。', True),
    ('the Japanese school sentence',
     'さくら日本語学校は、日本語を母語とする子どもたちのために国語教育を提供しています。', True),
    ('the Japanese question in rule 9', '日本と各国はどのような対策を取っているのか？', True),
    ('Korean prose',
     '본 기관은 이민자 가정을 위해 무료 법률 상담과 통역 서비스를 제공하고 있습니다. 문의해 주세요.', True),
    ('Arabic prose',
     'نحن نقدم خدمات قانونية مجانية للعائلات المهاجرة في هذه المدينة كل يوم من أيام الأسبوع.', True),
    ('Hebrew prose',
     'הארגון שלנו מספק סיוע משפטי חינם למשפחות מהגרים בכל ימות השבוע וגם עוזר עם תרגום.', True),
    ('Hindi prose',
     'हमारी संस्था प्रवासी परिवारों को निःशुल्क कानूनी सहायता और अनुवाद सेवाएं प्रदान करती है।', True),
    ('Bengali prose',
     'আমাদের সংস্থা অভিবাসী পরিবারের জন্য বিনামূল্যে আইনি সহায়তা এবং অনুবাদ সেবা প্রদান করে থাকে।', True),
    ('Thai prose',
     'องค์กรของเราให้บริการช่วยเหลือทางกฎหมายฟรีแก่ครอบครัวผู้อพยพในเมืองนี้ทุกวัน', True),
    ('Amharic prose',
     'ድርጅታችን ለስደተኛ ቤተሰቦች ነፃ የሕግ ድጋፍ ይሰጣል እና በየሳምንቱ የቋንቋ ትምህርት ውስጥ ይሰጣል።', True),
    # Burmese: a news sentence, and against it two runs of the Myanmar block that are not anybody
    # writing: the country name inside a telephone dialing-code list, and a row of navigation labels.
    ('Burmese prose',
     'ဒါဟာ တော်လှန်ရေးရဲ့ အရေးကြီးတဲ့ ခြေလှမ်းတရပ်၊ အရေးကြီးတဲ့အဆင့်တခုကို ကျော်ဖြတ်နိုင်တယ်လို့ပဲ ပြောချင်ပါတယ်။', True),
    ('a Burmese country name in a dialling-code list',
     'Mongolia + 976 Montenegro + 382 Myanmar (Burma) (မြန်မာ) + 95 Namibia + 264 Nepal + 977', False),
    ('a Burmese navigation row',
     'ပင်မစာမျက်နှာ အကြောင်း ဝန်ဆောင်မှုများ ဆက်သွယ်ရန် သတင်း ဓာတ်ပုံ လှူဒါန်းရန်', False),
    # Every one of these labels is an ordinary Burmese noun phrase, and a case-marker word list
    # matches inside three of them: များ inside ဝန်ဆောင်မှုများ, ရန် inside ဆက်သွယ်ရန်, ကို inside
    # ကိုရီးယား. A language MENU read as prose is what the script-word test exists to prevent.
    ('a Burmese language menu',
     'ဘာသာစကား ရွေးချယ်ပါ မြန်မာ အင်္ဂလိပ် စပိန် တရုတ် ကိုရီးယား ဗီယက်နမ်', False),
]


@pytest.mark.parametrize('name,text,want', SCRIPT_WORD_CASES, ids=[c[0] for c in SCRIPT_WORD_CASES])
def test_a_script_run_has_to_carry_function_words_too(name, text, want):
    # English is filtered out: some fixtures have an English sentence around the script run, and
    # the question here is what the RUN proves.
    assert bool(_non_english(text, script_words=True)) is want


def test_the_script_word_test_is_what_separates_the_name_from_the_prose():
    """The same page, the same threshold, the same 45-character run. What tells the organization's
    name from a sentence is that a sentence has particles and a name does not."""
    page = 'About Us ' + UKR_NAME + ' Our mission is to serve the community every week.'
    prose = (UKR_NAME + ' Наш центр пропонує курси української мови для дітей та дорослих '
             'щосуботи вранці, і всі заняття безкоштовні для родин громади.')
    assert _non_english(page, script_words=False) == ['Ukrainian']   # the reading without it
    assert _non_english(page) == []                                  # the default applies it
    assert _non_english(prose) == ['Ukrainian']                      # the prose still reads


# ------------------------------------------------------------------------------------------------
# HMONG, PASHTO, BURMESE AND KURDISH
#
# All four are in the switcher vocabulary. Three also have detectors and one does not; these tests
# hold which is which, because `switcher_languages` says the same thing for all four and only
# `languages` tells them apart.
# ------------------------------------------------------------------------------------------------

# Public-agency service information in Hmong, the register this census reads.
HMONG_PROSE = ('COVID-19 yog ib hom kab mob tshwm sim los ntawm cov kab khauslauvnam vaislav uas '
               'sib kis tau yooj yim heev ntawm ib tug neeg mus rau ib tug neeg. Tus kab mob '
               'COVID-19 mob rau tib neeg lub qhov ntswg thiab lub qa thiab qee zaus kuj mob rau '
               'ob lub ntsws thiab, ua rau ua pa nyuaj heev.')

# Pashto news prose.
PASHTO_PROSE = ('وايي د ټولو هغو محدودیتونو سربېره چې ورسره مخامخ وه، د دغو عملیاتو په ترسره کولو '
                'ښه احساس لري. هغې ویلي، زه ډېره خوشحاله یم او داسې احساسوم لکه بېرته چې ځوانه '
                'شوې یم. کله کله انسان غواړي د خپل روحي وضعیت د ښه کېدو لپاره داسې څه وکړي.')

# Sorani (Central Kurdish, Arabic script) and Kurmanji (Northern Kurdish, Latin script) news prose.
SORANI_PROSE = ('رووداو زانیویەتی، رۆژی شەممە ئەو باڵۆنەی لە ئاسمانی هەولێر دەبینرا، هێنراوەتە '
                'خوارەوە. ئەم باڵۆنانە دەتوانن ئامێرە ئەلیکترۆنییەکان بۆ بەرزیی چەند هەزار پێیەک '
                'لەسەر بنکە سەربازییەکان و کاروانەکان بەرز بکەنەوە.')
KURMANJI_PROSE = ('Şeva 3yê Tebaxa 2014an, telefona min zengil lê da û qet ranewestiya. Hevalên '
                  'min digiriyan û di telefonê de diqîriyan: Li vê derê tiştekî ku nayê vegotin '
                  'diqewime, em hemû dê bêne kuştin an jî bêne revandin.')


def test_burmese_is_reached_the_way_the_other_eleven_scripts_are():
    """The Myanmar block is its own proof: one range in SCRIPTS, one particle list in
    SCRIPT_FUNC, and the default run threshold every non-CJK script uses."""
    assert ('Burmese', r'[က-႟]') in LA.SCRIPTS
    assert 'Burmese' in LA.SCRIPT_FUNC
    assert 'Burmese' not in LA.SCRIPT_RUN          # 40, like Khmer, Thai, Arabic and Cyrillic
    assert 'Burmese' not in LA.SCRIPT_FUNC_SPACED  # no spaces between words, so matched inside them
    assert 'Burmese' in LA.COVERED and 'Burmese' in LA.SCRIPT_LANGUAGES


def test_a_burmese_page_is_read_even_though_a_burmese_sentence_alone_may_not_be():
    """SCRIPT_FUNC_MIN is one particle within SCRIPT_FUNC_WINDOW of the run, so the sentence-final
    marker has to be in the NEIGHBOURHOOD, not in every sentence."""
    para = ('သတင်းဌာန - ဖက်ဒရယ် အသွင်ကူးပြောင်းရေး ဆိုင်ရာအစီအမံ AFTA နဲ့ ပတ်သက်ပြီး Zero Draft '
            'မူကြမ်းထွက်လာပြီလို့ သိရတယ်။ ဒီ Draft က လက်ရှိတော်လှန်ရေးအပေါ်မှာ ဘယ်လိုအပြောင်း '
            'အလဲတွေ ဖြစ်လာစေမလဲ။ ဒါဟာ တော်လှန်ရေးရဲ့ အရေးကြီးတဲ့ ခြေလှမ်းတရပ်ဖြစ်ပါတယ်။')
    assert LA.languages_in(para, aux=False) == ['Burmese']


def test_hmong_is_read_off_its_function_words():
    """Latin script shared with everything else on the list, so the words are the only route."""
    assert 'Hmong' in LA.languages_in(HMONG_PROSE, aux=False)


def test_the_hmong_words_fire_on_no_other_language():
    """A false language reading moves a site to `true_multilingual`, so every Hmong word must be
    ABSENT from the languages Hmong could be confused with."""
    for other in (PASHTO_PROSE, SORANI_PROSE, KURMANJI_PROSE,
                  'Nuestros servicios para la comunidad son gratuitos y cada familia puede pedir '
                  'ayuda con este proceso, porque todos tienen derecho a la informacion.',
                  'Our organization helps immigrant families with legal questions every week of '
                  'the year, and all of our services are free to anyone who needs them.',
                  'Kami menyediakan layanan bantuan hukum gratis untuk keluarga imigran di kota '
                  'ini, dan semua orang dapat meminta bantuan kami kapan saja.',
                  'Ang aming samahan ay nagbibigay ng libreng tulong legal para sa mga pamilyang '
                  'imigrante sa aming komunidad tuwing linggo ng taon.'):
        assert 'Hmong' not in LA.languages_in(other, aux=False), other[:40]


OROMO_PROSE = ('Dhaabbanni keenya torbee hunda maatii godaansaaf gorsa seeraa kaffaltii malee kenna. '
               'Gorsi kun bilisa yoo taʼe illee nuti haala godaansa keessan hin gaafannu, akkasumas '
               'waajjirri keenya guyyaa shan banaa dha.')
OROMO_NOTICE = ('Beeksisa: yoo gargaarsa barbaaddan, waaree dura bilbilaa. Abukaatoo waliin '
                'dubbachuuf hanga sa\'aatii kudha lamaatti eegaa, gorsi kun kaffaltii hin qabu.')


def test_oromo_is_read_off_its_function_words():
    """Latin script shared with every other language on the list, and the identifier answers
    Finnish below FT_MIN_CONF, so the words are the only route."""
    assert LA.languages_in(OROMO_PROSE, aux=False) == ['Oromo']
    assert LA.languages_in(OROMO_NOTICE, aux=False) == ['Oromo']


def test_the_oromo_words_fire_on_no_other_language():
    """A false reading moves a site to true_multilingual. Held against the languages Oromo could be
    confused with by script, including Yoruba (`yoo`) and Uzbek (`kun`), which share one word with
    it: one word is short of the four distinct words a paragraph needs."""
    for other in (HMONG_PROSE,
                  'Ilé ìṣọ̀kan wa ń fúnni ní ìmọ̀ràn nípa òfin lọ́fẹ̀ẹ́ lórí àwọn ọ̀rọ̀ ìṣíkiri, '
                  'a sì ń kọ́ àwọn àgbàlagbà ní èdè Gẹ̀ẹ́sì ní alẹ́ ẹ̀ẹ̀mẹta ní ọ̀sẹ̀.',
                  'Markazimiz har hafta muhojir oilalarga bepul huquqiy maslahat beradi va biz '
                  'sizning immigratsiya holatingiz haqida soramaymiz.',
                  'Xarunta bulshada waxay talo sharci bilaash ah siisaa qoysaska socdaalka, '
                  'toddobaadkiina saddex habeen fasallo Ingiriisi ah ayaa la qabtaa.',
                  'Kituo chetu kinatoa ushauri wa kisheria bila malipo kwa familia za wahamiaji '
                  'kila wiki, na hatuulizi kuhusu hali yako ya uhamiaji.',
                  'Our organization helps immigrant families with legal questions every week of '
                  'the year, and all of our services are free to anyone who needs them.'):
        assert 'Oromo' not in LA.languages_in(other, aux=False), other[:40]


def test_a_lithuanian_help_notice_is_a_paragraph():
    """A help notice is the passage that most directly IS the provision this instrument measures,
    and it is the shape a thin word list loses.

    Watch the neighbor: Latvian and Lithuanian share vocabulary the way Spanish and Portuguese do.
    `jums` is ordinary Latvian but not in the Latvian list, so it thins nothing and gives a Latvian
    page ONE Lithuanian word, three short of a reading.
    """
    notice = ('Pranešimas: jei jums reikia pagalbos lietuvių kalba, ateikite į registratūrą nuo '
              'pirmadienio iki penktadienio. Konsultacija nemokama ir mes neklausiame apie jūsų '
              'statusą. Norėdami pasikalbėti su advokatu, skambinkite iki vidudienio.')
    assert LA.languages_in(notice, aux=False) == ['Lithuanian']
    latvian = ('Paziņojums: ja jums vajadzīga palīdzība latviešu valodā, nāciet uz reģistratūru no '
               'pirmdienas līdz piektdienai. Konsultācija ir bezmaksas, un mēs neprasām par jūsu '
               'uzturēšanās statusu.')
    assert LA.languages_in(latvian, aux=False) == ['Latvian']
    # `kada` is out, because the other list writes it too
    assert 'kada' not in LA._fold(LA.FUNC['Lithuanian']).split()
    assert 'kada' in LA._fold(LA.FUNC['Bosnian/Croatian/Serbian']).split()


# Two invented Spanish passages of the short-notice shape a thin list misses.
SPANISH_EVENT = ('Aviso: ahora atendemos a quien llegó hace poco al condado, y siempre hay alguien '
                 'en la recepción. Aunque el trámite demora, cualquier familia consigue cita '
                 'después de las doce y nadie tiene que pagar.')
SPANISH_NOTICE = ('Ahora mismo hay alguien en la recepción que habla español. Si usted llegó hace '
                  'poco, cualquier consulta es sin costo, aunque siempre conviene pedir cita '
                  'después de las once.')


def test_a_spanish_paragraph_is_read_off_the_widened_list():
    """Ordinary Spanish prose about an event or an opening hour must clear FUNC_DISTINCT_MIN."""
    assert LA.languages_in(SPANISH_EVENT, aux=False) == ['Spanish']
    assert LA.languages_in(SPANISH_NOTICE, aux=False) == ['Spanish']


def test_the_widened_spanish_list_does_not_reach_its_latin_neighbours():
    """Spanish and Portuguese share most of their everyday function vocabulary, and a Spanish-only
    word inside Portuguese prose is a license. Each neighbor must read as itself."""
    portuguese = ('Aviso: agora atendemos quem chegou há pouco ao condado, e há sempre alguém na '
                  'recepção. Embora o processo demore, qualquer família consegue marcação depois '
                  'do meio-dia. Todas as famílias podem pedir uma intérprete para as consultas, e '
                  'nós não perguntamos nada sobre a sua situação.')
    italian = ('Avviso: ora seguiamo chi è arrivato da poco nella contea, e c\'è sempre qualcuno '
               'alla reception. Anche se la pratica richiede tempo, qualsiasi famiglia ottiene un '
               'appuntamento dopo mezzogiorno. Tutte le famiglie possono chiedere un interprete e '
               'non chiediamo nulla sulla vostra situazione.')
    french = ('Avis: nous accueillons maintenant les personnes arrivées récemment dans le comté, '
              'et il y a toujours quelqu\'un à l\'accueil. Bien que la démarche prenne du temps, '
              'chaque famille obtient un rendez-vous après midi.')
    catalan = ('Avís: ara atenem qui ha arribat fa poc al comtat, i sempre hi ha algú a la '
               'recepció. Encara que el tràmit trigui, qualsevol família aconsegueix cita després '
               'del migdia.')
    assert LA.languages_in(portuguese, aux=False) == ['Portuguese']
    assert LA.languages_in(italian, aux=False) == ['Italian']
    assert LA.languages_in(french, aux=False) == ['French']
    assert 'Spanish' not in LA.languages_in(catalan, aux=False)


def test_an_english_page_of_spanish_names_is_not_spanish():
    """Rule 8: a name is not content. `los` and `las` are the definite plural articles and they
    match inside two of the commonest place names in the United States, so they are not in the
    list."""
    row = ('Our offices in Los Angeles and Las Cruces run the Mujeres Unidas and Casa de la '
           'Familia programs, and the Los Amigos food pantry opens on Saturday mornings at the '
           'community center.')
    assert LA.languages_in(row, aux=False) == []
    for w in ('los', 'las'):
        assert w not in LA._fold(LA.FUNC['Spanish']).split()


def test_the_words_the_spanish_screen_refused_are_not_in_the_list():
    """Each of these is an ordinary Spanish word refused for a known reason. Portuguese writes
    `podemos` and the two enclitic pronouns; Catalan writes `aquella`, `algun`, `alguna`, `seran`
    and `eres`; Dutch, German and Haitian Creole write `gratis`; `sin`, `hay` and `son` are English
    words."""
    spanish = set(LA._fold(LA.FUNC['Spanish']).split())
    for w in ('podemos', 'los', 'las', 'aquella', 'algun', 'alguna', 'seran', 'eres',
              'gratis', 'sin', 'hay', 'son', 'ese', 'esa', 'durante', 'mediante', 'todavia',
              'gratuito', 'oficina', 'recursos', 'familias', 'aqui', 'mas', 'solo', 'sido', 'ser'):
        assert w not in spanish, w
    # and no word shorter than three letters
    assert all(len(w) >= 3 for w in spanish)


def test_the_spanish_widening_thins_no_other_languages_licence():
    """No Spanish word beyond the base set below is in another language's list, so the wider list
    changes no other language's license. `dos` remains shared."""
    spanish = set(LA._fold(LA.FUNC['Spanish']).split())
    added = spanish - {
        'ademas', 'ayuda', 'cada', 'como', 'comunidad', 'cuando', 'del', 'desde', 'donde', 'dos',
        'entre', 'esta', 'estan', 'estas', 'este', 'estos', 'hacer', 'hasta', 'informacion', 'muy',
        'nosotros', 'nuestra', 'nuestras', 'nuestro', 'nuestros', 'otra', 'otro', 'para', 'pero',
        'por', 'porque', 'puede', 'pueden', 'que', 'servicios', 'sobre', 'sus', 'tambien', 'tiene',
        'tienen', 'toda', 'todas', 'todo', 'todos', 'una', 'unas', 'unos', 'usted'}
    assert len(added) == 74
    others = set()
    for name, words in LA.FUNC.items():
        if name not in ('Spanish', 'English'):
            others |= set(LA._fold(words).split())
    assert added & others == set(), sorted(added & others)
    assert added & LA._SHARED == set()
    # `dos` must remain shared, or Spanish prose reads as Portuguese; see the note on the Spanish
    # entry and ORTHO_ONLY
    assert 'dos' in LA._SHARED


def test_ilocano_and_cebuano_are_named_and_still_carry_tagalog():
    """The identifier's `ilo` and `ceb` answers are named rather than discarded. The Tagalog
    reading remains, because the word list puts it there and no entry in that table can take it off,
    so a Cebuano page reports two names of which one is right."""
    assert LA.AUX_ISO['ilo'] == 'Ilocano' and LA.AUX_ISO['ceb'] == 'Cebuano'
    assert 'Ilocano' not in LA.COVERED and 'Cebuano' not in LA.COVERED
    # the three share their grammatical vocabulary, which is why Tagalog is read at all
    shared = set(LA._fold(LA.FUNC['Tagalog']).split())
    assert {'ang', 'mga'} <= shared
    # a Latin-script auxiliary language never qualifies on one block, so a help notice is unmoved
    assert LA.AUX_MIN_BLOCKS == 2
    assert LA.AUX_SCRIPT.get('Cebuano') is None and LA.AUX_SCRIPT.get('Ilocano') is None
    assert LA._aux_solo('Cebuano', 'a' * (LA.AUX_SOLO_RUN + 40)) is False


def test_the_turkish_list_carries_the_dotless_i():
    """Turkish entries need the dotless i, which NFKD leaves alone (as it does the Vietnamese `đ`
    and the Polish `ł`), or they never match a page that spells the language properly."""
    turkish = set(LA._fold(LA.FUNC['Turkish']).split())
    for dotted, dotless in (('arasinda', 'arasında'), ('ayrica', 'ayrıca'),
                            ('onlarin', 'onların'), ('yardim', 'yardım')):
        assert dotted in turkish and dotless in turkish, (dotted, dotless)
        assert LA._fold(dotless) == dotless
    notice = ('Duyuru: Türkçe yardıma ihtiyacınız varsa pazartesiden cumaya kadar resepsiyona '
              'gelin. Danışma ücretsizdir, ayrıca göçmenlik durumunuzu sormuyoruz ve bir avukatla '
              'birlikte görüşmek için şimdi telefon edin.')
    assert 'Turkish' in LA.languages_in(notice, aux=False)


def test_daca_is_not_a_romanian_word_on_this_frame():
    """`dacă` is the Romanian word for `if`, but on a frame of immigrant-serving organizations the
    string is the acronym DACA, so it is not in the list."""
    row = ('What is DACA? Deferred Action for Childhood Arrivals is a policy that lets people who '
           'came here as children apply. We also handle DACA Renewal and Green Card Renewal.')
    assert LA.languages_in(row, aux=False) == ['English']
    assert 'daca' not in LA._fold(LA.FUNC['Romanian']).split()


def test_both_spellings_of_a_german_umlaut_are_carried():
    """Neither spelling covers the other. `fuer` is what a page writes when it cannot set the
    diacritic and `fur` is what the fold produces from `für`, so a list holding one of them misses
    every page that writes the other. `die` and `der` are also an English word and an English
    surname particle: they are in the list, and alone they cannot produce a reading, because four
    distinct words inside one window is the bar."""
    german = set(LA._fold(LA.FUNC['German']).split())
    for pair in (('fur', 'fuer'), ('uber', 'ueber'), ('konnen', 'koennen')):
        assert set(pair) <= german, pair
    assert LA._fold('für') == 'fur' and LA._fold('können') == 'konnen'
    english = ('The Fischer Foundation and the der Waal family fund our work, and nobody has to '
               'die waiting for an appointment at the office on Main Street.')
    assert LA.languages_in(english, aux=False) == ['English']


def test_an_italian_help_notice_is_a_paragraph():
    """A real Italian notice is built from the second person and the articulated preposition, and
    `avete` and `servizio` take it over the bar. The commonest of those prepositions are refused by
    the screen, which is why `alla` is not here and `agli` is."""
    notice = ('Avviso: se avete bisogno di aiuto in italiano, rivolgetevi alla reception dal lunedì '
              'al venerdì. Il servizio è gratuito e non chiediamo la vostra situazione migratoria.')
    assert 'Italian' in LA.languages_in(notice, aux=False)
    italian = set(LA._fold(LA.FUNC['Italian']).split())
    assert 'avete' in italian and 'servizio' in italian
    # refused by the screen against Spanish, and refused twice over by being in the German list
    assert 'alla' not in italian and 'alle' not in italian
    assert 'alle' in LA._fold(LA.FUNC['German']).split()


def test_a_polish_help_notice_is_a_paragraph():
    """`ł` is a letter NFKD leaves alone, so `był` folds to `był` and an entry written `byl` would
    match nothing."""
    notice = ('Uwaga: jeśli potrzebujesz pomocy po polsku, przyjdź do biura w godzinach pracy. '
              'Porada jest bezpłatna i nigdy nie pytamy o status pobytu. Możesz też zadzwonić '
              'wcześniej, jeżeli chcesz umówić tłumacza.')
    assert 'Polish' in LA.languages_in(notice, aux=False)
    assert LA._fold('był') == 'był' and 'był' in LA._fold(LA.FUNC['Polish']).split()
    assert 'byl' not in LA._fold(LA.FUNC['Polish']).split()


def test_a_vietnamese_help_notice_is_a_paragraph():
    """Vietnamese gives a short list because its grammatical vocabulary is short and most of it is
    two letters. The second assertion is the thing to know before editing that entry: `đ` is U+0111,
    NFKD leaves it alone, so `được` folds to `đuoc` and an entry written `duoc` would never match a
    page that spells the word properly."""
    notice = ('Thông báo: nếu quý vị cần được giúp đỡ bằng tiếng Việt, xin đến văn phòng của chúng '
              'tôi trong giờ làm việc. Dịch vụ thông dịch miễn phí và quý vị không phải trả tiền.')
    assert 'Vietnamese' in LA.languages_in(notice, aux=False)
    assert LA._fold('được') == 'đuoc' and LA._fold('đến') == 'đen'
    assert 'đuoc' in LA._fold(LA.FUNC['Vietnamese']).split()
    # the two the screen refuses to another list here, and the English word
    for w in ('nao', 'lai', 'them'):
        assert w not in LA._fold(LA.FUNC['Vietnamese']).split(), w
    assert 'nao' in LA._fold(LA.FUNC['Portuguese']).split()
    assert 'lai' in LA._fold(LA.FUNC['Latvian']).split()


def test_a_french_help_notice_is_a_paragraph():
    """A short French notice is a paragraph, the shape a thin list loses.

    `les`, `par` and the English word `services` are not in the list: they would be French-only,
    since the Spanish list writes `los`, `por` and `servicios`, and a Spanish page would read French
    off them. `nos` is in the list but the Portuguese list writes it too, so `_SHARED` takes its
    license away and it counts toward the four without licensing anything."""
    notice = ('Avis: nous accueillons maintenant toute personne arrivée récemment, et il y a '
              'toujours quelqu\'un à l\'accueil. Chacun peut demander un interprète, et aucune '
              'démarche n\'est payante.')
    assert LA.languages_in(notice, aux=False) == ['French']
    french = set(LA._fold(LA.FUNC['French']).split())
    for w in ('les', 'par', 'services'):
        assert w not in french, w
    assert 'nos' in french and 'nos' not in (french - LA._SHARED)
    assert 'nos' in LA._fold(LA.FUNC['Portuguese']).split()
    # ordinary Spanish, with the English word `services` beside it
    spanish_page = ('Se les haga justicia a los que no pueden hablar por sí mismos. Nuestros '
                    'servicios y nuestro equipo están aquí para todos. Our services are free.')
    assert 'French' not in LA.languages_in(spanish_page, aux=False)
    # and the two the Vietnamese list refuses outright
    assert 'moi' not in french and 'toi' not in french
    assert {'moi', 'toi'} <= set(LA._fold(LA.FUNC['Vietnamese']).split())


def test_a_portuguese_enrolment_notice_is_a_paragraph():
    """The other half of the pair the ORTHO_ONLY note is about: most Portuguese everyday function
    words are in `_SHARED`, so a short notice must still clear the bar. Watch the neighbor: the
    Spanish passage has shared words and no Portuguese license, and reads Spanish alone."""
    notice = ('Aviso: agora atendemos quem chegou há pouco ao condado, e há sempre alguém na '
              'recepção. Qualquer família pode pedir uma intérprete, e ainda temos vagas nas aulas '
              'de inglês.')
    assert LA.languages_in(notice, aux=False) == ['Portuguese']
    assert LA.languages_in(SPANISH_EVENT, aux=False) == ['Spanish']
    # refused on its output rather than on the screen: see the note on the entry
    assert 'foram' not in LA._fold(LA.FUNC['Portuguese']).split()
    # and refused by the screen, because another list here already writes it
    assert 'vai' not in LA._fold(LA.FUNC['Portuguese']).split()
    assert 'vai' in LA._fold(LA.FUNC['Latvian']).split()


def test_the_oromo_list_thins_no_other_languages_licence():
    """`_SHARED` is counted over the non-English lists, so a word entering it takes that word out of
    some language's unique-word license. Oromo shares nothing with any other list, so no other
    language reads differently; this is a property of the list rather than of the code."""
    om = set(LA._fold(LA.FUNC['Oromo']).split())
    others = set()
    for name, words in LA.FUNC.items():
        if name not in ('Oromo', 'English'):
            others |= set(LA._fold(words).split())
    assert om & others == set(), sorted(om & others)
    assert om & LA._SHARED == set()
    # so its whole list is its license and the unique-word test can never be what refuses it
    assert set(LA._fold(LA.FUNC['Oromo']).split()) - LA._SHARED == om
    # two letters cannot separate a language from an abbreviation, so the commonest word is out
    assert 'fi' not in om and all(len(w) >= 3 for w in om)


def test_a_hmong_language_label_row_is_not_hmong():
    """`Kev Pab Rau Fab Kev Cai Lij Choj` (`legal help`) in a row of language labels is three of
    the list's words in a label. The four-distinct-words test rejects it, the same standard every
    other Latin-script language is held to."""
    row = ('Ayuda Legal Assistência Jurídica Èd Legal Юридическая Помощь Kev Pab Rau Fab Kev Cai '
           'Lij Choj Giúp Đỡ Pháp Lý المساعدة القانونية')
    assert 'Hmong' not in LA.languages_in(row, aux=False)


def test_pashto_needs_both_the_classifier_and_its_own_letters():
    """Pashto shares Arabic script with Arabic, Persian and Urdu, so the range cannot
    name it. What names it is langid's `ps` model AND the letters Pashto adds to the Persian
    alphabet, and `_script_allows` is the conjunction."""
    assert LA._script_allows('Pashto', PASHTO_PROSE) is True
    # langid can answer `ps` on Arabic-script text with no Pashto letter; the letter gate rejects it
    assert LA._script_allows('Pashto', 'نحن نقدم خدمات قانونية مجانية للعائلات المهاجرة') is False
    assert LA._script_allows('Pashto', SORANI_PROSE) is False
    assert LA._script_allows('Pashto', 'We serve immigrant families every day') is False


def test_the_pashto_letters_are_absent_from_its_neighbours():
    """The gate is only worth anything if the letters really do separate the four languages."""
    rx = LA.AUX_SCRIPT_RX['Pashto']
    assert rx.search(PASHTO_PROSE)
    for other in (SORANI_PROSE,
                  'نحن نقدم خدمات قانونية مجانية للعائلات المهاجرة في هذه المدينة كل يوم',   # Arabic
                  'ما خدمات حقوقی رایگان به خانواده‌های مهاجر در این شهر ارائه می‌دهیم',       # Persian
                  'ہم اس شہر میں تارکین وطن خاندانوں کو مفت قانونی خدمات فراہم کرتے ہیں'):    # Urdu
        assert not rx.search(other), other[:30]


def test_sorani_is_read_and_kurmanji_is_not_and_the_package_says_which():
    """One variety detected, one not, and the asymmetry stated rather than left to be inferred.

    langid has no Sorani model and answers Persian or Urdu on Sorani; `_aux_name` overrules it on
    the letters Sorani writes and Persian and Urdu do not. Kurmanji is Latin script with nothing to
    gate it and langid's `ku` is unreliable, so it is unread, and `Kurdish` is what a switcher
    offering either variety resolves to."""
    assert 'Kurdish' not in LA.SWITCHER_ONLY
    assert LA._aux_name('fa', SORANI_PROSE) == 'Kurdish'
    assert LA._aux_name('ur', SORANI_PROSE) == 'Kurdish'
    # Kurmanji in Latin script has no letter gate
    assert 'Kurdish' not in LA.languages_in(KURMANJI_PROSE)
    # and the switcher still reports what the menu offered, which is layer one
    assert LA._lookup_language(LA.LANG_TOKEN, 'Kurdish (Sorani)') == 'Kurdish'


def test_the_rename_takes_only_the_two_answers_it_was_measured_on():
    """A Persian page remains Persian, an Urdu page remains Urdu, and an answer outside the pair is
    left alone even when the block contains a Kurdish letter.

    Uyghur shares ۆ with Sorani, which is why ۆ is not in the gate. Uyghur is not an answer this
    rename may consume, so even a block that did contain ڕ would keep it."""
    persian = 'ما خدمات حقوقی رایگان به خانواده‌های مهاجر در این شهر ارائه می‌دهیم'
    urdu = 'ہم اس شہر میں تارکین وطن خاندانوں کو مفت قانونی خدمات فراہم کرتے ہیں'
    assert LA._aux_name('fa', persian) == 'Persian'
    assert LA._aux_name('ur', urdu) == 'Urdu'
    assert LA._aux_name('ug', SORANI_PROSE) is None            # not an answer the package names
    assert LA._aux_name('ps', PASHTO_PROSE) == 'Pashto'        # the other Arabic-script gate is intact
    assert LA.SORANI_HOSTS == ('Persian', 'Urdu')


def test_the_sorani_letters_are_absent_from_their_neighbours():
    """The gate is only worth anything if the letters really do separate the languages, and the one
    that does NOT is recorded here: ۆ is Uyghur as well, so it is not in the pattern."""
    rx = LA.AUX_SCRIPT_RX['Sorani']
    assert rx.search(SORANI_PROSE)
    for other in (PASHTO_PROSE,
                  'نحن نقدم خدمات قانونية مجانية للعائلات المهاجرة في هذه المدينة كل يوم',   # Arabic
                  'ما خدمات حقوقی رایگان به خانواده‌های مهاجر در این شهر ارائه می‌دهیم',       # Persian
                  'ہم اس شہر میں تارکین وطن خاندانوں کو مفت قانونی خدمات فراہم کرتے ہیں',    # Urdu
                  'بىز ئۇيغۇر تىلىدا ھۆججەت تەمىنلەيمىز',                                  # Uyghur
                  KURMANJI_PROSE):
        assert not rx.search(other), other[:30]
    assert 'ۆ' not in rx.pattern, 'the shared letter is back in the gate; Uyghur writes it too'


def test_every_script_with_a_threshold_of_its_own_has_a_word_list():
    """The run test and the word test must cover the same scripts. Cyrillic is named by its language, so its entry is
    under the script name and `_script_prose` maps every Cyrillic language onto it."""
    named = {n for n, _ in LA.SCRIPTS}
    assert named - set(LA.SCRIPT_FUNC) == set()
    for lang in LA._CYR_LANGS:
        assert LA.SCRIPT_FUNC_RX.get('Cyrillic') is not None
        assert LA._script_prose('дуже добре', 0, 10, lang) is True
    # a one-letter Cyrillic word cannot separate a name from prose: "у" is a preposition and it is
    # also inside UKR_NAME
    assert all(len(w) > 1 for w in LA.SCRIPT_FUNC['Cyrillic'].split())


def test_a_script_without_a_word_list_is_read_exactly_as_before():
    """`_script_prose` answers True for a script it has no list for, so the test never takes away a
    reading it cannot judge."""
    assert LA._script_prose('whatever', 0, 8, 'Chin') is True


# ---- the Ethiopic script writes two languages
#
# The prose in these four strings is invented for this file: one invented community center, invented
# services, and no organization or place that exists.
AMHARIC_PROSE = ('ማዕከላችን በየሳምንቱ ለስደተኛ ቤተሰቦች ነፃ የሕግ ምክር ይሰጣል። አገልግሎቱ ክፍያ የለውም እንዲሁም ስለ የመኖሪያ ሁኔታ '
                 'አንጠይቅም። ቢሮው ከሰኞ እስከ ዓርብ ክፍት ነው እና ሁሉ ሰው መምጣት ይችላል።')
# Tigrinya twice, because the resolution has two halves. The first string has none of the seven
# letters and is named on the WORDS; the second has መቐበሊ, the ordinary word for a reception desk,
# and is named on the LETTER.
TIGRINYA_PROSE = ('ማእከልና ኣብ ነፍሲ ወከፍ ሰሙን ንስደተኛታት ስድራቤታት ነጻ ሕጋዊ ምኽሪ ይህብ። ኣገልግሎት ክፍሊት የብሉን ከምኡውን ብዛዕባ '
                  'ናይ መንበሪ ኩነታት ኣይንሓትትን። ቤት ጽሕፈት ካብ ሰኑይ ክሳብ ዓርቢ ክፉት እዩ ድማ ኩሉ ሰብ ክመጽእ ይኽእል።')
TIGRINYA_LETTERS = ('ናብ መቐበሊ ምጹ። ነርስ ጸቕጢ ደም ብነጻ ትዕቅን። ቤት ጽሕፈት ካብ ሰኑይ ክሳብ ዓርቢ ክፉት እዩ ድማ ኩሉ ሰብ '
                    'ክመጽእ ይኽእል።')


def test_tigrinya_is_told_from_amharic_inside_the_ethiopic_script():
    """Both are written in one range and the SCRIPTS entry is called `Amharic`, and a Tigrinya page
    has no Amharic particle. Both halves of the resolution are exercised: the words on the first
    string and the letters on the second."""
    assert LA.languages_in(TIGRINYA_PROSE, aux=False) == ['Tigrinya']
    assert LA.languages_in(TIGRINYA_LETTERS, aux=False) == ['Tigrinya']
    assert LA.languages_in(AMHARIC_PROSE, aux=False) == ['Amharic'], 'Amharic reads as it did'


def test_the_tigrinya_letters_are_absent_from_amharic():
    """The gate is worth something only if the seven letters really do separate the two.

    They are not in the Amharic alphabet at all, which is why one of them is evidence the way ў is
    evidence of Belarusian, and they are ordinary service vocabulary in Tigrinya rather than a rare
    sign: መቐበሊ is a reception desk and ጸቕጢ is pressure.
    """
    pat = dict(LA.ETHIOPIC)['Tigrinya']
    assert re.search(pat, TIGRINYA_LETTERS)
    assert not re.search(pat, TIGRINYA_PROSE), 'the word half of the test needs a string without them'
    assert not re.search(pat, AMHARIC_PROSE)
    assert not re.search(pat, 'ማስታወቂያ አገልግሎቱ ነፃ ነው ወደ መቀበያው ይምጡ')


def test_a_word_the_two_ethiopic_languages_share_names_neither():
    """Same subtraction CYR_RX makes: ግን is `but` in both, so it names neither."""
    assert 'ግን' in LA.ETH_FUNC['Amharic'] and 'ግን' in LA.ETH_FUNC['Tigrinya']
    assert not LA.ETH_RX['Amharic'].search('ግን')
    assert not LA.ETH_RX['Tigrinya'].search('ግን')
    # and it is still in the union, because naming is a different question from whether the run is
    # a sentence at all
    assert 'ግን' in LA.SCRIPT_FUNC['Amharic'].split()


# ---- two alphabets of one language each, which is a cleaner range than any of the four below
#
# Invented prose. Georgian is beside Armenian because the two ranges are the same kind of evidence.
ARMENIAN_PROSE = ('Մեր կազմակերպությունը ամեն շաբաթ ներգաղթյալ ընտանիքների համար անվճար '
                  'իրավաբանական խորհրդատվություն է տրամադրում, և մենք ձեզ ձեր կարգավիճակի մասին '
                  'չենք հարցնում։')
GEORGIAN_PROSE = ('ჩვენი ორგანიზაცია ყოველ კვირას მიგრანტი ოჯახებისთვის უფასო იურიდიულ '
                  'კონსულტაციას სთავაზობს და ჩვენ არ გეკითხებით თქვენი სტატუსის შესახებ.')


@pytest.mark.parametrize('lang,text', [('Armenian', ARMENIAN_PROSE), ('Georgian', GEORGIAN_PROSE)])
def test_an_alphabet_of_one_language_names_that_language(lang, text):
    """Each of these two ranges is written by one language only, so the range names it."""
    assert LA.languages_in(text, aux=False) == [lang]
    assert lang not in LA.SCRIPT_RUN, 'this script takes the table default, not a number of its own'


@pytest.mark.parametrize('lang,label', [('Armenian', 'Հայերեն'), ('Georgian', 'ქართული')])
def test_a_switcher_label_in_these_scripts_is_not_a_paragraph(lang, label):
    """Rule 7: the autonym on a control is a word, not writing, but it does resolve as a control."""
    assert LA.languages_in('English %s Home About Contact' % label, aux=False) == []
    assert LA._lookup_language(LA.LANG_TOKEN, label) == lang


def test_these_two_scripts_take_the_ordinary_word_boundary():
    """They write no combining vowel signs, so \\b works and SCRIPT_FUNC_EDGE is not needed."""
    for lang in ('Armenian', 'Georgian'):
        assert lang in LA.SCRIPT_FUNC_SPACED and lang not in LA.SCRIPT_FUNC_EDGE
    # both spellings of the Armenian `and`, because a page may write either
    assert 'և' in LA.SCRIPT_FUNC['Armenian'].split()
    assert 'եւ' in LA.SCRIPT_FUNC['Armenian'].split()


# ---- codebook rule 9 inside a script: a conjunction stands in for no verb
#
# Verbless bilingual event subtitles joined by a conjunction: the run clears the length threshold
# and the conjunction clears SCRIPT_FUNC_MIN, but this is not prose. Invented text.
ARMENIAN_SUBTITLES = (
    'Events at the centre. '
    'Graphic Novels from Two Cities  հայկական գրաֆիկական վեպեր Բեյրութից եւ Ստամբուլից  '
    'Board Games Evening  նարդի, թղթախաղ եւ շախմատի պատմությունը Հայաստանում  '
    'Writing Workshop  գրելու աշխատանոց Աննա Գալաչյանի եւ Ալեքսիա Հաթունի ուղեկցութեամբ  '
    'All events are free and open to the public. Doors open at six in the evening.')


def test_a_verbless_bilingual_subtitle_joined_by_a_conjunction_is_not_a_paragraph():
    """Rule 9 in a script: the length test passes, but the only particle is the conjunction."""
    assert LA.languages_in(ARMENIAN_SUBTITLES, aux=False) == ['English']
    pat = dict(LA.SCRIPTS)['Armenian']
    assert LA._longest_run(ARMENIAN_SUBTITLES, pat) >= LA.SCRIPT_RUN_DEFAULT, (
        'the length test has to PASS, or this fixture is testing the wrong gate')
    assert LA._longest_run(ARMENIAN_SUBTITLES, pat, (), 'Armenian') == 0


def test_the_same_line_with_a_verb_in_it_still_counts():
    """The other half of rule 9: a help notice is one clause with a copula, so it counts."""
    notice = ('Հայտարարություն. եթե ձեզ օգնություն է պետք հայերենով, եկեք ընդունարան '
              'երկուշաբթիից ուրբաթ։ Խորհրդատվությունը անվճար է և մենք չենք հարցնում ձեր '
              'ներգաղթի կարգավիճակի մասին։')
    assert LA.languages_in(notice, aux=False) == ['Armenian']
    # and the conjunction is still IN the list, because beside a copula it is evidence of prose
    assert 'և' in LA.SCRIPT_FUNC['Armenian'].split()


@pytest.mark.parametrize('script', sorted(LA.SCRIPT_CONNECTIVE))
def test_a_coordinator_alone_never_clears_the_script_paragraph_test(script):
    """A window with one coordinator alone fails; adding one qualifying particle makes it pass."""
    conj = LA.SCRIPT_CONNECTIVE[script].split()[0]
    qualifying = sorted(set(LA.SCRIPT_FUNC[script].split())
                        - set(LA.SCRIPT_CONNECTIVE[script].split()))
    assert qualifying, '%s has no qualifying particle left, so the class is too wide' % script
    alone = ' %s ' % conj
    assert LA._script_prose(alone, 0, len(alone), script) is False, script
    with_one = ' %s %s ' % (conj, qualifying[0])
    assert LA._script_prose(with_one, 0, len(with_one), script) is True, script


def test_every_coordinator_is_a_word_of_the_list_it_is_subtracted_from():
    """A coordinator missing from its SCRIPT_FUNC entry is a typo that silently subtracts nothing."""
    for script, words in LA.SCRIPT_CONNECTIVE.items():
        have = set(LA.SCRIPT_FUNC[script].split())
        missing = [w for w in words.split() if w not in have]
        assert missing == [], (script, missing)


def test_the_class_is_coordinators_and_not_the_whole_grammar():
    """Widening the class has to be deliberate.

    Complementizers and causal subordinators remain qualifying, because they introduce a clause and
    so are evidence of a verb. Burmese has no coordinator: its list is sentence-final verb markers.
    """
    assert 'Burmese' not in LA.SCRIPT_CONNECTIVE
    for w in ('因为', '因為'):
        assert w in LA.SCRIPT_FUNC['Chinese'].split()
        assert w not in LA.SCRIPT_CONNECTIVE['Chinese'].split()
    for w in ('和', '或'):
        assert w in LA.SCRIPT_CONNECTIVE['Chinese'].split()
    # a copula, a pronoun and a case marker are qualifying
    assert 'է' not in LA.SCRIPT_CONNECTIVE['Armenian'].split()
    assert 'არის' not in LA.SCRIPT_CONNECTIVE['Georgian'].split()
    assert 'ኣብ' not in LA.SCRIPT_CONNECTIVE['Amharic'].split()


# ---- four Brahmic ranges that are their own proof, like Khmer and Thai
#
# Invented prose in two shapes: a paragraph and a help notice.
BRAHMIC = {
    'Punjabi': ('ਸਾਡੀ ਸੰਸਥਾ ਹਰ ਹਫ਼ਤੇ ਪਰਵਾਸੀ ਪਰਿਵਾਰਾਂ ਨੂੰ ਮੁਫ਼ਤ ਕਾਨੂੰਨੀ ਸਲਾਹ ਦਿੰਦੀ ਹੈ ਅਤੇ ਅਸੀਂ ਤੁਹਾਨੂੰ '
                'ਕਿਸੇ ਵੀ ਹਾਲਤ ਬਾਰੇ ਨਹੀਂ ਪੁੱਛਦੇ।',
                'ਜੇ ਤੁਹਾਨੂੰ ਮਦਦ ਦੀ ਲੋੜ ਹੈ ਤਾਂ ਸੋਮਵਾਰ ਤੋਂ ਸ਼ੁੱਕਰਵਾਰ ਤੱਕ ਆਓ ਅਤੇ ਅਸੀਂ ਕੋਈ ਫ਼ੀਸ ਨਹੀਂ ਲੈਂਦੇ।'),
    'Gujarati': ('અમારી સંસ્થા દર અઠવાડિયે સ્થળાંતરિત પરિવારો માટે મફત કાનૂની સલાહ આપે છે અને અમે તમને '
                 'કોઈ પણ સ્થિતિ વિશે પૂછતા નથી।',
                 'જો તમને મદદની જરૂર હોય તો સોમવારથી શુક્રવાર સુધી આવો અને અમે કોઈ ફી લેતા નથી।'),
    'Tamil': ('எங்கள் அமைப்பு ஒவ்வொரு வாரமும் குடிபெயர்ந்த குடும்பங்களுக்கு இலவச சட்ட ஆலோசனை '
              'வழங்குகிறது மற்றும் உங்கள் நிலை பற்றி நாங்கள் கேட்பதில்லை.',
              'உங்களுக்கு உதவி தேவைப்பட்டால் திங்கள் முதல் வெள்ளி வரை வாருங்கள், இந்த ஆலோசனை இலவசம்.'),
    'Telugu': ('మా సంస్థ ప్రతి వారం వలస కుటుంబాల కోసం ఉచిత న్యాయ సలహా ఇస్తుంది మరియు మీ స్థితి గురించి '
               'మేము అడగము.',
               'మీకు సహాయం అవసరమైతే సోమవారం నుండి శుక్రవారం వరకు రండి, ఈ సలహా ఉచితం కానీ సమయం కావాలి.'),
}


@pytest.mark.parametrize('lang', sorted(BRAHMIC))
def test_a_brahmic_range_is_its_own_proof_of_the_language(lang):
    """Each range is written by one language of this vocabulary, so the range names it. The
    notice matters because the identifier wants two 140-character sentences and a notice has none."""
    para, notice = BRAHMIC[lang]
    assert LA.languages_in(para, aux=False) == [lang]
    assert LA.languages_in(notice, aux=False) == [lang]


@pytest.mark.parametrize('lang', sorted(BRAHMIC))
def test_the_new_brahmic_scripts_are_held_to_the_paragraph_standard(lang):
    """Rule 7 at the default threshold: a label row is under it and a sentence is over it."""
    assert lang not in LA.SCRIPT_RUN, 'this script must take the default, not a number of its own'
    para = BRAHMIC[lang][0]
    pat = dict(LA.SCRIPTS)[lang]
    assert LA._longest_run(para, pat, (), lang) >= LA.SCRIPT_RUN_DEFAULT
    label = {'Punjabi': 'ਪੰਜਾਬੀ', 'Gujarati': 'ગુજરાતી', 'Tamil': 'தமிழ்', 'Telugu': 'తెలుగు'}[lang]
    assert LA.languages_in('English %s Home About Contact' % label, aux=False) == []


def test_the_four_new_scripts_carry_a_word_list_matched_on_their_own_edge():
    """These scripts write combining vowel signs, so their word lists match on the script's range,
    not on \\b."""
    for lang in BRAHMIC:
        assert lang in LA.SCRIPT_FUNC and lang in LA.SCRIPT_FUNC_EDGE
        para = BRAHMIC[lang][0]
        assert LA.SCRIPT_FUNC_RX[lang].search(para), lang


# ---- the Bengali script writes two languages, and the letter that separates them is the r
#
# Invented prose.
BENGALI_PROSE = ('আমাদের সংস্থা প্রতি সপ্তাহে অভিবাসী পরিবারের জন্য বিনামূল্যে আইনি পরামর্শ দেয়। '
                 'পরামর্শ বিনামূল্যে এবং আমরা আপনার অবস্থা সম্পর্কে কিছু জিজ্ঞাসা করি না।')
ASSAMESE_PROSE = ('আমাৰ সংস্থাই প্ৰতি সপ্তাহত প্ৰব্ৰজনকাৰী পৰিয়ালৰ বাবে বিনামূলীয়া আইনী পৰামৰ্শ দিয়ে। '
                  'পৰামৰ্শ বিনামূলীয়া আৰু আমি আপোনাক অৱস্থাৰ বিষয়ে একো নুসুধোঁ।')


def test_assamese_is_told_from_bengali_inside_the_bengali_script():
    """An Assamese page too short for the identifier must not read as Bengali."""
    assert LA.languages_in(BENGALI_PROSE, aux=False) == ['Bengali'], 'Bengali reads as it did'
    assert LA.languages_in(ASSAMESE_PROSE, aux=False) == ['Assamese']


def test_the_assamese_letter_is_the_r_and_not_the_w():
    """ৰ is the consonant r, frequent in Assamese, and Bengali writes র instead. ৱ is excluded:
    Bengali writes it in transliterated names, and no Assamese passage has ৱ without ৰ."""
    pat = dict(LA.BENGALI)['Assamese']
    assert pat == 'ৰ' and 'ৱ' not in pat
    assert len(re.findall(pat, ASSAMESE_PROSE)) >= 5, 'the letter has to be frequent, not rare'
    assert not re.search(pat, BENGALI_PROSE)


def test_the_words_the_two_bengali_script_languages_share_name_neither():
    """Words both languages use are subtracted from each side and kept in the shared list."""
    shared = sorted(w for w, n in LA._BEN_ALL.items() if n > 1)
    assert len(shared) >= 4, shared
    for w in shared:
        assert not LA.BEN_RX['Bengali'].search(w) and not LA.BEN_RX['Assamese'].search(w), w
        assert w in LA.SCRIPT_FUNC['Bengali'].split(), w


def test_the_bengali_entry_keeps_every_word_it_held():
    """The entry is a union, and dropping a word would silently narrow rule 7 in this script."""
    held = 'এবং এর করে থেকে জন্য আমরা আমাদের এই তার না যে হয় আছে সঙ্গে সব'.split()
    now = set(LA.SCRIPT_FUNC['Bengali'].split())
    assert [w for w in held if w not in now] == []


def test_bengali_falls_back_to_the_reading_it_had_before():
    assert LA._bengali_language('নমস্কার কেন্দ্র') == 'Bengali'
    assert LA._bengali_language('') == 'Bengali'


# ---- Devanagari writes three languages
#
# Invented prose.
HINDI_PROSE = ('हमारी संस्था हर सप्ताह प्रवासी परिवारों को निःशुल्क कानूनी सलाह देती है। यह सेवा नहीं '
               'बदलती और हम किसी से उसकी स्थिति के बारे में नहीं पूछते हैं।')
NEPALI_PROSE = ('हाम्रो संस्थाले हरेक हप्ता आप्रवासी परिवारहरूलाई निःशुल्क कानुनी सल्लाह दिन्छ। सल्लाह '
                'निःशुल्क छ र हामी तपाईंलाई अवस्थाबारे सोध्दैनौं, कार्यालय बिहानदेखि साँझसम्म खुला छ।')
MARATHI_PROSE = ('आमच्या संस्थेत दर आठवड्याला स्थलांतरित कुटुंबांना मोफत कायदेशीर सल्ला दिला जातो. सल्ला '
                 'मोफत आहे आणि आम्ही तुम्हाला तुमच्या स्थितीबद्दल विचारत नाही, कार्यालय सदैव उघडे असते.')


def test_nepali_and_marathi_are_told_from_hindi_inside_devanagari():
    """A Nepali or Marathi page must not be reported as Hindi."""
    assert LA.languages_in(HINDI_PROSE, aux=False) == ['Hindi'], 'Hindi reads as it did'
    assert LA.languages_in(NEPALI_PROSE, aux=False) == ['Nepali']
    assert LA.languages_in(MARATHI_PROSE, aux=False) == ['Marathi']


def test_the_devanagari_words_separate_the_three_with_room():
    """The bar is two distinct words and strictly more than any other language, so the margins are
    pinned, not only the classification."""
    for text, want in ((HINDI_PROSE, 'Hindi'), (NEPALI_PROSE, 'Nepali'), (MARATHI_PROSE, 'Marathi')):
        score = {k: len({m.group(0) for m in rx.finditer(text)}) for k, rx in LA.DEV_RX.items()}
        best = max(score, key=score.get)
        assert best == want and score[best] >= 2, (want, score)
        assert score[best] > sorted(score.values())[-2], (want, score)


def test_devanagari_falls_back_to_the_reading_it_had_before():
    """Below the bar the answer is Hindi, so the resolution never returns nothing."""
    assert LA._devanagari_language('नमस्ते केंद्र') == 'Hindi'
    assert LA._devanagari_language('') == 'Hindi'


def test_a_devanagari_word_test_is_not_a_fragment_test():
    """A Devanagari vowel sign is a combining mark, not `\\w`, so `\\bका\\b` misses `का` alone and
    matches the start of `कार्यक्रम`. Both directions are checked.
    """
    assert LA.SCRIPT_FUNC_RX['Hindi'].search(' का '), 'the word standing alone has to match'
    assert not LA.SCRIPT_FUNC_RX['Hindi'].search('कार्यक्रम कार्यालय'), 'and a fragment must not'
    # ordinary Hindi words that \b cannot match
    for w in ('है', 'हैं', 'के', 'की', 'में', 'से', 'नहीं'):
        assert LA.SCRIPT_FUNC_RX['Hindi'].search(' %s ' % w), w
        assert not re.search(r'\b(?:%s)\b' % re.escape(w), ' %s ' % w), (
            '%s is matchable under \\b after all, so the note above SCRIPT_FUNC_EDGE is wrong' % w)


def test_the_devanagari_entry_keeps_every_word_it_held():
    """The entry is the union of DEV_FUNC and the shared connectives; dropping a word would silently
    narrow rule 7 in this script."""
    held = 'है हैं के की का को में से और पर यह वह हम आप नहीं कि लिए हुए था थे'.split()
    now = set(LA.SCRIPT_FUNC['Hindi'].split())
    assert [w for w in held if w not in now] == []


def test_ethiopic_falls_back_to_the_reading_it_had_before():
    """`Amharic` is the SCRIPTS entry for Ethiopic, so it is the fallback."""
    assert LA._ethiopic_language('ሰላም ማዕከል') == 'Amharic'
    assert LA._ethiopic_language('') == 'Amharic'


# ---- F1: the document the server sent settles authored against widget
def test_a_locale_address_under_a_widget_is_the_widgets_even_server_confirmed():
    """Rule 28: a Google widget cannot put its output in the server's response, so a server-sent
    page at /es is published text. Google run on the server (Granicus) is recognized by its
    address, ?lang_update=<ticks>, and remains machine_translate."""
    widget_made = [LA.Evidence('translated_page', 'https://x.org/es', 'texto', 'Spanish')]
    server_sent = [LA.Evidence('translated_page', 'https://x.org/es', 'texto', 'Spanish',
                               server_html=True)]
    granicus = [LA.Evidence('translated_page',
                            'https://x.org/home?lang_update=639212242815969751',
                            'texto', 'Spanish', server_html=True)]
    own_page = [LA.Evidence('translated_page', 'https://x.org/servicios', 'texto', 'Spanish',
                            server_html=True)]
    assert LA.classification_for(widget_made, 'Google Translate') == 'machine_translate'
    assert LA.classification_for(server_sent, 'Google Translate') == 'true_multilingual'
    assert LA.classification_for(granicus, 'Google Translate') == 'machine_translate'
    assert LA.classification_for(own_page, 'Google Translate') == 'true_multilingual'
    assert LA.counted_evidence(server_sent, 'Google Translate') == []
    assert LA.counted_evidence(own_page, 'Google Translate') == own_page


def test_no_vendors_server_document_proves_authorship_at_a_locale_address():
    """Rule 28 decides by behavior, not vendor name: a page the server sends at the site's own
    locale address is published text, whichever widget or proxy is installed."""
    server_sent = [LA.Evidence('translated_page', 'https://x.org/es', 'texto', 'Spanish',
                               server_html=True)]
    for vendor in tuple(LA.CLIENT_SIDE_WIDGET) + ('Weglot', 'Localize', 'Bablic', 'Smartling'):
        want = 'true_multilingual'
        assert LA.classification_for(server_sent, vendor) == want, vendor


def test_server_confirmation_is_what_makes_a_notice_under_a_widget_authored():
    """A server-sent Spanish notice under a Google widget is authored, but rule 3 records a notice
    without counting it."""
    frag = [LA.Evidence('inline_text', 'https://x.org/', 'aviso', 'Spanish', server_html=True)]
    assert LA.authorship_of(frag[0], 'Google Translate') == LA.AUTHOR_AUTHORED
    assert LA.sufficiency_of(frag[0]) == LA.SUFF_NOTICE
    assert LA.classification_for(frag, 'Google Translate') == 'machine_translate'
    assert LA.classification_for(frag * 2, 'Google Translate') == 'machine_translate'
    assert LA.classification_for(frag, '') == 'english_only'
    # rule 13 drops an archive page before the widget question is reached
    old = [LA.Evidence('translated_page', 'https://x.org/category/past_events/', 'q', 'German',
                       server_html=True)]
    assert LA.counted_evidence(old, 'Google Translate') == []
    assert LA.classification_for(old, '') == 'english_only'


def test_a_stored_row_written_before_this_field_existed_still_reads():
    """Evidence read back from JSON is a dict, and an older row has no server_html key."""
    old_row = {'mechanism': 'translated_page', 'url': 'https://x.org/es', 'quote': 'texto',
               'language': 'Spanish'}
    assert LA._ev_server(old_row) is False
    assert LA.classification_for([old_row], 'Google Translate') == 'machine_translate'
    assert LA._ev_server(dict(old_row, server_html=True)) is True
    # rule 28: a server-sent page at the site's own /es is published, whatever widget is present
    assert (LA.classification_for([dict(old_row, server_html=True)], 'Google Translate')
            == 'true_multilingual')
    own = dict(old_row, url='https://x.org/servicios', server_html=True)
    assert LA.classification_for([own], 'Google Translate') == 'true_multilingual'


def test_a_cyrillic_finding_is_quoted_from_the_cyrillic():
    """A Cyrillic reading is reported under its language while SCRIPTS holds the script, so the
    quote has to be found by language, not fall back to the English opening of the page."""
    page = ('Event name: Event Date: Sun, Jun 14th, 2026 Event Details: Children Day, a round '
            'robin of activities for the whole family at the hall. '
            + 'Наша громада запрошує дітей та батьків на святкування, і всі заняття безкоштовні.')
    q = LA._quote(page, 'Ukrainian')
    assert 'Наша громада' in q
    assert not q.startswith('Event name')
    # other scripts: the quote is taken at the run, not at the top of the page
    english = 'Welcome to our center. We hold classes for the whole family every week of the year. '
    zh = LA._quote(english * 2 + '我们是一个非营利社区组织，为社区服务。' * 2, 'Chinese')
    assert '我们是一个非营利社区组织' in zh and not zh.startswith('Welcome to our center')


# ------------------------------------------------- the two-axis model
# Authorship and sufficiency are recorded separately and the class is derived from them. Known-answer
# cases for each axis and for the table that joins them.


def test_authorship_names_who_produced_the_text():
    """The four authorship values."""
    # nothing client-side is present, so only the site can have written it
    own = LA.Evidence('inline_text', 'https://x.org/servicios', 'aviso', 'Spanish')
    assert LA.authorship_of(own, '') == LA.AUTHOR_AUTHORED
    # at a locale address the route outranks server confirmation: the vendor may serve its output
    # from the server
    confirmed = LA.Evidence('translated_page', 'https://x.org/es', 'texto', 'Spanish',
                            server_html=True)
    assert LA.authorship_of(confirmed, 'Google Translate') == LA.AUTHOR_CLIENT_WIDGET
    # at an ordinary address the confirmation decides
    ordinary = LA.Evidence('translated_page', 'https://x.org/servicios', 'texto', 'Spanish',
                           server_html=True)
    assert LA.authorship_of(ordinary, 'Google Translate') == LA.AUTHOR_AUTHORED
    # under a vendor that can be deployed as a proxy the response settles nothing
    assert LA.authorship_of(confirmed, 'Weglot') == LA.AUTHOR_CLIENT_WIDGET
    # a CMS marker in the server document: rule 11's question, not the widget's
    plugin = LA.Evidence('translated_page', 'https://x.org/es', 'texto', 'Spanish',
                         server_plugin=True)
    assert LA.authorship_of(plugin, 'ConveyThis') == LA.AUTHOR_SERVER_PLUGIN
    assert LA.authorship_of(plugin, '') == LA.AUTHOR_SERVER_PLUGIN
    # a translation proxy is Google Translate's output served from Google's host, not a plugin
    for u in ('https://x-org.translate.goog/services', 'https://x.org/page?_x_tr_sl=en'):
        proxy = LA.Evidence('translated_page', u, 'texto', 'Spanish')
        assert LA.authorship_of(proxy, 'Google Translate') == LA.AUTHOR_CLIENT_WIDGET
        assert LA.authorship_of(proxy, '') == LA.AUTHOR_CLIENT_WIDGET
    # a locale address under a widget, without server confirmation
    mirror = LA.Evidence('translated_page', 'https://x.org/es', 'texto', 'Spanish')
    assert LA.authorship_of(mirror, 'Google Translate') == LA.AUTHOR_CLIENT_WIDGET
    # a control the widget rendered shows only the widget working
    ctrl = LA.Evidence('language_control', 'https://x.org/', 'texto', 'Spanish')
    assert LA.authorship_of(ctrl, 'Google Translate') == LA.AUTHOR_CLIENT_WIDGET
    assert LA.authorship_of(ctrl, '') == LA.AUTHOR_AUTHORED
    # no language named, no authorship
    marker = LA.Evidence('translation_plugin', 'https://x.org/', 'wpml', '')
    assert LA.authorship_of(marker, '') == LA.AUTHOR_NONE
    assert LA.authorship_of(marker, 'Google Translate') == LA.AUTHOR_NONE


def test_a_recorded_authorship_is_not_derived_again():
    """A stored authorship is read back, not re-derived from a page that may have changed."""
    e = LA.Evidence('translated_page', 'https://x.org/es', 'texto', 'Spanish',
                    authorship=LA.AUTHOR_AUTHORED, sufficiency=LA.SUFF_PAGE)
    assert LA.authorship_of(e, 'Google Translate') == LA.AUTHOR_AUTHORED
    assert LA.sufficiency_of(e) == LA.SUFF_PAGE
    # a row without the fields is derived
    old_row = {'mechanism': 'translated_page', 'url': 'https://x.org/es', 'quote': 'texto',
               'language': 'Spanish'}
    assert LA.authorship_of(old_row, 'Google Translate') == LA.AUTHOR_CLIENT_WIDGET
    assert LA.sufficiency_of(old_row) == LA.SUFF_PAGE


def test_the_ladder_is_ordered_the_way_its_names_say():
    assert LA.SUFF_NONE < LA.SUFF_TOKEN < LA.SUFF_NOTICE < LA.SUFF_PAGE < LA.SUFF_SECTION
    assert LA.SUFFICIENCY_COUNTS == LA.SUFF_PAGE   # rule 3
    assert set(LA.SUFFICIENCY_NAMES) == {0, 1, 2, 3, 4}


def test_each_rung_of_the_ladder_from_synthetic_text_at_known_coverage():
    """The rung uses the crawl's own coverage cut: `translated_page` at or above PAGE_COVERAGE,
    `inline_text` below it."""
    es = ('Nuestros servicios para la comunidad son gratuitos. Ofrecemos informacion y recursos '
          'para las familias que necesitan ayuda con este proceso, y todos pueden hacer una cita. ')
    en = ('Our office provides free legal help to immigrant families across the county every day of '
          'the week. Call us to make an appointment with a caseworker today. ')

    # level 3, a page: the page is substantially written in the language
    assert LA.language_coverage(es * 3, 'Spanish') >= LA.PAGE_COVERAGE
    page = LA.Evidence('translated_page', 'https://x.org/servicios', es[:60], 'Spanish')
    assert LA.sufficiency_of(page) == LA.SUFF_PAGE

    # level 2, a notice: a grammatical passage inside a page that is otherwise English
    assert LA.language_coverage(en * 9 + es, 'Spanish') < LA.PAGE_COVERAGE
    assert _non_english(en * 9 + es) == ['Spanish']          # and it still passes detection
    notice = LA.Evidence('inline_text', 'https://x.org/services/', es[:60], 'Spanish')
    assert LA.sufficiency_of(notice) == LA.SUFF_NOTICE

    # level 1, a token: a name, slogan or list title; it fails the function-word gate
    assert LA.languages_in('Taller de Arte') == []
    assert LA.languages_in('Bienvenidos! Welcome to our center.') == []
    token = LA.Evidence('inline_text', 'https://x.org/programs/', 'Taller de Arte', 'Spanish',
                        sufficiency=LA.SUFF_TOKEN)
    assert LA.sufficiency_of(token) == LA.SUFF_TOKEN

    # level 0, none: a plugin marker names no language
    assert LA.sufficiency_of(LA.Evidence('translation_plugin', 'https://x.org/', 'wpml', '')) \
        == LA.SUFF_NONE

    # level 4, a section: two pages in ONE language, or a locale tree the site advertises
    two = [LA.Evidence('translated_page', f'https://x.org/{p}', es[:60], 'Spanish')
           for p in ('servicios', 'recursos')]
    assert LA.sufficiency_summary(two) == LA.SUFF_SECTION
    assert LA.sufficiency_summary(two[:1]) == LA.SUFF_PAGE
    mixed = [two[0], LA.Evidence('translated_page', 'https://x.org/nos-services', 'texte', 'French')]
    assert LA.sufficiency_summary(mixed) == LA.SUFF_PAGE  # one page each is a section in neither
    assert LA.sufficiency_summary(two[:1], advertised_roots=2) == LA.SUFF_SECTION
    # a declaration with nothing found behind it cannot lift the reading on its own
    assert LA.sufficiency_summary([notice], advertised_roots=2) == LA.SUFF_NOTICE


# Every cell of the derivation, written out rather than computed, so that the table here and the
# table in `class_for` have to be compared by a person and cannot agree by construction.
# (authorship, sufficiency, widget present) -> class
DERIVATION_TABLE = [
    (LA.AUTHOR_AUTHORED, 0, False, 'english_only'),
    (LA.AUTHOR_AUTHORED, 0, True, 'machine_translate'),
    (LA.AUTHOR_AUTHORED, 1, False, 'english_only'),
    (LA.AUTHOR_AUTHORED, 1, True, 'machine_translate'),
    (LA.AUTHOR_AUTHORED, 2, False, 'english_only'),        # rule 3: a notice does not count
    (LA.AUTHOR_AUTHORED, 2, True, 'machine_translate'),
    (LA.AUTHOR_AUTHORED, 3, False, 'true_multilingual'),
    (LA.AUTHOR_AUTHORED, 3, True, 'true_multilingual'),
    (LA.AUTHOR_AUTHORED, 4, False, 'true_multilingual'),
    (LA.AUTHOR_AUTHORED, 4, True, 'true_multilingual'),
    (LA.AUTHOR_SERVER_PLUGIN, 0, False, 'english_only'),
    (LA.AUTHOR_SERVER_PLUGIN, 0, True, 'machine_translate'),
    (LA.AUTHOR_SERVER_PLUGIN, 1, False, 'english_only'),
    (LA.AUTHOR_SERVER_PLUGIN, 1, True, 'machine_translate'),
    (LA.AUTHOR_SERVER_PLUGIN, 2, False, 'english_only'),
    (LA.AUTHOR_SERVER_PLUGIN, 2, True, 'machine_translate'),
    (LA.AUTHOR_SERVER_PLUGIN, 3, False, 'true_multilingual'),
    (LA.AUTHOR_SERVER_PLUGIN, 3, True, 'true_multilingual'),
    (LA.AUTHOR_SERVER_PLUGIN, 4, False, 'true_multilingual'),
    (LA.AUTHOR_SERVER_PLUGIN, 4, True, 'true_multilingual'),
    # client_widget with no widget cannot occur, but every cell is defined
    (LA.AUTHOR_CLIENT_WIDGET, 0, False, 'english_only'),
    (LA.AUTHOR_CLIENT_WIDGET, 0, True, 'machine_translate'),
    (LA.AUTHOR_CLIENT_WIDGET, 1, False, 'english_only'),
    (LA.AUTHOR_CLIENT_WIDGET, 1, True, 'machine_translate'),
    (LA.AUTHOR_CLIENT_WIDGET, 2, False, 'english_only'),
    (LA.AUTHOR_CLIENT_WIDGET, 2, True, 'machine_translate'),
    (LA.AUTHOR_CLIENT_WIDGET, 3, False, 'english_only'),
    (LA.AUTHOR_CLIENT_WIDGET, 3, True, 'machine_translate'),
    (LA.AUTHOR_CLIENT_WIDGET, 4, False, 'english_only'),
    (LA.AUTHOR_CLIENT_WIDGET, 4, True, 'machine_translate'),
    # `unknown_widget`: a control was drawn, nothing could name it, and no non-English text was
    # found. Every cell equals the `none` cell on purpose: an unnamed control says nothing about a
    # second language, so it may not move a class. The `widget=True` cells cannot arise, because
    # `authorship_summary` refuses the value whenever a vendor was named.
    (LA.AUTHOR_UNKNOWN_WIDGET, 0, False, 'english_only'),
    (LA.AUTHOR_UNKNOWN_WIDGET, 0, True, 'machine_translate'),
    (LA.AUTHOR_UNKNOWN_WIDGET, 1, False, 'english_only'),
    (LA.AUTHOR_UNKNOWN_WIDGET, 1, True, 'machine_translate'),
    (LA.AUTHOR_UNKNOWN_WIDGET, 2, False, 'english_only'),
    (LA.AUTHOR_UNKNOWN_WIDGET, 2, True, 'machine_translate'),
    (LA.AUTHOR_UNKNOWN_WIDGET, 3, False, 'english_only'),
    (LA.AUTHOR_UNKNOWN_WIDGET, 3, True, 'machine_translate'),
    (LA.AUTHOR_UNKNOWN_WIDGET, 4, False, 'english_only'),
    (LA.AUTHOR_UNKNOWN_WIDGET, 4, True, 'machine_translate'),
    (LA.AUTHOR_NONE, 0, False, 'english_only'),
    (LA.AUTHOR_NONE, 0, True, 'machine_translate'),
    (LA.AUTHOR_NONE, 1, False, 'english_only'),
    (LA.AUTHOR_NONE, 1, True, 'machine_translate'),
    (LA.AUTHOR_NONE, 2, False, 'english_only'),
    (LA.AUTHOR_NONE, 2, True, 'machine_translate'),
    (LA.AUTHOR_NONE, 3, False, 'english_only'),
    (LA.AUTHOR_NONE, 3, True, 'machine_translate'),
    (LA.AUTHOR_NONE, 4, False, 'english_only'),
    (LA.AUTHOR_NONE, 4, True, 'machine_translate'),
]


@pytest.mark.parametrize('authorship,sufficiency,widget,want', DERIVATION_TABLE,
                         ids=[f'{p}-{s}-{"widget" if w else "no widget"}'
                              for p, s, w, _ in DERIVATION_TABLE])
def test_the_derivation_table_exhaustively(authorship, sufficiency, widget, want):
    assert LA.class_for(authorship, sufficiency, widget=widget) == want


def test_the_derivation_covers_every_value_of_both_axes():
    """The table has to cover the whole space."""
    assert {(p, s, w) for p, s, w, _ in DERIVATION_TABLE} == {
        (p, s, w) for p in LA.AUTHORSHIP_ORDER for s in LA.SUFFICIENCY_NAMES for w in (False, True)}


def test_rule_six_is_the_one_thing_outside_the_two_axes():
    """A widget whose advertised route comes back in English makes the site english_only. It is
    a fact about a route, not about evidence, so it is outside the table."""
    assert LA.class_for(LA.AUTHOR_NONE, LA.SUFF_NONE, widget=True,
                        route_was_english=True) == 'english_only'
    assert LA.class_for(LA.AUTHOR_NONE, LA.SUFF_NONE, widget=True) == 'machine_translate'
    # it cannot take a reading away: a site that counted is still true_multilingual
    assert LA.class_for(LA.AUTHOR_AUTHORED, LA.SUFF_PAGE, widget=True,
                        route_was_english=True) == 'true_multilingual'


def test_the_per_language_breakdown_keeps_two_languages_apart():
    """Authored Spanish beside widget-made Vietnamese: the classification counts only the Spanish, and the
    breakdown still shows the Vietnamese."""
    ev = [LA.Evidence('inline_text', 'https://x.org/services/immigration/', 'aviso', 'Spanish',
                      server_html=True),
          LA.Evidence('translated_page', 'https://x.org/vi', 'noi dung', 'Vietnamese')]
    assert LA.language_summary(ev, 'Google Translate') == {
        'Spanish': {'authorship': LA.AUTHOR_AUTHORED, 'sufficiency': LA.SUFF_NOTICE},
        'Vietnamese': {'authorship': LA.AUTHOR_CLIENT_WIDGET, 'sufficiency': LA.SUFF_NONE}}
    assert LA.authorship_summary(ev, 'Google Translate') == LA.AUTHOR_AUTHORED
    assert [e.language for e in LA.counted_evidence(ev, 'Google Translate')] == ['Spanish']
    # the site's own, but a notice: recorded, not enough for true_multilingual
    assert LA.classification_for(ev, 'Google Translate') == 'machine_translate'
    # with no widget in the page both are the site's own, and both are counted
    assert LA.language_summary(ev, '') == {
        'Spanish': {'authorship': LA.AUTHOR_AUTHORED, 'sufficiency': LA.SUFF_NOTICE},
        'Vietnamese': {'authorship': LA.AUTHOR_AUTHORED, 'sufficiency': LA.SUFF_PAGE}}


def test_a_community_house_notice_is_authored_under_a_widget():
    """A Spanish notice in the server's response, which a Google widget cannot reach, is authored
    and level 2. Rule 3 counts pages, so the site remains machine_translate."""
    ev = [LA.Evidence('inline_text', 'https://example.org/services/immigration/',
                      'Si su DACA vence pronto, comuniquese con nuestra oficina para renovarlo',
                      'Spanish', server_html=True)]
    assert LA.authorship_of(ev[0], 'Google Translate') == LA.AUTHOR_AUTHORED
    assert LA.sufficiency_of(ev[0]) == LA.SUFF_NOTICE
    assert LA.counted_evidence(ev, 'Google Translate') == ev
    # authored and counted, but under rule 3 a notice is not a page
    assert LA.classification_for(ev, 'Google Translate') == 'machine_translate'


def test_an_arts_centres_workshop_title_is_a_token_and_carries_nothing():
    """A workshop title in a card list is authored but level 1. The chrome-list rule and the
    function-word gate keep it from becoming evidence at all."""
    ev = [LA.Evidence('inline_text', 'https://x.org/programs/', 'Taller de Arte para Jovenes',
                      'Spanish', server_html=True, sufficiency=LA.SUFF_TOKEN)]
    assert LA.authorship_of(ev[0], 'Google Translate') == LA.AUTHOR_AUTHORED
    assert LA.sufficiency_of(ev[0]) == LA.SUFF_TOKEN
    assert LA.classification_for(ev, 'Google Translate') == 'machine_translate'
    # the gates that keep it off the evidence list
    assert LA.languages_in('Taller de Arte para Jovenes') == []
    assert LA.CHROME_LIST_MIN_ITEMS == 3 and LA.CHROME_LIST_SHARE == 0.8


# ------------------------------------------------------ walls and placeholders
# Each case pins a class: a pattern that would turn a live site unreachable, the length gate that
# separates a placeholder from a page, and the three rejected candidate patterns.


def _padded(head, body, want=1700):
    """A home read that opens with `head`, with `body` repeated to an ordinary home-read length."""
    out = head + body
    while len(out) < want:
        out += ' ' + body
    return out


# A live page whose `sparked by` contains `parked by`.
SPARKED = ('Our journey began in 2004, sparked by a simple yet powerful desire to welcome our '
           'neighbours. We run free legal clinics, English classes and a food pantry, and every '
           'programme is open to anyone in the county who needs it. Our staff speak with families '
           'every week about housing, schools and work, and we accompany them to appointments.')


def test_sparked_by_is_not_a_parked_domain():
    """The parked pattern needs a word boundary, or it matches inside `sparked by`."""
    assert LA.PARKED_RX.search(SPARKED) is None
    assert LA.is_parked(SPARKED) is False
    # the intended wording matches
    assert LA.PARKED_RX.search('This page is parked free courtesy of the registrar.') is not None
    assert LA.is_parked('Parked by the registrar. This domain has no website.') is True


PARKED_PAGE_CASES = [
    ('a registrar sales page', 'This domain is for sale. Inquire about this domain today.', True),
    ('a parking service', 'This webpage was generated by the domain owner using Sedoparking', True),
    # P3
    ('a domain parked at a registrar',
     'This domain is currently parked at gkg.net The domain EXAMPLEORG.ORG has been registered '
     'but currently does not have a website.', True),
    # P2
    ('a domain bound to no site',
     "Create a Website This domain isn't connected to a site If this domain is yours, head to the "
     'Domains page in your Wix dashboard.', True),
    # P1
    ('a builder placeholder',
     'example.org is coming soon This domain is managed at', True),
    ('an ordinary page', 'Welcome to our community center. We offer free legal help and ESL classes.',
     False),
]


@pytest.mark.parametrize('name,text,want', PARKED_PAGE_CASES, ids=[c[0] for c in PARKED_PAGE_CASES])
def test_a_placeholder_is_not_the_site(name, text, want):
    assert LA.is_parked(text) is want


def test_a_captcha_on_a_contact_form_is_not_a_wall():
    """A reCAPTCHA notice on a contact form of a substantial page does not make it unreachable."""
    live = _padded('Contact us. ',
                   'Send us a message and a caseworker will call you back within two working days. '
                   'This form is protected by reCAPTCHA and the Google Privacy Policy and Terms of '
                   'Service apply. Our office is open Monday to Friday, and walk-in hours for '
                   'immigration questions are on Wednesday afternoons.')
    assert len(live) >= LA.PAGE_IS_SUBSTANTIAL
    assert LA.is_wall(live) is False
    # the wording decides on a page with nothing else
    assert LA.is_wall('Please complete the captcha to continue') is True


def test_a_challenge_interstitial_is_still_a_wall():
    """Older and newer challenge wordings of the same vendors."""
    assert LA.is_wall('Just a moment... Checking your browser before accessing') is True
    assert LA.is_wall(
        'philanthropy.org Performing security verification This website uses a security service to '
        'protect against malicious bots. This page is displayed while the website verifies you are '
        'not a bot. Ray ID: a1f914a53cf5e826') is True
    assert LA.is_wall('Before we continue... Press & Hold to confirm you are a human (and not a '
                      'bot). Reference ID 735deeaa-8668-11f1-a050-e4d3376c8350') is True
    # a challenge that resolved in the same read and left the real page behind it
    resolved = _padded('Checking the site connection security. This page requires cookies to be '
                       'enabled in your browser settings. ',
                       'Welcome to our organization. We serve immigrant families across the county '
                       'with legal help, English classes and case management, and our staff answer '
                       'the phone in four languages.')
    assert len(resolved) >= LA.PAGE_IS_SUBSTANTIAL
    assert LA.is_wall(resolved) is False


# A stale `403 - Forbidden` banner followed by the organization's own site. The gate is on length,
# not English words, so it reads the same in every language.
BANNER = '403 - Forbidden Access to this page is forbidden. '
BEHIND_THE_BANNER = [
    ('Spanish',
     'Ofrecemos servicios gratuitos de asesoria legal para familias inmigrantes en todo el '
     'condado. Nuestro personal habla espanol y puede acompanarle a sus citas con el abogado. '
     'Las clases de ingles son gratuitas y se ofrecen por la manana y por la tarde.'),
    ('Korean',
     '저희 단체는 이민 가정을 위한 무료 '
     '법률 상담과 통역 서비스를 제공합'
     '니다. 상담은 예약 없이도 가능하며 '
     '한국어를 사용하는 상담원이 매주 '
     '화요일과 목요일에 사무실에 있습'
     '니다. 영어 수업은 무료로 운영됩니다.'),
    ('Portuguese',
     'Oferecemos apoio juridico gratuito para familias imigrantes e refugiadas em toda a regiao. '
     'A nossa equipa fala portugues e pode acompanhar as familias as consultas e as audiencias. '
     'As aulas de ingles sao gratuitas e acontecem de manha e ao final da tarde.'),
]


@pytest.mark.parametrize('lang,body', BEHIND_THE_BANNER, ids=[c[0] for c in BEHIND_THE_BANNER])
def test_a_stale_banner_over_a_whole_site_is_read_not_called_unreachable(lang, body):
    page = _padded(BANNER, body)
    assert len(page) >= LA.PAGE_IS_SUBSTANTIAL
    assert LA.is_wall(page) is False
    # the same banner with nothing behind it is a refusal (W7)
    assert LA.is_wall(BANNER) is True
    assert LA.is_wall("Forbidden You don't have permission to access this resource.") is True


def test_the_gate_needs_the_whole_home_text_and_not_the_window():
    """The gate is on the length of the whole read, not the 600-character search window. A call
    site that sliced before calling would leave every gated alternative open."""
    page = _padded(BANNER, BEHIND_THE_BANNER[0][1])
    assert LA.is_wall(page) is False
    assert LA.is_wall(page[:LA.WALL_WINDOW]) is True
    assert LA.WALL_WINDOW == 600 and LA.PARKED_WINDOW == 1200


REJECTED_CASES = [
    # a bare `404` token hits live pages printing the number. The adopted form needs not-found or
    # error wording next to the number AND a page under 300 characters.
    ('a live page whose street address holds the number',
     'Casa Buena. 404 East Main Street, Suite 12. Free English classes on Tuesday and Thursday '
     'evenings, and a legal clinic on the first Saturday of the month.', False),
    ('a live page mentioning a 404 error',
     'Resources for families. If a link on this page returns a 404 error, please tell us and we '
     'will fix it. Our legal clinic runs every Thursday, our English classes are free and open to '
     'anyone in the county, and our caseworkers can help with housing, school enrolment and work '
     'authorization paperwork. Call the office or come to the front desk during opening hours.',
     False),
    # a bare `forbidden`
    ('an organization with forbidden in its name',
     'Forbidden Gate Chinese Cultural Center. Weekend language school, lion dance troupe and a '
     'senior lunch programme.', False),
    # ungated `coming soon` or `under construction` mostly hits live pages announcing something
    ('a live page announcing something coming soon',
     'We are bringing them back. Our trail programme is coming soon. Sign up to get priority '
     'access when registration opens, and see below for the classes running this month, the legal '
     'clinic hours and the volunteer rota for the food pantry.', False),
]


@pytest.mark.parametrize('name,text,want', REJECTED_CASES, ids=[c[0] for c in REJECTED_CASES])
def test_the_three_rejected_candidates_stay_rejected(name, text, want):
    assert (LA.is_wall(text) or LA.is_parked(text)) is want


def test_a_whole_page_placeholder_is_still_caught_under_its_gate():
    """The under-construction family decides only on a page up to 200 characters."""
    assert LA.is_parked('Coming Soon') is True
    assert LA.is_parked('Site en construction. Website im Aufbau. Sito in costruzione. Website '
                        'Under Construction. Pagina web en construccion.') is True
    assert LA.PARKED_SOON_MAX == 200


def test_a_status_page_with_nothing_behind_it_is_unreachable():
    """Status-page families, each on a short page."""
    assert LA.is_wall('502 Bad Gateway') is True
    assert LA.is_wall('Error establishing a database connection') is True
    assert LA.is_wall('Account Suspended This Account has been suspended. Contact your hosting '
                      'provider for more information.') is True
    assert LA.is_wall('Site not found This site is not published or does not have a domain '
                      'assigned to it.') is True
    assert LA.is_wall('Welcome to nginx! If you see this page, the nginx web server is '
                      'successfully installed and working.') is True
    assert LA.is_wall('404 Not Found') is True
    assert LA.is_wall('Sign in to continue to Gmail Email or phone Forgot email?') is True
    assert LA.is_parked('This domain has expired. If you owned this name, contact your '
                        'registration provider for assistance.') is True


# --------------------------------------------------------------------------------------------
# The reCAPTCHA boundary and the five alternatives behind the length gate.
# --------------------------------------------------------------------------------------------

# The footer sentence GoDaddy, Wix and Squarespace contact pages print.
RECAPTCHA_FOOTER = ('This site is protected by reCAPTCHA and the Google Privacy Policy and Terms '
                    'of Service apply.')
FOOTER_ONLY_PAGES = [
    ('a contact page of 312 characters',
     'Home Riverbend Cultural Center Bulgarian School More Contact Us DROP US A LINE! Name Email* '
     'Send ' + RECAPTCHA_FOOTER + ' Social Copyright 2026 Riverbend Bulgarian Cultural and Language '
     'Center Detelina - All Rights Reserved. Powered by Home'),
    ('a home page in Amharic behind the same footer',
     'HIGHLAND ETHIOPIAN ASSOCIATION Contact Us Drop us a line! Name Email* SEND ' + RECAPTCHA_FOOTER
     + ' Copyright 2025 Highland Ethiopian Association - All Rights Reserved.'),
    ('a contact page of 535 characters',
     'HOME ABOUT US WHERE WE SERVE PROJECTS DONATE NOW CONTACT GET IN TOUCH WITH US SEND US A '
     'MESSAGE Name* Email* Phone* SEND ' + RECAPTCHA_FOOTER + ' FRIENDS OF LEARNING, HONDURAS '
     'P.O. Box 341, Ashford, MO 64512, USA'),
]


@pytest.mark.parametrize('name,text', FOOTER_ONLY_PAGES, ids=[c[0] for c in FOOTER_ONLY_PAGES])
def test_a_recaptcha_footer_is_not_a_wall(name, text):
    """`captcha` needs a word boundary, or it matches inside `reCAPTCHA` in boilerplate footers.
    These pages are short on purpose: the length gate cannot release them."""
    assert len(text) < LA.PAGE_IS_SUBSTANTIAL
    assert LA.is_wall(text) is False
    assert LA.is_parked(text) is False


def test_a_captcha_field_on_a_contact_form_is_not_a_wall():
    """A spam field labeled CAPTCHA is furniture; the wall is the demand to solve one. The postal
    block is invented."""
    contact_page = ('CasaVerde Donate P.O. Box 240718 Fairhaven, Missouri 65219 Office Hours '
                    'Monday - Friday 8am - 4pm Please call to schedule an appointment. No '
                    'walk-ins. Send a Message: Name* First Last Email* Phone Message* Privacy '
                    'Consent I accept the privacy policy CAPTCHA')
    assert len(contact_page) < LA.PAGE_IS_SUBSTANTIAL
    assert LA.CONTACT_POSTAL.search(contact_page), 'the invented block is still a postal address'
    assert LA.is_wall(contact_page) is False


def test_a_page_that_demands_a_captcha_is_still_a_wall():
    """A demand to solve a CAPTCHA is a wall."""
    real_wall = ('We apologize for the inconvenience... but your activity and behavior on this '
                 'site made us think that you are a bot. Please solve this CAPTCHA to request '
                 'unblock to the website.')
    assert len(real_wall) < LA.PAGE_IS_SUBSTANTIAL
    assert LA.is_wall(real_wall) is True
    assert LA.is_wall('Please complete the captcha to continue') is True


# Wall wording at the top of a whole site, for the five gated alternatives.
SURVIVORS = [
    # a wp.com challenge line, then a Spanish mission statement
    ('checking your browser over a Spanish site',
     'Checking your browser This will only take a few seconds... ',
     'Quienes somos Programas Ubicaciones Vision y Mision Caridades Buenaventura esta comprometida '
     'a poner de manifiesto el espiritu de Cristo, por medio de la colaboracion con comunidades '
     'diversas, la prestacion de servicios a personas de bajos recursos y que se encuentran en '
     'estados vulnerables, la fomentacion de la dignidad humana y la lucha por la justicia '
     'social. Ayuda para inmigrantes y refugiados.'),
    # a stale 403 banner, then the organization's own Spanish
    ('a 403 banner over a Spanish site',
     'Forbidden You do not have permission to access this document. Web Server at '
     'gdmig-example-org.example ',
     'Servicios Nuestra historia Noticias y Eventos Contactenos Apoyanos Centro Buenaventura '
     'Advocacy Services. Brindar servicios que empoderan y apoyan a familias e individuos en '
     'nuestra comunidad culturalmente diversa. Como agencia reconocida por la Oficina de '
     'Programas de Acceso Legal, brindamos servicios de inmigracion de bajo costo.'),
    # an ASP.NET stack trace from an embedded control, then the site in Ukrainian
    ('a stack trace over a Ukrainian site',
     "Server Error in '/' Application. Object reference not set to an instance of an object. ",
     'Nasha orhanizatsiia dopomohla 350 ukrainskym talanovytym uchniam iz nezamozhnykh rodyn '
     'zdobuty stypendii do naykrashchykh shkil-pansioniv ta koledzhiv svitu. Zi svoho boku '
     'studenty zoboviazuiutsia povernutysia do Ukrainy na piat rokiv.'),
    # `attention required` in ordinary English prose
    ('attention required in a sentence',
     'Our providers focus on a smaller number of patients so they can give the time and '
     'attention required to build that trust. ',
     'Neighbourhood primary care, pediatric care, urgent visits, community health and telehealth. '
     'Because of the generosity of our donors, we are able to offer care to ALL families, '
     'regardless of their ability to pay.'),
    # a form plugin's notice above a whole site
    ('a form asking for JavaScript',
     'Contact Us Now! Please enable JavaScript in your browser to complete this form. ',
     'The Buenaventura Foundation delivers medical aid, housing, education and hope to thousands '
     'affected by the conflict in Ukraine. The foundation is a registered fundraising '
     'organization in California. Every contribution directly impacts the lives of Ukrainian '
     'children.'),
]


@pytest.mark.parametrize('name,head,body', SURVIVORS, ids=[c[0] for c in SURVIVORS])
def test_a_banner_over_a_whole_site_is_read_after_the_five_moves(name, head, body):
    """`checking your browser`, `you do not have permission`, `server error`, `attention required`
    and `enable javascript` are behind the length gate."""
    page = _padded(head, body)
    assert len(page) >= LA.PAGE_IS_SUBSTANTIAL
    assert LA.is_wall(page) is False
    # the same wording with nothing behind it is a wall
    assert LA.is_wall(head) is True


def test_the_moved_alternatives_are_still_waited_out_by_read():
    """WALL_RX is every alternative of both lists, ungated, and is what `_read`'s challenge loop,
    `_read_home` and `_plain_fetch` test. Only `is_wall` reads the gate, so moving an alternative to
    the gated list must not keep a challenge from being waited out."""
    for wording in ('Checking your browser This will only take a few seconds...',
                    'Please enable JavaScript in your browser to complete this form.',
                    'Attention Required! Cloudflare',
                    "Server Error in '/' Application.",
                    'Forbidden You do not have permission to access this document.'):
        assert LA.WALL_RX.search(wording.lower()), wording
    # each is in the gated list, not the ungated one
    for alt in ('checking your browser', 'enable javascript', 'attention required', 'server error',
                'you do not have permission'):
        assert alt not in LA.WALL_UNGATED_RX.pattern
        assert alt in LA.WALL_GATED_RX.pattern


def test_a_refusal_at_the_recorded_address_stays_unreachable():
    """`access denied` and `not authorized` are ungated: institutional chrome around a refusal is
    still a refusal. The name and address are invented."""
    page = _padded('Riverbend College of Law Access denied Access denied You are not authorized to '
                   'access this page. ',
                   'CONTACT US Address 1420 North 18th Street Ashford IN 46512. About the College, '
                   'Prospective Student, Academics and Community, Clinics, Alumni, Career '
                   'Development. We prepare lawyers for public service.')
    assert len(page) >= LA.PAGE_IS_SUBSTANTIAL
    assert LA.is_wall(page) is True


# ------------------------------------------------------------------------------------------------
# Reader defects, each reduced to the smallest text that shows it.


def test_a_page_written_in_urdu_is_more_than_one_block():
    """Urdu ends a sentence with U+06D4, so splitting on Latin punctuation alone makes a whole Urdu
    page one block and AUX_MIN_BLOCKS can never be met."""
    urdu = ('یہاں ہمارے ریفیوجی ریلیف سینٹر میں، ہم جانتے ہیں کہ بعض اوقات دنیا کو بدلنے کے لیے '
            'صرف ایک چھوٹی سی مدد کی ضرورت ہوتی ہے اور اسی یقین کے ساتھ ہم ہر روز کام کرتے ہیں۔ '
            'ہم ایک غیر منفعتی تنظیم ہیں جو پناہ گزینوں کو امریکہ میں آباد ہونے میں مدد دیتی ہے اور '
            'ان کے خاندانوں کے لیے تعلیم، رہائش اور صحت کی خدمات تک رسائی فراہم کرتی ہے۔ '
            'ہمارے رضاکار ہر ہفتے نئے آنے والوں سے ملتے ہیں اور ان کی اپنی زبان میں ان کی رہنمائی '
            'کرتے ہیں تاکہ وہ اپنے حقوق اور دستیاب خدمات کو بہتر طور پر سمجھ سکیں۔ ')
    old = re.split(r'\s+\|\|\s+|(?<=[.!?。？！])\s+', urdu)
    assert len(old) == 1, 'the old splitter saw one block in a page of Urdu sentences'
    blocks = [b for b in LA.AUX_SPLIT.split(urdu) if len(b) >= LA.AUX_MIN_BLOCK]
    assert len(blocks) >= LA.AUX_MIN_BLOCKS
    assert 'Urdu' in LA.languages_in(urdu, script_words=True)
    assert (LA.AUX_MIN_BLOCK, LA.AUX_MIN_BLOCKS) == (140, 2)


def test_the_latin_sentence_rule_still_needs_whitespace_after_the_stop():
    """A decimal and a host name are not sentence ends. The script marks need no space, because
    none is written inside a number or a host name."""
    assert LA.AUX_SPLIT.split('Version 3.5 of the guide is at example.org and is free.') == [
        'Version 3.5 of the guide is at example.org and is free.']
    assert len(LA.AUX_SPLIT.split('Serve. Support.')) == 2
    assert len(LA.AUX_SPLIT.split('یہ پہلا جملہ ہے۔دوسرا جملہ')) == 2
    # the Arabic question mark is deliberately excluded: Persian uses it too, and splitting there
    # lets langid's Urdu answers on Persian meet the floor
    assert len(LA.AUX_SPLIT.split('نظر شما چیست؟ما اینجا هستیم')) == 1


def test_the_arabic_script_is_named_when_the_letters_settle_it():
    """SCRIPT_FUNC's Arabic particles include ما and من, ordinary Persian words, so Persian prose
    must not be reported as Arabic."""
    persian = ('انجمن فرهنگی ما (ICS) یک سازمان غیرانتفاعی، غیرسیاسی و غیر مذهبی است که به حفظ و '
               'ترویج میراث فرهنگی ما اختصاص دارد. ماموریت ما این است که مردم با پیشینه های مختلف '
               'را از طریق تجلیل از فرهنگ، موسیقی و هنر ایرانی متحد کنیم.')
    assert LA._arabic_language(persian) == 'Persian'
    assert 'Persian' in LA.languages_in(persian, script_words=True)
    assert 'Arabic' not in LA.languages_in(persian, script_words=True)

    arabic = 'نحن منظمة غير ربحية تقدم المساعدة القانونية للاجئين في هذه المدينة ومع كل العائلات.'
    assert LA._arabic_language(arabic) == 'Arabic'

    # ONE CANDIDATE OR NONE. The same sentence in Pashto, Persian, Sorani Kurdish and Arabic: naming
    # one would take the other three away, so the reading keeps the script name.
    four = ('ژباړې لپاره د مرستې غوښتنه وکړئ تقاضای کمک برای ترجمه طلب مساعدة على الترجمة '
            'داوای یارمەتی وەرگێری بکە')
    assert LA._arabic_language(four) == 'Arabic'

    # a language the letters cannot identify is not guessed
    uyghur = 'ئۇيغۇر مەدەنىيەت جەمئىيىتى ھۆججەت ۋە تەرجىمە مۇلازىمىتى تەمىنلەپ كېلىۋاتىدۇ.'
    assert LA._arabic_language(uyghur) == 'Arabic'


def test_a_block_carrying_pashto_letters_counts_for_pashto_as_well():
    """langid can answer `fa` on a Pashto block. AUX_SCRIPT already requires a Pashto letter before
    a `ps` answer is believed, so a block carrying one is Pashto by the same standard.

    It ADDS rather than renames, because one block can hold both Persian and Pashto lines.
    """
    pashto = 'زموږ کلتوري ټولنې ته ډالۍ د مالیې څخه معاف دي او زموږ د سلنه رضاکار ټیم لخوا'
    assert LA._aux_names('ps', pashto) == ['Pashto']
    assert LA._aux_names('fa', pashto) == ['Persian', 'Pashto']
    assert LA._aux_names('ur', pashto) == ['Urdu', 'Pashto']
    # no Pashto letter, Persian only
    assert LA._aux_names('fa', 'ما یک سازمان غیرانتفاعی هستیم که به خانواده ها کمک می کنیم') == \
        ['Persian']
    # the Sorani rename replaces its host, because langid has no Sorani model
    assert LA._aux_names('fa', 'ئێمە ڕێکخراوێکی ناحکومی بێ قازانجین') == ['Kurdish']


def test_a_skip_link_selector_only_reaches_a_link():
    """WordPress block themes put `id="wp--skip-link--target"` on the `<main>` that wraps the page.
    Without the `a`, `[id*="skip-link"]` matches it and `_main_text` hides the whole document."""
    skip = [s.strip() for s in LA.CHROME_SEL.split(',') if 'skip' in s]
    assert len(skip) == 4
    for sel in skip:
        assert sel.startswith('a['), (
            '%s reaches any element carrying the word, and a skip-link TARGET is the element that '
            'wraps the page' % sel)
    assert 'a[class*="skip-link"]' in LA.CHROME_SEL
    assert 'a[id*="skip-to"]' in LA.CHROME_SEL


def test_an_unterminated_style_element_is_not_prose():
    """`<style>` opens a raw-text element, so a document that never closes it has no more text. A
    paired substitution would leave the stylesheet as prose."""
    page = ('<html><head><title>Riverbend School</title></head><body><p>Welcome to our school.</p>'
            '<style>@charset "UTF-8"; @import url("https://fonts.googleapis.com/css2?family=Rob");'
            ' .site-header{-webkit-transition:all .3s ease;color:#222}')
    got = LA._text_from_html(page)
    assert 'Welcome to our school.' in got
    assert 'webkit-transition' not in got and '@import' not in got
    # a terminated one is removed and the text after it survives
    closed = '<html><body><p>One</p><style>.a{color:red}</style><p>Two</p></body></html>'
    assert LA._text_from_html(closed).split() == ['One', 'Two']


# ---------------------------------------------------------------- the tag stripper
#
# A `>` inside a QUOTED attribute value is an ordinary character, so `<[^>]+>` would leak the rest
# of the start tag as text. Every expected answer comes from the HTML5 tokenizer's tag states, not
# from this implementation.


def test_a_greater_than_inside_a_quoted_attribute_does_not_end_the_tag():
    """Squarespace's shape: section JSON in `data-current-styles` holding a CSS child combinator."""
    leak = '<div data-styles="{ &quot;w&quot;: &quot;a>b&quot; }" class="x">hello</div>'
    assert LA._text_from_html(leak) == 'hello'
    single = ("<section data-current-styles='{\"selector\":\".bg > img\"}' class=y>"
              'Casa Buena</section>')
    assert LA._text_from_html(single) == 'Casa Buena'
    # in an unquoted value the character ends the tag, as in a browser
    assert LA._text_from_html('<a href=/x?a=b>go</a>') == 'go'
    assert LA._text_from_html('<a href = "a>b" title=c>d</a>') == 'd'
    # a quote that opens no value is part of an attribute NAME, and the `>` after it ends the tag
    assert LA._text_from_html('<a "b>c" d>e</a>') == 'c" d>e'


def test_a_less_than_that_opens_no_tag_is_text():
    """A `<` not followed by an ASCII letter, `/`, `!` or `?` opens nothing, as in a browser."""
    assert LA._text_from_html('<p>3 < 5 > 1 yes</p>') == '3 < 5 > 1 yes'
    assert LA._text_from_html('<p>ages &lt; 18</p>') == 'ages < 18'


def test_the_pieces_of_a_document_that_are_not_elements():
    """A comment, a doctype and a processing instruction are removed and take nothing with them."""
    assert LA._text_from_html('<!-- <script> --><p>Kept</p>') == 'Kept'
    assert LA._text_from_html('<!DOCTYPE html><p>Doc</p>') == 'Doc'
    assert LA._text_from_html('<p>u</p><?xml version="1.0"?><p>v</p>') == 'u\nv'
    assert LA._text_from_html('<p>x</p><!--never closed') == 'x'


def test_a_raw_text_element_ends_where_a_browser_ends_it():
    """`</style >` and `</style/>` close the element. `<scriptural>` is not `<script>`."""
    assert LA._text_from_html('<p>A</p><style >.a{b}</style ><p>B</p>').split() == ['A', 'B']
    assert LA._text_from_html('<script>a</script >after') == 'after'
    assert LA._text_from_html('<script src="a>b.js"></script><p>ok</p>') == 'ok'
    assert LA._text_from_html('<p>keep</p><scriptural>notraw</scriptural>').split() == \
        ['keep', 'notraw']


def test_a_line_break_is_a_line_break_whatever_the_tag_carries():
    """`<br class="x">` is the same break as `<br>`."""
    assert LA._text_from_html('<p>a<br>b</p>') == 'a\nb'
    assert LA._text_from_html('<p>a<br class="x">b</p>') == 'a\nb'
    assert LA._text_from_html('<p>a<br />b</p>') == 'a\nb'


def _timed(fn, arg):
    t = time.perf_counter()
    fn(arg)
    return time.perf_counter() - t + 1e-9


def test_the_stripper_is_linear_in_the_document():
    """A backtracking stripper would stall on one pathological page. The check is on the ratio, not
    wall-clock time: ten times the document is about ten times the work."""
    unit = ('<section data-current-styles="{&quot;selector&quot;:&quot;.bg > img&quot;}" '
            'class="page-section"><p>Casa Buena acompana a las familias.</p></section>')

    def cost(n):
        doc = '<html><body>' + unit * n + '</body></html>'
        return min(_timed(LA._text_from_html, doc) for _ in range(3))

    small, large = cost(200), cost(2000)
    assert large < small * 30, (
        'ten times the document cost %.1f times the work, which is not linear' % (large / small))


# ---------------------------------------------------------------- somebody else's feed, removed
#
# Invented prose. The tests assert which ELEMENT goes, which is all the rule looks at.
_FEED_SPANISH = ('Gracias a todos los que vinieron a nuestra fiesta en el parque; fue una tarde '
                 'muy bonita para cada familia de nuestra comunidad y para todos los que nos '
                 'ayudaron desde temprano hasta el final de la jornada.')
_FEED_ENGLISH = ('Our centre helps families with school enrolment, housing questions and legal '
                 'appointments every weekday morning at the front desk.')


def _wrapped(open_tag, tag):
    return ('<html><body><p>' + _FEED_ENGLISH + '</p>' + open_tag + '<p>' + _FEED_SPANISH
            + '</p></' + tag + '></body></html>')


@pytest.mark.parametrize('open_tag,tag', [
    ('<div id="sb_instagram">', 'div'),
    ('<div class="sbi_item">', 'div'),
    ('<li class="cff-item">', 'li'),
    ('<div id="cff">', 'div'),
    ('<div class="powr-social-feed">', 'div'),
    ('<div class="juicer-feed">', 'div'),
    ('<div class="elfsight-app-3f2a1b4c">', 'div'),
    ('<div class="widget sk-ww-instagram-feed">', 'div'),
    ('<blockquote class="instagram-media">', 'blockquote'),
    ('<iframe src="https://www.facebook.com/plugins/page.php?href=x">', 'iframe'),
    ('<iframe src="https://www.instagram.com/p/AbCd/embed">', 'iframe'),
])
def test_a_feed_container_leaves_before_the_text_is_read(open_tag, tag):
    """Every container in the five lists, each holding a member's post in another language."""
    doc = _wrapped(open_tag, tag)
    assert 'Spanish' in LA.languages_in(LA._text_from_html(doc)), (
        'this case would pass on a document with no Spanish in it at all')
    assert 'Spanish' not in LA.languages_in(LA._page_text(doc))
    assert 'English' in LA.languages_in(LA._page_text(doc)), 'the page itself survived'


def test_a_feed_container_that_is_never_closed_leaves_the_document_alone():
    """An element with no end tag would otherwise take every byte after it."""
    doc = ('<html><body><div class="sbi_item"><p>' + _FEED_SPANISH + '</p><p>' + _FEED_ENGLISH
           + '</p></body></html>')
    assert LA._without_feeds(doc) == doc
    assert 'English' in LA.languages_in(LA._page_text(doc))


def test_a_feed_container_closes_at_its_own_end_tag_and_not_the_first_one():
    """A container holds elements of its own name, so the scan must not stop at the first `</div>`."""
    doc = ('<html><body><div id="sb_instagram"><div class="post"><p>' + _FEED_SPANISH
           + '</p></div></div><p>' + _FEED_ENGLISH + '</p></body></html>')
    out = LA._page_text(doc)
    assert _FEED_SPANISH.split()[0] not in out
    assert _FEED_ENGLISH.split()[0] in out


def test_a_document_with_no_feed_marker_is_read_exactly_as_it_was():
    """A page with no feed marker is unchanged."""
    doc = '<html><body><p>' + _FEED_ENGLISH + '</p><p>' + _FEED_SPANISH + '</p></body></html>'
    assert LA._without_feeds(doc) == doc
    assert LA._page_text(doc) == LA._text_from_html(doc)


def test_a_feed_container_is_found_through_an_attribute_that_carries_a_greater_than():
    """A quoted `>` in an attribute, asked of the container scan."""
    doc = ('<html><body><p>' + _FEED_ENGLISH + '</p>'
           '<div data-styles="{&quot;sel&quot;:&quot;.a > b&quot;}" class="sbi_item"><p>'
           + _FEED_SPANISH + '</p></div></body></html>')
    assert 'Spanish' not in LA.languages_in(LA._page_text(doc))


def test_the_feed_scan_is_linear_in_a_document_that_never_closes_one():
    """Unclosed containers must not each rescan the tail of the document. The check is on the
    ratio, not wall-clock time: ten times the document is about ten times the work."""
    unit = '<div class="sbi_item"><p>A member post of ordinary length sits here.</p>'

    def cost(n):
        doc = '<html><body>' + unit * n + '</body></html>'
        return min(_timed(LA._without_feeds, doc) for _ in range(3))

    small, large = cost(200), cost(2000)
    assert large < small * 30, (
        'ten times the document cost %.1f times the work, which is not linear' % (large / small))
    # the document is whole, because none of those containers was closed
    doc = '<html><body>' + unit * 3 + '</body></html>'
    assert LA._without_feeds(doc) == doc


def test_a_feed_container_an_ancestor_closes_first_is_left_alone():
    """A container still open at its parent's end tag is popped with no cut recorded."""
    doc = ('<html><body><section><div class="sbi_item"><p>' + _FEED_SPANISH
           + '</p></section><p>' + _FEED_ENGLISH + '</p></body></html>')
    assert LA._without_feeds(doc) == doc


# The site builder's own furniture, invented in the shape the platform renders. PLACEHOLDER_TEXT is
# quoted from the constant rather than retyped, so a change to that tuple cannot leave these tests
# passing against the old wording.
_OWN_SPANISH = ('Nuestro centro comunitario ofrece asesoria legal gratuita a las familias que '
                'llegaron hace poco al condado, y nadie tiene que pagar por la consulta.')
_PAGE_ENGLISH = ('Welcome to our office on Maple Street, where we help families with legal '
                 'questions every day of the week and nobody has to pay for a first visit.')


def _builder_page(open_tag, body):
    """One builder container, opened with `open_tag` and properly closed, inside an English page."""
    return ('<html><body><p>' + _PAGE_ENGLISH + '</p>' + open_tag + '<div>' + body
            + '</div></div></body></html>')


def test_a_site_builders_empty_state_is_not_the_organizations_writing():
    """A builder renders its interface in every locale. The container is matched, never the
    content, so this works in every language."""
    doc = _builder_page('<div data-hook="empty-state-container">', _OWN_SPANISH)
    out = LA._page_text(doc)
    assert _OWN_SPANISH.split()[0] not in out
    assert _PAGE_ENGLISH.split()[0] in out
    assert LA.languages_in(out, aux=False) == ['English']


def test_the_members_dialog_container_goes_the_same_way():
    """The sign-up dialog a members page renders when nobody is signed in."""
    doc = _builder_page('<div data-testid="siteMembersDialogLayout">', _OWN_SPANISH)
    assert _OWN_SPANISH.split()[0] not in LA._page_text(doc)


def test_the_sentence_list_is_the_second_line_when_the_hook_is_absent():
    """Without the attribute, the sentence list is applied to the TEXT."""
    sentences = ' '.join(LA.PLACEHOLDER_TEXT)
    doc = '<html><body><p>' + _PAGE_ENGLISH + '</p><p>' + sentences + '</p></body></html>'
    out = LA._page_text(doc)
    for t in LA.PLACEHOLDER_TEXT:
        assert t not in out, t
    assert _PAGE_ENGLISH.split()[0] in out
    assert LA.languages_in(out, aux=False) == ['English']
    # a line break inside the sentence does not save it
    broken = LA.PLACEHOLDER_TEXT[0].replace(' ', chr(10) + '   ')
    assert LA._without_placeholder_text(broken).strip() == ''


def test_the_organizations_own_spanish_survives_the_strip():
    """Only the builder's empty state goes; the organization's own Spanish stays."""
    doc = ('<html><body><div data-hook="empty-state-container"><div>' + LA.PLACEHOLDER_TEXT[0]
           + '</div></div><p>' + _OWN_SPANISH + '</p></body></html>')
    out = LA._page_text(doc)
    assert LA.PLACEHOLDER_TEXT[0] not in out
    assert _OWN_SPANISH.split()[0] in out
    assert LA.languages_in(out, aux=False) == ['Spanish']


def test_the_two_readers_remove_the_same_placeholder_containers():
    """One list, two readers, so a live reading and a re-judge of the stored bytes agree."""
    for h in LA.PLACEHOLDER_HOOK:
        assert '[data-hook="%s"]' % h in LA.PLACEHOLDER_SEL
        assert LA._is_placeholder_element('div', 'data-hook="%s"' % h)
        assert LA._is_placeholder_element('div', 'DATA-HOOK="%s"' % h.upper())
    for t in LA.PLACEHOLDER_TESTID:
        assert '[data-testid="%s"]' % t in LA.PLACEHOLDER_SEL
        assert LA._is_placeholder_element('div', 'data-testid="%s"' % t)
    assert not LA._is_placeholder_element('div', 'class="empty-state-container"')
    doc = '<html><body><div data-hook="empty-state-container">x</div></body></html>'
    assert LA._without_placeholders(doc) != doc
    assert LA._without_feeds(doc) == doc          # the two families are separate lists


def test_a_document_with_no_placeholder_marker_is_read_exactly_as_it_was():
    doc = '<html><body><div class="ordinary"><p>' + _OWN_SPANISH + '</p></div></body></html>'
    assert LA._without_placeholders(doc) == doc


def test_every_placeholder_sentence_is_attested_and_none_is_translated():
    """Only attested Spanish wording is listed; other locales are not guessed, and the container
    strip handles them."""
    assert len(LA.PLACEHOLDER_TEXT) == 5
    for t in LA.PLACEHOLDER_TEXT:
        assert LA.languages_in(t * 4, aux=False) in ([], ['Spanish']), t


def test_a_script_inside_a_feed_container_does_not_close_it():
    """`</div>` inside a script is a string, not an end tag."""
    doc = ('<html><body><div class="sbi_item"><script>var t = "</div>";</script><p>'
           + _FEED_SPANISH + '</p></div><p>' + _FEED_ENGLISH + '</p></body></html>')
    out = LA._page_text(doc)
    assert _FEED_SPANISH.split()[0] not in out
    assert _FEED_ENGLISH.split()[0] in out


def test_the_browser_selector_and_the_byte_reader_name_the_same_containers():
    """One list, two readers: a container named to the browser must also be named to the bytes."""
    for marker in (LA.FEED_ID + LA.FEED_CLASS + LA.FEED_CLASS_PREFIX + LA.FEED_IFRAME_SRC
                   + LA.FEED_BLOCKQUOTE_CLASS):
        assert marker in LA.FEED_SEL, '%s is not in the selector the browser is handed' % marker
        assert LA._FEED_HINT.search(marker), '%s is not in the prefilter' % marker
    assert LA._is_feed_element('div', ' id="sb_instagram"')
    assert LA._is_feed_element('div', ' class="foo sbi_item bar"')
    assert not LA._is_feed_element('div', ' class="sbi_items"'), 'a class token is a whole token'
    assert not LA._is_feed_element('div', ' src="https://www.instagram.com/p/x/embed"'), (
        'the iframe source names a container only on an iframe')


def test_a_re_judged_capture_reads_the_feed_out_too():
    """The capture keeps the feed, because `page.content()` is taken before the DOM strip, so a
    re-judge has to remove it again."""
    doc = _wrapped('<div id="sb_instagram">', 'div')
    record = {'url': 'https://feed.example/', 'classification': 'english_only', 'languages': ['English'],
              'evidence': [], 'pages': {'https://feed.example/': doc}}
    r = LA.rejudge(record)
    assert r.classification == 'english_only'
    assert 'Spanish' not in r.languages


# ---------------------------------------------- the translation widget, on both sides of one line
#
# WIDGET_SEL removes the widget's furniture from the DOM; `_page_text` removes it from the stored
# bytes too, because `page.content()` is taken before the strip and holds the menu of autonyms.
_WIDGET_EN = ('Our centre helps families with legal questions, housing and school enrolment every '
              'day of the week, and the first appointment is free of charge.')
_WIDGET_RU = ('Наша организация каждую неделю предоставляет бесплатную юридическую помощь семьям '
              'иммигрантов, и мы не спрашиваем вас о вашем статусе в этой стране.')


def _widget_wrapped(open_tag, tag):
    return ('<html><body><p>' + _WIDGET_EN + '</p>' + open_tag + '<p>' + _WIDGET_RU
            + '</p></' + tag + '></body></html>')


@pytest.mark.parametrize('open_tag,tag', [
    ('<div id="google_translate_element">', 'div'),
    ('<div class="goog-te-menu-frame">', 'div'),
    ('<div class="goog-te-menu2">', 'div'),
    ('<div class="skiptranslate">', 'div'),
    ('<div class="gtranslate_wrapper">', 'div'),
    ('<div class="gt_switcher">', 'div'),
    ('<div class="country-selector weglot_here">', 'div'),
    ('<div id="weglot-container">', 'div'),
    ('<div class="conveythis-widget">', 'div'),
    ('<div id="conveythis-1">', 'div'),
])
def test_the_widgets_own_furniture_leaves_the_bytes_as_well_as_the_dom(open_tag, tag):
    """Every clause of WIDGET_SEL, each holding a menu's worth of another language."""
    doc = _widget_wrapped(open_tag, tag)
    assert 'Russian' in LA.languages_in(LA._text_from_html(doc)), (
        'this case would pass on a document with no Russian in it at all')
    assert 'Russian' not in LA.languages_in(LA._page_text(doc))
    assert 'English' in LA.languages_in(LA._page_text(doc)), 'the page itself survived'


def test_the_widget_selector_and_the_byte_reader_name_the_same_furniture():
    """One list, two readers: a vendor named to the browser must also be named to the bytes."""
    for marker in LA.WIDGET_ID + LA.WIDGET_CLASS + LA.WIDGET_SUBSTRING:
        assert marker in LA.WIDGET_SEL, '%s is not in the selector the browser is handed' % marker
        assert LA._WIDGET_HINT.search(marker), '%s is not in the prefilter' % marker
    assert LA._is_widget_element('div', ' id="google_translate_element"')
    assert LA._is_widget_element('div', ' class="foo skiptranslate bar"')
    assert not LA._is_widget_element('div', ' class="skiptranslated"'), (
        'a class in WIDGET_CLASS is a whole token, which is what `.skiptranslate` means')
    # the two substring vendors match as substrings on purpose, in either attribute
    assert LA._is_widget_element('div', ' class="weglot-container"')
    assert LA._is_widget_element('aside', ' id="conveythis-widget-1"')


def test_a_re_judged_capture_reads_the_widget_furniture_out_too():
    """The capture keeps the menu, so a re-judge has to remove it again."""
    doc = _widget_wrapped('<div id="google_translate_element">', 'div')
    record = {'url': 'https://widget.example/', 'classification': 'english_only',
              'languages': ['English'], 'evidence': [],
              'pages': {'https://widget.example/': doc}}
    r = LA.rejudge(record)
    assert 'Russian' not in r.languages


# ------------------------------------------- a quoted testimonial, out of the count and on the record
#
# Invented prose. The tests assert which ELEMENT the text was in, which is all the rule looks at.
_QUOTED_SPANISH = ('Gracias a todas las personas de este centro por la ayuda que nos dieron '
                   'cuando llegamos a la ciudad sin conocer a nadie; nos acompanaron a la '
                   'escuela de los ninos y no nos dejaron solos en ningun momento.')
_QUOTED_ENGLISH = ('Our centre helps families with school enrolment, housing questions and legal '
                   'appointments every weekday morning at the front desk.')


def _quoted(open_tag, tag):
    return ('<html><body><p>' + _QUOTED_ENGLISH + '</p>' + open_tag + '<p>' + _QUOTED_SPANISH
            + '</p><p>- Yolanda</p></' + tag + '></body></html>')


@pytest.mark.parametrize('open_tag,tag', [
    ('<blockquote>', 'blockquote'),
    ('<q>', 'q'),
    ('<div class="testimonial-card">', 'div'),
    ('<div class="testimonials-grid">', 'div'),
    ('<section id="testimonials">', 'section'),
    ('<div class="elementor-testimonial__text">', 'div'),
    ('<div class="et_pb_testimonial_description">', 'div'),
    ('<div class="ui-e-testimonial-text">', 'div'),
    ('<div class="board-vol-testimonial animate-in">', 'div'),
    ('<div class="testimonial-marquee-wrap">', 'div'),
    ('<div class="type-testimonial">', 'div'),
    ('<div class="avia-grid-testimonials">', 'div'),
    ('<aside class="widget widget-reviews">', 'aside'),
    ('<div class="cff-all-reviews">', 'div'),
])
def test_a_quoted_container_leaves_the_counted_text(open_tag, tag):
    """Each container shape holds a testimonial in another language; the page's English survives."""
    doc = _quoted(open_tag, tag)
    assert 'Spanish' in LA.languages_in(LA._text_from_html(doc)), (
        'this case would pass on a document with no Spanish in it at all')
    assert 'Spanish' not in LA.languages_in(LA._page_text(doc))
    assert 'English' in LA.languages_in(LA._page_text(doc)), 'the page itself survived'


@pytest.mark.parametrize('open_tag,tag', [
    ('<blockquote>', 'blockquote'),
    ('<div class="testimonial-card">', 'div'),
    ('<aside class="widget widget-reviews">', 'aside'),
])
def test_a_quoted_container_is_recorded_at_rung_one_and_attributed_to_nobody(open_tag, tag):
    """Out of the count but on the record, at rung 1 and with no authorship, since a visitor's
    words have no value on that axis."""
    doc = _quoted(open_tag, tag)
    ev = LA.testimonial_evidence('https://quoted.example/', doc)
    assert [(e.mechanism, e.language, e.sufficiency, e.authorship) for e in ev] == [
        (LA.MECH_TESTIMONIAL, 'Spanish', LA.SUFF_TOKEN, LA.AUTHOR_NONE)]
    assert _QUOTED_SPANISH.split()[0] in ev[0].quote
    assert ev[0].url == 'https://quoted.example/'
    assert ev[0].rules == [], 'no classification rule counts it, so it names none'


def test_the_english_inside_a_quoted_container_is_not_recorded_either():
    """`Result.evidence` never holds English evidence, so an English testimonial has no row."""
    doc = ('<html><body><p>' + _QUOTED_ENGLISH + '</p><div class="testimonial-card"><p>'
           + _QUOTED_ENGLISH + ' It changed everything for our family.</p></div></body></html>')
    assert LA.testimonial_evidence('https://quoted.example/', doc) == []


def test_a_quotation_cannot_count_towards_a_classification():
    """All three things that hold it out of the count: a suppressing rule must not create a reading."""
    assert LA.MECH_TESTIMONIAL not in LA.OWN_MECHANISMS
    assert LA.MECH_SUFFICIENCY[LA.MECH_TESTIMONIAL] == LA.SUFF_TOKEN
    assert LA.SUFF_TOKEN < LA.SUFFICIENCY_COUNTS
    row = LA.Evidence(LA.MECH_TESTIMONIAL, 'https://quoted.example/', _QUOTED_SPANISH, 'Spanish',
                      authorship=LA.AUTHOR_NONE, sufficiency=LA.SUFF_TOKEN)
    assert LA.counted_evidence([row], '') == []
    assert LA.sufficiency_of(row) == LA.SUFF_TOKEN
    assert LA.authorship_of(row, '') == LA.AUTHOR_NONE, (
        'a recorded authorship wins, so the row cannot lift a site up the axis')
    assert LA.classification_for([row], '') == 'english_only'


def test_a_word_inside_a_longer_word_is_not_a_container():
    """`preview` is not a review, which is why the rule is a pattern and not a CSS selector."""
    for cls in ('ios-preview-native-scroll', 'wplinkpreview-description', 'audio-preview',
                'fw-preview-button', 'preview_content', 'big-preview', 'reviewer-photo',
                'tweak-quote-block-alignment-center', 'modern-quote', 'icon-quote-right'):
        assert not LA._is_quoted_element('div', ' class="%s"' % cls), (
            '%s is not a container a testimonial is published in' % cls)
    for cls in ('testimonial-card', 'elementor-testimonial__text', 'et_pb_testimonial_1',
                'insurancehome_section5_testimonial', 'testimonials', 'widget-reviews',
                'TESTIMONIAL-CARD'):
        assert LA._is_quoted_element('div', ' class="%s"' % cls), (
            '%s is a container the corpus shows' % cls)


def test_the_document_itself_is_never_a_quotation():
    """Squarespace writes site-wide settings as classes on the body element, so without this guard
    the word rule would remove the whole document."""
    attrs = ' class="tweak-testimonial-alignment-center"'
    for tag in LA.QUOTED_NEVER:
        assert not LA._is_quoted_element(tag, attrs), '%s is the document, not a part of it' % tag
    assert LA._is_quoted_element('div', attrs), 'the same class on a div is still a container'


def test_a_link_to_a_page_of_testimonials_is_not_a_container():
    """Only `class` and `id` are read: an href or a data attribute names a quotation, it is not one."""
    assert not LA._is_quoted_element('a', ' href="/reviews/"')
    assert not LA._is_quoted_element('div', ' data-testimonial-id="4182"')


def test_a_figure_is_a_quotation_only_when_it_names_who_is_quoted():
    """A `<figure>` also holds photographs and code, so the `<cite>` makes it a quotation."""
    with_cite = ('<html><body><p>' + _QUOTED_ENGLISH + '</p><figure><p>' + _QUOTED_SPANISH
                 + '</p><figcaption><cite>Yolanda P.</cite></figcaption></figure></body></html>')
    without = ('<html><body><p>' + _QUOTED_ENGLISH + '</p><figure><p>' + _QUOTED_SPANISH
               + '</p><figcaption>A summer afternoon in the park</figcaption>'
                 '</figure></body></html>')
    assert 'Spanish' not in LA.languages_in(LA._page_text(with_cite))
    assert 'Spanish' in LA.languages_in(LA._page_text(without))


def test_a_cite_names_the_nearest_figure_and_not_every_one():
    """The inner figure's cite belongs to the inner figure, not the outermost ancestor."""
    doc = ('<html><body><figure><p>' + _QUOTED_ENGLISH + '</p><figure><p>' + _QUOTED_SPANISH
           + '</p><cite>Yolanda P.</cite></figure></figure></body></html>')
    out = LA._page_text(doc)
    assert _QUOTED_SPANISH.split()[0] not in out
    assert _QUOTED_ENGLISH.split()[0] in out


def test_a_quoted_container_that_is_never_closed_leaves_the_document_alone():
    """As in `_without_feeds`: a container with no end tag would otherwise take every byte after it."""
    doc = ('<html><body><div class="testimonial-card"><p>' + _QUOTED_SPANISH + '</p><p>'
           + _QUOTED_ENGLISH + '</p></body></html>')
    assert LA._without_testimonials(doc) == doc
    assert 'English' in LA.languages_in(LA._page_text(doc))


def test_a_document_with_no_quotation_marker_is_read_exactly_as_it_was():
    doc = '<html><body><p>' + _QUOTED_ENGLISH + '</p></body></html>'
    assert LA._without_testimonials(doc) == doc
    assert LA._testimonial_blocks(doc) == []


def test_a_container_inside_a_container_is_recorded_once():
    """A wrapper holding two quotations is one region, not overlapping rows."""
    doc = ('<html><body><section id="testimonials"><blockquote><p>' + _QUOTED_SPANISH
           + '</p></blockquote><blockquote><p>' + _QUOTED_SPANISH
           + '</p></blockquote></section><p>' + _QUOTED_ENGLISH + '</p></body></html>')
    assert len(LA._testimonial_blocks(doc)) == 1
    assert _QUOTED_ENGLISH.split()[0] in LA._page_text(doc)


def test_a_quotation_inside_somebody_elses_feed_is_read_as_the_feed():
    """Feed containers go first, so a testimonial inside a feed is not recorded twice."""
    doc = ('<html><body><p>' + _QUOTED_ENGLISH + '</p><div id="sb_instagram">'
           '<div class="testimonial-card"><p>' + _QUOTED_SPANISH
           + '</p></div></div></body></html>')
    assert LA._testimonial_blocks(doc) == []
    assert 'Spanish' not in LA.languages_in(LA._page_text(doc))


def test_the_browser_reader_and_the_byte_reader_are_built_from_one_pattern():
    """The browser is handed this pattern's source, not a selector, because no CSS selector can
    refuse `preview`. Both readers must decide every class the same way. The JavaScript itself is
    exercised in tests/test_live.py."""
    calls = []

    class _Page(object):
        async def evaluate(self, js, arg=None):
            calls.append((js, arg))
            return 0

    asyncio.run(LA._lift_testimonials(_Page()))
    assert len(calls) == 1
    js, arg = calls[0]
    assert js is LA._QUOTED_JS
    assert arg == [LA.TESTIMONIAL_RX.pattern, list(LA.QUOTED_TAGS), LA.QUOTED_FIGURE_CHILD,
                   list(LA.QUOTED_NEVER)]
    for word in LA.TESTIMONIAL_WORDS:
        assert word in LA.TESTIMONIAL_RX.pattern, '%s is not in the pattern' % word
        assert LA._QUOTED_HINT.search(word), '%s is not in the prefilter' % word
        assert word not in js, (
            'the browser reads the word list off the pattern it is handed and never holds a copy '
            'of its own')
    browser_rx = re.compile(arg[0])
    for cls in ('testimonial-card', 'ios-preview-native-scroll', 'et_pb_testimonial_1',
                'audio-preview', 'widget-reviews', 'reviewer-photo', 'modern-quote',
                'avia-grid-testimonials'):
        assert bool(browser_rx.search(cls)) == LA._is_quoted_element('div', ' class="%s"' % cls), (
            'the two readers disagree about %s' % cls)
    for tag in LA.QUOTED_TAGS:
        assert LA._QUOTED_HINT.search('<' + tag + '>'), '%s is not in the prefilter' % tag
    assert LA._QUOTED_HINT.search('<' + LA.QUOTED_FIGURE_CHILD + '>')


def test_a_re_judged_capture_reads_the_quotation_out_too_and_puts_it_on_the_record():
    """The capture keeps the container, so a re-judge has to remove it and record the same row."""
    doc = _quoted('<div class="testimonial-card">', 'div')
    record = {'url': 'https://quoted.example/', 'classification': 'true_multilingual',
              'languages': ['English', 'Spanish'], 'evidence': [],
              'pages': {'https://quoted.example/': doc}}
    r = LA.rejudge(record)
    assert r.classification == 'english_only'
    assert 'Spanish' not in r.languages
    quoted = [e for e in r.evidence if e.mechanism == LA.MECH_TESTIMONIAL]
    assert [(e.language, e.sufficiency) for e in quoted] == [('Spanish', LA.SUFF_TOKEN)]
    assert LA.counted_evidence(r.evidence, r.machine_translation) == []
    assert r.by_language['Spanish'] == {'authorship': LA.AUTHOR_NONE,
                                        'sufficiency': LA.SUFF_NONE}, (
        'a language seen only in a quotation is on by_language and off languages, which is where '
        'a language on an archive page has always been')


def test_one_sitewide_slider_is_recorded_once_and_not_once_per_page():
    """A footer slider appears on every page; one row, not one per page."""
    doc = _quoted('<div class="testimonial-card">', 'div')
    pages = {'https://quoted.example/': doc,
             'https://quoted.example/services': doc,
             'https://quoted.example/contact': doc}
    r = LA.rejudge({'url': 'https://quoted.example/', 'classification': 'english_only',
                    'languages': ['English'], 'evidence': [], 'pages': pages})
    assert len([e for e in r.evidence if e.mechanism == LA.MECH_TESTIMONIAL]) == 1


def test_the_quoted_rows_come_last_on_the_evidence_list():
    """The hand-coding queue prints the first three rows, so an uncounted quotation goes last."""
    doc = ('<html><body><p>' + _QUOTED_ENGLISH + '</p><p>Ofrecemos ayuda con la escuela de los '
           'ninos, con la vivienda y con las citas legales todas las mananas de la semana en '
           'nuestra oficina del centro, y no hay que pagar nada por este servicio.</p>'
           '<div class="testimonial-card"><p>' + _QUOTED_SPANISH + '</p></div></body></html>')
    r = LA.rejudge({'url': 'https://quoted.example/', 'classification': 'english_only',
                    'languages': ['English'], 'evidence': [],
                    'pages': {'https://quoted.example/': doc}})
    assert r.classification == 'true_multilingual'
    assert [e.mechanism for e in r.evidence][-1] == LA.MECH_TESTIMONIAL
    assert r.evidence[0].mechanism == 'inline_text'


# --------------------------------------- a block of contact details is not prose in any language
#
# Invented blocks in real shapes; no real address belongs in a test.
_CONTACT_PANEL = ('Riverbend Centre 4821 Marlow Rd, Suite 210, Fairhaven, NY 14022 '
                  'Main 555-217-4480 Espanol 555-217-4488 Fax 555-217-4499 '
                  'Monday 9am - 2pm Tuesday 9am - 2pm Wednesday 9am - 2pm Thursday 9am - 4pm')
_LISTING_RESIDUE = ('Fairhaven NY,14022 Save $310,000 House just listed Save 1 2 3 4 5 '
                    '820 Marlow Rd, Riverbend, NY 14031 $340,000 820 Marlow Rd, Riverbend, '
                    'NY 14031 Save 1 2 3 4 5 $268,000 17 Calder Ln, Fairhaven, NY 14022')
_DIRECTORY = ('Box 95086 Fairhaven, NY 14022 555-471-2522 Riverbend State Athletic Commission '
              '(RSAC) 1313 Marlow Street Riverbend, NY 14031 Box 94907 Fairhaven, NY 14022 '
              '555-471-4545 Riverbend State Patrol (RSP) Troop A')
_PROSE = ('Shirika letu la jamii linatoa msaada wa sheria na makazi kwa familia zote katika mji '
          'wetu kila wiki bila malipo yoyote na wafanyakazi wetu wanazungumza lugha yako.')
_PROSE_WITH_DETAILS = ('Tafadhali wasiliana nasi kwa simu 555-217-4480 au barua pepe ili kupanga '
                       'miadi na mshauri wetu kuhusu huduma za makazi elimu na afya kwa wakazi '
                       'wote wapya katika eneo letu kabla ya tarehe 14 Machi 2026.')


@pytest.mark.parametrize('block', [_CONTACT_PANEL, _LISTING_RESIDUE, _DIRECTORY])
def test_a_block_of_contact_details_is_not_offered_to_the_identifier(block):
    """Addresses, telephone numbers and opening hours are not prose, and the identifier names a
    language for any text it is handed."""
    assert len(block) >= LA.AUX_MIN_BLOCK, 'a block this short never reached the identifier anyway'
    assert LA.listing_share(block) > LA.AUX_LISTING_SHARE
    assert not LA._aux_asked(block)


@pytest.mark.parametrize('block', [_PROSE, _PROSE_WITH_DETAILS])
def test_prose_is_offered_to_the_identifier_even_when_it_carries_a_number(block):
    """A paragraph that names a telephone number and a date is still a paragraph."""
    assert LA.listing_share(block) <= LA.AUX_LISTING_SHARE
    assert LA._aux_asked(block)


def test_the_listing_test_reads_an_address_the_way_an_address_is_written():
    """Case matters: `de`, `la`, `in`, `or` and `me` are ordinary words in other languages and state
    codes only in upper case."""
    spanish = ('Nuestra oficina de la comunidad ayuda a las familias con la escuela y la vivienda '
               'en el barrio, y nosotros podemos buscar un interprete para usted cuando lo pida.')
    assert LA.listing_share(spanish) == 0.0
    assert LA.listing_share('VA NE PA TX') == 1.0
    assert LA.listing_share('Rd St Ave Blvd') == 1.0
    assert LA.listing_share('$40 EUR 20 3pm') == pytest.approx(0.75)


def test_the_floor_is_asked_in_every_place_the_auxiliary_reader_splits_blocks():
    """`_aux_languages`, `language_coverage` and `_aux_quote` all ask `_aux_asked`, so the reader
    never quotes a block it did not count."""
    import inspect
    for fn in (LA._aux_languages, LA.language_coverage, LA._aux_quote):
        assert '_aux_asked' in inspect.getsource(fn), (
            '%s splits blocks without asking the floor' % fn.__name__)


def test_the_coverage_denominator_is_not_narrowed_by_the_floor():
    """Taking a refused block out of the denominator would RAISE the coverage of a page that is
    mostly contact panels."""
    import inspect
    src = inspect.getsource(LA.language_coverage)
    assert 'if len(b) >= AUX_MIN_BLOCK]' in src, 'the denominator stopped being every long block'


def test_a_latin_langid_answer_needs_corroboration():
    """langid names a language for any text, including a roster of Latin-script names. These pin
    THE GATES with langid out of the loop: an invented roster meets no letter gate and no word gate."""
    roster = ('BOARD OF DIRECTORS YEAR 2026 RAJESH MANNAKKARA PRESIDENT PRIYA VADAKKEDATH '
              'VICE PRESIDENT SANTHOSHKUMAR ILLIKKAL TREASURER MEERA THAZHEKKARA SECRETARY')
    ada = ('The county will provide reasonable accommodations for persons attending public '
           'meetings, and all meetings of the council are open to every resident of the county.')
    # letter gates: the language's own orthography, absent from English prose
    for lang in ('Maltese', 'Danish', 'Afrikaans', 'Slovenian', 'Finnish'):
        assert LA._script_allows(lang, roster) is False
        assert LA._script_allows(lang, ada) is False
    assert LA._script_allows('Danish', 'Vi tilbyder gratis rådgivning på dit sprog højt og tæt') is True
    assert LA._script_allows('Maltese', 'Aħna noffru għajnuna bćara lill-familji kollha') is True
    # word gates: two distinct closed-class items, which no English block has
    sw = ('Shirika letu linatoa msaada kwa familia zote katika mji wetu kila wiki bila malipo')
    assert LA._script_allows('Swahili', sw) is True
    assert LA._script_allows('Swahili', roster) is False
    assert LA._script_allows('Swahili', ada) is False
    assert LA._script_allows('Javanese', roster) is False
    assert LA._script_allows('Malay', ada) is False
    # Malay's neighbor Indonesian has its own word list, so Malay is pinned both ways: the same
    # sentence with Malaysian forms passes and with Indonesian forms does not. `untuk` and `dengan`
    # are written by both and must not pass alone.
    assert LA._script_allows('Malay', 'Perkhidmatan kami adalah percuma kerana kami menerima '
                                      'bantuan daripada kerajaan negeri') is True
    assert LA._script_allows('Malay', 'Layanan kami gratis karena kami menerima bantuan dari '
                                      'pemerintah provinsi') is False
    assert LA._script_allows('Malay', 'Kami menyediakan bantuan untuk keluarga dengan informasi '
                                      'tentang perumahan dan pendidikan') is False
    # one item alone is a name or a fragment, not a paragraph
    assert LA._script_allows('Swahili', 'The kwa center is open') is False


# ---------------------------------------------------------------------------------------------
# The four-script gate. A switcher row is not written in a language, and identifiers asked about
# one each invent a different answer.


def test_a_row_of_language_names_is_not_a_passage():
    """A switcher rendered as text."""
    row = ('\u09ac\u09be\u0982\u09b2\u09be \u7b80\u4f53\u4e2d\u6587 \ud55c\uad6d\uc5b4 '
           '\u0420\u0443\u0441\u0441\u043a\u0438\u0439 \u0939\u093f\u0928\u094d\u0926\u0940 '
           '\u0c95\u0ca8\u0ccd\u0ca8\u0ca1 \u0ba4\u0bae\u0bbf\u0bb4\u0bcd '
           '\u0627\u0631\u062f\u0648 Espa\u00f1ol Ti\u1ebfng Vi\u1ec7t Kreyol Somali')
    assert LA._script_count(row) >= LA.MENU_SCRIPTS
    assert LA._aux_languages(row * 3, set()) == []


def test_japanese_prose_with_an_english_word_is_not_a_menu():
    """Han, hiragana and katakana are one writing system. Counted separately, a Japanese sentence
    with one English word would be four scripts."""
    ja = ('\u5f53\u30bb\u30f3\u30bf\u30fc\u306f\u3001\u5730\u57df\u306e\u3054\u5bb6\u65cf'
          '\u306b\u7121\u6599\u306eCOVID-19\u691c\u67fb\u3068\u901a\u8a33\u30b5\u30fc\u30d3'
          '\u30b9\u3092\u63d0\u4f9b\u3057\u3066\u3044\u307e\u3059\u3002')
    assert LA._script_count(ja) < LA.MENU_SCRIPTS, LA._script_count(ja)


def test_a_korean_page_naming_itself_in_english_is_not_a_menu():
    """Hangul beside occasional Han and Latin is three, and three is under the threshold. Korean is
    deliberately NOT collapsed into the Japanese entry."""
    ko = ('\ud55c\uad6d\uc778 \ubbf8\uad6d \ud611\ud68c(\u97d3\u56fd\u4eba\u5354\u4f1a)'
          '\ub294 \uc9c0\uc5ed \uac00\uc871\uc744 \uc704\ud574 \ubb34\ub8cc English '
          '\uc218\uc5c5\uc744 \uc81c\uacf5\ud569\ub2c8\ub2e4.')
    assert LA._script_count(ko) < LA.MENU_SCRIPTS, LA._script_count(ko)


def test_a_persian_page_with_an_english_footer_is_not_a_menu():
    """Two scripts. The threshold of four leaves room for a page to name itself and carry an
    address and a policy link."""
    fa = ('\u062f\u0631\u0628\u0627\u0631\u0647 \u062a\u062f\u0631\u06cc\u0633 '
          '\u062e\u0635\u0648\u0635\u06cc \u0628\u06cc\u0634\u062a\u0631 '
          '\u0628\u062f\u0627\u0646\u06cc\u062f Privacy Policy 260 Larkspur Avenue Ashford, IN')
    assert LA._script_count(fa) == 2, LA._script_count(fa)


def test_the_script_counter_reads_a_fullwidth_letter_as_latin():
    """The script word is matched anywhere in the character's name, so `FULLWIDTH LATIN CAPITAL
    LETTER A` counts as Latin."""
    assert LA._script_of('\uff21') == 'LATIN'
    assert LA._script_of('A') == 'LATIN'
    assert LA._script_of('\u4e2d') == 'CJK'
    assert LA._script_of('\u3042') == 'CJK'
    assert LA._script_of('\u30a2') == 'CJK'
    assert LA._script_of('\ud55c') == 'HANGUL'
    assert LA._script_of('1') == ''


# ---------------------------------------------------------------------------------------------
# Tibetan and Sorani in the auxiliary table, and Nepali deliberately left out of it.

_TIBETAN = ('\u0f56\u0f7c\u0f51\u0f0b\u0f66\u0f90\u0f51\u0f0b\u0f51\u0f44\u0f0b'
            '\u0f51\u0f42\u0f7a\u0f0b\u0f56\u0f0b\u0f62\u0f92\u0fb1\u0f0b'
            '\u0f58\u0f5a\u0fb2\u0f0d ') * 12


def test_the_tibetan_gate_is_the_tibetan_range_and_nothing_else():
    """No other language in these inventories writes Tibetan script, so the range is the gate."""
    english = ('The center offers classes and legal help to families in the county every week of '
               'the year. ') * 3
    assert LA._script_allows('Tibetan', _TIBETAN) is True
    assert LA._script_allows('Tibetan', english) is False


def test_tibetan_and_sorani_are_in_the_auxiliary_table():
    """`bo` and `ckb`. lid.176 has a Sorani model, so its `ckb` answer is kept as well as the
    SORANI_HOSTS rename of a Persian answer."""
    assert LA.AUX_ISO.get('bo') == 'Tibetan'
    assert LA.AUX_ISO.get('ckb') == 'Kurdish'
    assert 'Tibetan' not in LA.COVERED, 'a covered name is filtered out of the auxiliary reading'


def test_nepali_is_left_out_of_the_identifier_and_read_by_the_script_instead():
    """`ne` is out because Nepali is in COVERED and `_aux_languages` filters a covered name, so an
    entry could never fire. SWITCHER_ONLY holds names a switcher offers and the reader cannot read,
    and the reader can read Nepali."""
    assert 'ne' not in LA.AUX_ISO
    assert 'Nepali' in LA.COVERED
    assert 'Nepali' not in LA.SWITCHER_ONLY
    assert LA.SWITCHER_ONLY == frozenset(), (
        'a name in this set is a name the switcher reports and the reader cannot: %s'
        % sorted(LA.SWITCHER_ONLY))


def test_the_tibetan_entry_is_wired_and_the_solo_run_is_what_releases_it():
    """End to end. One long Tibetan block is under AUX_MIN_BLOCKS; `AUX_SOLO_RUN` releases it,
    because a long run in one block is a passage and a short proper name is not."""
    pytest.importorskip('fasttext')
    if LA._ft() is None:
        pytest.skip('the identifier could not load in this environment')
    code, conf = LA._lid(_TIBETAN)
    assert code == 'bo' and conf > 0.9, (code, conf)
    assert LA._aux_names(code, _TIBETAN) == ['Tibetan']
    assert LA._aux_languages(_TIBETAN, set()) == ['Tibetan']
    assert LA._aux_solo('Tibetan', _TIBETAN) is True
    # with the solo rule disabled the block is refused, so the rule is what releases it
    saved = LA.AUX_SOLO_RUN
    try:
        LA.AUX_SOLO_RUN = 10 ** 9
        assert LA._aux_languages(_TIBETAN, set()) == []
    finally:
        LA.AUX_SOLO_RUN = saved


# ---------------------------------------------------------------------------------------------
# `failure_kind`, on the note shapes the audit writes.

_FAILURE_NOTES = [
    ('HTTP 403 on the home page, 214-character body (home read retried once)', 'http_403'),
    ('HTTP 403 on the home page, 49-character body (home read retried once)', 'http_403'),
    ('HTTP 404 on the home page, 62-character body (home read retried once)', 'http_404'),
    ('robots.txt disallowed the home page, so the site was not read', 'robots_disallow'),
    ("a third-party directory profile, not the organization's own website", 'directory_profile'),
    ('empty body (HTTP 200) (home read retried once)', 'empty_body'),
    ('bot wall', 'bot_wall'),
    ('TimeoutError (home read retried once)', 'timeout'),
    ('ValueError: Invalid IPv6 URL', 'malformed_address'),
    ('Error (home read retried once)', 'unspecified_error'),
    ("a parked or expired domain, not the organization's own website", 'parked_domain'),
    (LA.HIJACKED_NOTE, 'hijacked_domain'),
]

# Transport failures, in the strings `_error_note` writes.
_TRANSPORT_NOTES = [
    ('Error: net::ERR_HTTP2_PROTOCOL_ERROR (home read retried once)', 'protocol_error'),
    ('Error: net::ERR_EMPTY_RESPONSE (home read retried once)', 'protocol_error'),
    ('Error: net::ERR_CONNECTION_CLOSED (home read retried once)', 'connection_closed'),
    ('Exception: Connection closed while reading from the driver', 'connection_closed'),
    ('Error: net::ERR_CONNECTION_TIMED_OUT (home read retried once)', 'timeout'),
]
_FAILURE_NOTES += _TRANSPORT_NOTES


@pytest.mark.parametrize('note,want', _FAILURE_NOTES,
                         ids=[w for _n, w in _FAILURE_NOTES])
def test_failure_kind_names_the_mechanism(note, want):
    """A note interpolates details such as the body length, so counting raw notes splits one
    failure into many."""
    assert LA.failure_kind(note) == want


def test_failure_kind_is_empty_for_a_site_that_was_read():
    """A site that was read has no failure to name."""
    r = LA.Result(url='https://x.example/', classification='english_only', note='read 15 pages')
    assert LA.failure_kind(r) == ''
    assert LA.failure_kind({'classification': 'true_multilingual', 'note': 'anything'}) == ''


@pytest.mark.parametrize('label,ch,want', [
    ('base block',                  'م', True),
    ('Arabic Supplement',           'ݖ', True),
    ('Arabic Extended-B',           'ࡲ', True),
    ('Arabic Extended-A',           'ࢠ', True),
    ('Presentation Forms-A',        'ﭐ', True),
    ('Presentation Forms-B, first', 'ﹰ', True),
    ('Presentation Forms-B, last',  'ﻼ', True),
    ('the byte order mark',         '﻿', False),
    ('Hebrew',                      'א', False),
    ('Syriac',                      'ܐ', False),
    ('Thaana',                      'ހ', False),
])
def test_the_arabic_class_covers_the_script_and_stops_at_the_byte_order_mark(label, ch, want):
    """The class covers the script's blocks and nothing else. Presentation Forms-B ends at U+FEFF,
    the byte order mark, so a range written to the block boundary would read a BOM as Arabic.
    """
    import re
    pat = dict(LA.SCRIPTS)['Arabic']
    assert bool(re.search(pat, ch)) is want, label


def test_a_bom_does_not_put_a_page_into_a_script():
    """The same check on a page rather than a character."""
    import re
    pat = dict(LA.SCRIPTS)['Arabic']
    assert not re.search(pat, '﻿Welcome to our clinic. Office hours are nine to five.')
    assert re.search(pat, '﻿مرحبا بكم')


class _FakeControl:
    """The two evaluate() probes `_accessible_label` makes, and nothing else."""

    def __init__(self, aria=None, title=None, alt=None, raise_on=()):
        self.aria, self.title, self.alt, self.raise_on = aria, title, alt, raise_on

    async def evaluate(self, how):
        for key, val in (('aria-label', self.aria), ('title', self.title), ('img', self.alt)):
            if key in how:
                if key.split('-')[0] in self.raise_on:
                    raise RuntimeError('element detached')
                return val
        return None


@pytest.mark.parametrize('label,aria,title,alt,want', [
    ('aria-label first',        'Espanol', 'x', 'y', 'Espanol'),
    ('title when aria is gone',  None, 'Kreyol', 'y', 'Kreyol'),
    ('the alt of a flag image',  None, None, 'Tieng Viet', 'Tieng Viet'),
    ('nothing at all',           None, None, None, ''),
    ('whitespace is nothing',    '  ', ' ', '', ''),
])
def test_a_control_with_no_text_is_read_from_its_accessible_name(label, aria, title, alt, want):
    """An anchor holding only a flag image has no inner_text, so the label falls back to the
    accessible name a screen reader announces."""
    el = _FakeControl(aria=aria, title=title, alt=alt)
    assert asyncio.run(LA._accessible_label(el)) == want, label


def test_reading_the_accessible_name_never_raises():
    """A control detached between query and read must not break the page's click step."""
    el = _FakeControl(aria='Espanol', raise_on=('aria', 'title', 'img'))
    assert asyncio.run(LA._accessible_label(el)) == ''


@pytest.mark.parametrize('text', ['Menu', 'Search', 'Close', 'Home', 'Language', 'Select language',
                                  'Open navigation', 'Facebook', 'Translate', 'flag of Mexico',
                                  'Spanish version of this page', 'en', 'es'])
def test_an_accessible_name_admits_nothing_the_visible_text_would_not(text):
    """The fallback finds a label but does not lower the bar it has to clear. None of these common
    accessible names is a language control."""
    assert not (len(text) <= LA.LANGLABEL_MAX and LA._langlabel(text))


@pytest.mark.parametrize('text', ['Espanol', 'Kreyol Ayisyen', 'Tieng Viet'])
def test_the_autonyms_it_is_meant_to_find_do_clear_the_gates(text):
    assert len(text) <= LA.LANGLABEL_MAX and LA._langlabel(text)


def _written_off_note(attempts=3, last=''):
    """The note `written_off` builds, rebuilt from the same constants.

    Not a copied string: if the wording moves and the pattern does not, this fails here instead of
    silently reclassifying every dead-driver row in a published store.
    """
    note = (f'no page, and back in under {LA.DEAD_SECONDS:g}s, on {attempts} '
            f'{LA.DEAD_DRIVER_NOTE}: a site that answers nothing and a dead driver look the '
            f'same from here')
    return note + (f'. last attempt: {last}' if last else '')


@pytest.mark.parametrize('last', [
    '',
    'HTTP 403 on the home page, 214-character body (home read retried once)',
    'Error (home read retried once)',
    'robots.txt disallowed the home page, so the site was not read',
    'TimeoutError (home read retried once)',
    'Error: net::ERR_HTTP2_PROTOCOL_ERROR (home read retried once)',
])
def test_a_site_that_answered_nothing_on_every_driver_has_its_own_kind(last):
    """Empty and instant on every driver is not a finding about the site, so a study can set these
    rows aside. The note also holds the last attempt's words, such as `HTTP 403`, so this pattern
    is tested FIRST or the row would be classified by them.
    """
    assert LA.failure_kind(_written_off_note(last=last)) == 'no_page_any_driver'


def test_the_dead_driver_kind_does_not_swallow_an_ordinary_failure():
    """Every other note keeps its own family."""
    for note, want in _FAILURE_NOTES:
        assert LA.failure_kind(note) == want


def test_failure_kind_takes_a_result_a_dict_or_a_note():
    note = 'robots.txt disallowed the home page, so the site was not read'
    r = LA.Result(url='https://x.example/', classification='unreachable', note=note)
    assert LA.failure_kind(r) == 'robots_disallow'
    assert LA.failure_kind({'classification': 'unreachable', 'note': note}) == 'robots_disallow'
    assert LA.failure_kind(note) == 'robots_disallow'


def test_every_kind_it_returns_is_in_the_published_vocabulary():
    """Otherwise the closed list is not closed and a consumer cannot enumerate it."""
    for note, want in _FAILURE_NOTES:
        assert want in LA.FAILURE_KINDS
    assert LA.failure_kind('something nobody has seen before') == 'other'
    assert 'other' in LA.FAILURE_KINDS


def test_the_specific_patterns_are_tested_before_the_catch_all():
    """Order matters: the catch-all `Error (home read retried once)` would otherwise swallow every
    named mechanism that mentions an error."""
    assert LA.failure_kind('TimeoutError (home read retried once)') == 'timeout'
    assert LA.failure_kind('ValueError: Invalid IPv6 URL') == 'malformed_address'
    kinds = [k for k, _rx in LA._FAILURE_PATTERNS]
    assert kinds[-1] == 'unspecified_error', kinds


# ---------------------------------------------------------------------------------------------
# The solo-run rule. AUX_MIN_BLOCKS counts blocks, a proxy that fails in both directions; both are
# pinned.

_SOLO_TIBETAN = ('\u0f56\u0f7c\u0f51\u0f0b\u0f66\u0f90\u0f51\u0f0b\u0f51\u0f44\u0f0b'
                 '\u0f51\u0f42\u0f7a\u0f0b\u0f56\u0f0b\u0f62\u0f92\u0fb1\u0f0b'
                 '\u0f58\u0f5a\u0fb2\u0f0d') * 20
_SOLO_TAMIL_TITLE = ('Events - RCAA 01 Nov \u0baf\u0bbe\u0bb4\u0bcd\u0baa\u0bcd\u0baa'
                     '\u0bbe\u0ba3 \u0ba8\u0bbe\u0ba4 (Yazhpana Nada Samarpanam) 18:00 - '
                     '00:00 Riverbend School of Music and Dance, Ashford, NY')


def test_a_long_run_lets_one_block_name_a_language():
    """A long Tibetan passage in ONE block names the language although the block count is not met."""
    assert LA._aux_solo('Tibetan', _SOLO_TIBETAN) is True
    assert LA._longest_run(_SOLO_TIBETAN,
                           LA.AUX_SCRIPT_RX['Tibetan'].pattern) >= LA.AUX_SOLO_RUN


def test_a_proper_name_in_another_script_does_not():
    """The other direction: a concert's name in Tamil script inside an English listing."""
    assert LA._aux_solo('Tamil', _SOLO_TAMIL_TITLE) is False


def test_a_latin_script_auxiliary_language_can_never_qualify_alone():
    """Deliberate, to keep injected advertising out. AUX_SCRIPT has no entry for Finnish, Czech,
    Dutch or Swedish, since their script does not separate them from English, so there is no run to
    measure and two blocks are still required."""
    for lang in ('Finnish', 'Czech', 'Dutch', 'Swedish', 'Greek'):
        long_latin = 'kasino ja bonus ja ilmaiskierroksia netissa ' * 20
        if lang == 'Greek':
            continue
        assert LA.AUX_SCRIPT.get(lang) is None, lang
        assert LA._aux_solo(lang, long_latin) is False, lang


def test_the_threshold_is_the_block_length_and_not_a_new_number():
    """AUX_MIN_BLOCK is how much text the identifier needs, so a run as long as a qualifying block
    is a passage. The bounds are the longest proper-name run (32) and the shortest passage (964)
    seen in single-block findings."""
    assert LA.AUX_SOLO_RUN == LA.AUX_MIN_BLOCK
    assert 32 < LA.AUX_SOLO_RUN < 964


def test_one_block_of_tibetan_now_names_it_and_a_tamil_title_does_not():
    """End to end through `_aux_languages`, where the block count is applied."""
    pytest.importorskip('fasttext')
    if LA._ft() is None:
        pytest.skip('the identifier could not load in this environment')
    assert LA._aux_languages(_SOLO_TIBETAN, set()) == ['Tibetan']
    assert LA._aux_languages(_SOLO_TAMIL_TITLE, set()) == []
