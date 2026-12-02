# -*- coding: utf-8 -*-
"""Known-answer cases for the switcher reader.

The first fragments are rendered HTML from real sites, trimmed to their first few options. The
three traps they guard:

  Google's menu lists far more languages than this package can name, so a share-of-labels test
  would reject the commonest switcher there is.

  A country dropdown's codes (`AF`, `AM`, `BG`) are also language codes, so resolving the code
  without requiring a language label reads languages off a donation form.

  A directory's provider-language facet has only language labels. It is rejected on its values,
  which are search slugs, and on its container, which names no vendor.
"""
import pytest

from langaccess import core as LA

# ------------------------------------------------------------------------------------------------
# A provider directory page: the Google Translate combo box, built at runtime, and the
# provider-language facet beside it.
GOOG_COMBO = (
    '<select class="goog-te-combo" aria-label="Language Translate Widget">'
    '<option value="">Select Language</option><option value="ab">Abkhaz</option>'
    '<option value="ace">Acehnese</option><option value="ach">Acholi</option>'
    '<option value="aa">Afar</option><option value="af">Afrikaans</option>'
    '<option value="sq">Albanian</option><option value="alz">Alur</option></select>')

PROVIDER_FACET = (
    '<select name="_sft_providers_language[]" class="sf-input-select" title="">'
    '<option class="sf-level-0 sf-item-0 sf-option-active" selected="selected" data-sf-count="0"'
    ' data-sf-depth="0" value="">All Provider Languages</option>'
    '<option class="sf-level-0 sf-item-181" data-sf-count="1" data-sf-depth="0"'
    ' value="200-languages">200 languages&nbsp;&nbsp;(1)</option>'
    '<option class="sf-level-0 sf-item-95" data-sf-count="1" data-sf-depth="0"'
    ' value="albanian">Albanian&nbsp;&nbsp;(1)</option>'
    '<option class="sf-level-0 sf-item-97" data-sf-count="3" data-sf-depth="0"'
    ' value="arabic">Arabic&nbsp;&nbsp;(3)</option>'
    '<option class="sf-level-0 sf-item-98" data-sf-count="1" data-sf-depth="0"'
    ' value="armenian">Armenian&nbsp;&nbsp;(1)</option>'
    '<option class="sf-level-0 sf-item-99" data-sf-count="1" data-sf-depth="0"'
    ' value="asl">ASL&nbsp;&nbsp;(1)</option></select>')

# A Gravity Forms country field, and a real GTranslate switcher from the same document.
COUNTRY_DROPDOWN = (
    '<select name="input_6.6" id="input_23_6_6" aria-required="false">'
    '<option value="" selected=""></option><option value="Afghanistan">Afghanistan</option>'
    '<option value="Albania">Albania</option><option value="Algeria">Algeria</option>'
    '<option value="American Samoa">American Samoa</option>'
    '<option value="Andorra">Andorra</option><option value="Angola">Angola</option></select>')

# the same list with ISO country codes as values, which are also language codes
COUNTRY_DROPDOWN_CODED = (
    '<select name="country" id="country">'
    '<option value="AF">Afghanistan</option><option value="AL">Albania</option>'
    '<option value="AM">Armenia</option><option value="BG">Bulgaria</option>'
    '<option value="AR">Argentina</option><option value="SO">Somalia</option></select>')

GTRANSLATE_ANCHORS = (
    '<a href="#" class="nturl" data-gt-lang="af">'
    '<img data-gt-lazy-src="/wp-content/plugins/gtranslate/flags/svg/af.svg" alt="af">'
    ' Afrikaans</a>'
    '<a href="#" class="nturl" data-gt-lang="sq">'
    '<img data-gt-lazy-src="/wp-content/plugins/gtranslate/flags/svg/sq.svg" alt="sq">'
    ' Albanian</a>'
    '<a href="#" class="nturl" data-gt-lang="am">'
    '<img data-gt-lazy-src="/wp-content/plugins/gtranslate/flags/svg/am.svg" alt="am">'
    ' Amharic</a>'
    '<a href="#" class="nturl" data-gt-lang="ar">'
    '<img data-gt-lazy-src="/wp-content/plugins/gtranslate/flags/svg/ar.svg" alt="ar">'
    ' Arabic</a>')

# WPML: autonym labels, codes in hreflang. Six anchors, one of them English.
WPML_ANCHORS = (
    '<a href="https://www.example.org/immigration-justice-project/" hreflang="en" lang="en"'
    ' class="wpml-ls-link"><span class="wpml-ls-native">English</span></a>'
    '<a href="https://www.example.org/es/proyecto/" hreflang="es" lang="es"'
    ' class="wpml-ls-link"><span class="wpml-ls-native">Español</span></a>'
    '<a href="https://www.example.org/ko/x/" hreflang="ko" lang="ko"'
    ' class="wpml-ls-link"><span class="wpml-ls-native">한국어</span></a>'
    '<a href="https://www.example.org/ru/x/" hreflang="ru" lang="ru"'
    ' class="wpml-ls-link"><span class="wpml-ls-native">Русский</span></a>'
    '<a href="https://www.example.org/ar/x/" hreflang="ar" lang="ar"'
    ' class="wpml-ls-link"><span class="wpml-ls-native">العربية</span></a>'
    '<a href="https://www.example.org/fr/projet/" hreflang="fr" lang="fr"'
    ' class="wpml-ls-link"><span class="wpml-ls-native">Français</span></a>')

# A Google Translate skin that writes the language name into data-lang instead of a code.
DATA_LANG_ANCHORS = (
    '<a href="#" class="Afrikaans" data-lang="Afrikaans">Afrikaans</a>'
    '<a href="#" class="Albanian" data-lang="Albanian">Albanian</a>'
    '<a href="#" class="Arabic" data-lang="Arabic">Arabic</a>'
    '<a href="#" class="Armenian" data-lang="Armenian">Armenian</a>')


def _page(*fragments):
    return '<html><body>' + ''.join(fragments) + '</body></html>'


# ------------------------------------------------------------------------------------------------
# the traps


def test_the_google_combo_is_read_however_many_it_cannot_name():
    """The answer is the names the package knows plus a count of the ones it does not."""
    langs, unresolved = LA.switcher_languages(_page(GOOG_COMBO))
    assert 'Afrikaans' in langs and 'Albanian' in langs
    # Abkhaz, Acehnese, Acholi, Afar and Alur have no name here, so they are counted
    assert unresolved == 5
    # the menu's own prompt is neither named nor counted
    assert 'Select Language' not in langs


def test_a_provider_language_facet_is_not_a_switcher():
    """Every label is a language, so only the values and the container can reject it."""
    langs, unresolved = LA.switcher_languages(_page(PROVIDER_FACET))
    assert langs == []
    assert unresolved == 0


def test_the_facet_does_not_contaminate_the_combo_on_the_same_page():
    """On one document the combo is read and the facet refused: groups are judged separately."""
    langs, _ = LA.switcher_languages(_page(GOOG_COMBO, PROVIDER_FACET))
    assert 'Afrikaans' in langs
    # `ASL` and `200 languages` are the facet's, and neither is a language this tool would name
    assert 'Albanian' in langs      # the combo's, not the facet's: the combo carries `sq`
    assert len(langs) == 2


@pytest.mark.parametrize('markup', [COUNTRY_DROPDOWN, COUNTRY_DROPDOWN_CODED])
def test_a_country_dropdown_is_not_a_switcher(markup):
    """`AM` is Armenia to a form and Amharic to a language table, so the label must name a
    language."""
    assert LA.switcher_languages(_page(markup)) == ([], 0)


def test_the_country_dropdown_does_not_contaminate_the_real_switcher_beside_it():
    langs, _ = LA.switcher_languages(_page(COUNTRY_DROPDOWN, GTRANSLATE_ANCHORS))
    assert langs == ['Afrikaans', 'Albanian', 'Amharic', 'Arabic']


# ------------------------------------------------------------------------------------------------
# what the reader answers


def test_a_code_names_a_language_whose_autonym_the_package_has_no_word_for():
    """WPML labels options with autonyms; an autonym the package lacks is named by hreflang."""
    langs, unresolved = LA.switcher_languages(_page(WPML_ANCHORS))
    assert langs == ['Arabic', 'French', 'Korean', 'Russian', 'Spanish']
    assert unresolved == 0


def test_a_signalled_group_does_not_need_a_code_at_all():
    """A group signaled by data-lang names is read without codes."""
    langs, _ = LA.switcher_languages(_page(DATA_LANG_ANCHORS))
    assert langs == ['Afrikaans', 'Albanian', 'Arabic', 'Armenian']


def test_english_is_resolved_and_then_left_out():
    """English must resolve, or it would count as unresolved, and be left out of the answer, as
    `languages` leaves it out."""
    two = _page('<a hreflang="en" href="/">English</a><a hreflang="es" href="/es/">Español</a>')
    langs, unresolved = LA.switcher_languages(two)
    assert langs == ['Spanish']
    assert unresolved == 0
    # English counts towards the two that make a list
    assert LA.SWITCHER_MIN == 2


def test_one_language_link_is_not_a_switcher():
    """A single Español link is a route, which `_routes` collects. A list is two or more."""
    one = _page('<a hreflang="es" href="/es/">Español</a>')
    assert LA.switcher_languages(one) == ([], 0)


def test_a_document_with_no_switcher_answers_nothing():
    assert LA.switcher_languages('<html><body><p>We serve immigrants.</p></body></html>') == ([], 0)
    assert LA.switcher_languages('') == ([], 0)
    assert LA.switcher_languages(None) == ([], 0)


def test_a_name_appears_once_however_many_controls_carry_it():
    """A page can render the same switcher in its header and its footer."""
    langs, _ = LA.switcher_languages(_page(GTRANSLATE_ANCHORS, GTRANSLATE_ANCHORS))
    assert langs == ['Afrikaans', 'Albanian', 'Amharic', 'Arabic']


def test_the_unresolved_count_is_of_distinct_entries_too():
    """Two copies of one menu give the same unresolved count as one."""
    once = LA.switcher_languages(_page(GOOG_COMBO))
    twice = LA.switcher_languages(_page(GOOG_COMBO, GOOG_COMBO))
    assert once == twice == (['Afrikaans', 'Albanian'], 5)


def test_the_vocabulary_only_names_languages_the_package_already_knows():
    """A switcher name the page reader cannot detect must be declared in SWITCHER_ONLY.

    Such a name is one `switcher_languages` can report and `languages` never can, so a reader
    comparing the two fields has to know which silence is an instrument limit. A language with no
    name in the package counts as unresolved instead of getting a name here.

    Membership is tested against AUX_NAMES, not `AUX_ISO.values()`: the auxiliary reader returns
    names (Kurdish for Sorani) that langid has no code for.
    """
    known = LA.COVERED | set(LA.AUX_NAMES) | {LA.SWITCHER_ENGLISH}
    assert set(LA.LANG_CODE.values()) - known == set(LA.SWITCHER_ONLY)
    assert set(LA.LANG_TOKEN.values()) - known == set(LA.SWITCHER_ONLY)
    # Empty now. A new switcher-only name fails the two assertions above until it is added to
    # SWITCHER_ONLY with a reason.
    assert LA.SWITCHER_ONLY == frozenset()
    # every alias points at a name the package can read or has declared it cannot
    assert set(LA.SWITCHER_ALIAS.values()) <= known | set(LA.SWITCHER_ONLY)
    # languages with detectors are not in the declared set
    for name in ('Burmese', 'Hmong', 'Pashto', 'Kurdish'):
        assert name not in LA.SWITCHER_ONLY
        assert name in known


def test_every_label_the_capture_carries_for_the_four_added_languages_resolves():
    """Labels as stored documents write them. SWITCHER_TRIM drops the bracket in Google's
    `Myanmar (Burmese)`; both Kurdish options resolve to one name, so they count once."""
    seen = {
        'Hmong': 'Hmong', 'Hmoob': 'Hmong',
        'Pashto': 'Pashto', 'پښتو': 'Pashto',
        'Myanmar (Burmese)': 'Burmese', 'Myanmar': 'Burmese', 'မြန်မာ': 'Burmese',
        'Kurdish (Kurmanji)': 'Kurdish', 'Kurdish (Sorani)': 'Kurdish', 'Kurdish': 'Kurdish',
        'Kurdî (KU)': 'Kurdish',
    }
    for label, want in seen.items():
        assert LA._lookup_language(LA.LANG_TOKEN, label) == want, label
    for code, want in {'my': 'Burmese', 'hmn': 'Hmong', 'ps': 'Pashto',
                       'ku': 'Kurdish', 'ckb': 'Kurdish', 'kmr': 'Kurdish'}.items():
        assert LA._lookup_language(LA.LANG_CODE, code) == want, code


def test_a_switcher_only_language_is_reportable_and_undetectable():
    """A SWITCHER_ONLY name can be read off a menu and never off a page."""
    for name in LA.SWITCHER_ONLY:
        assert name in set(LA.LANG_TOKEN.values())
        assert name not in LA.COVERED
        assert name not in LA.AUX_NAMES


# ------------------------------------------------------------------------------------------------
# what it must NOT do


def test_the_switcher_moves_no_classification():
    """The field is descriptive: it is not evidence and the classification functions never see it."""
    ev = [LA.Evidence('inline_text', 'https://x.org/', 'Nuestros servicios', 'Spanish')]
    before = LA.classification_for(ev, 'Google Translate')
    r = LA.Result(url='https://x.org/')
    r.evidence = ev
    r.switcher_languages = ['Korean', 'Somali', 'Vietnamese']
    r.switcher_unresolved = 60
    assert LA.classification_for(r.evidence, 'Google Translate') == before
    assert [LA._ev_lang(e) for e in LA.counted_evidence(r.evidence, 'Google Translate')] == \
        [LA._ev_lang(e) for e in LA.counted_evidence(ev, 'Google Translate')]


def test_the_switcher_is_not_the_organizations_own_writing():
    """A widget menu says nothing about what the organization wrote."""
    html = _page(GOOG_COMBO)
    langs, _ = LA.switcher_languages(html)
    assert len(langs) >= 2
    ev = []                                     # the crawl found no non-English text anywhere
    assert LA.counted_evidence(ev, 'Google Translate') == []
    assert LA.classification_for(ev, 'Google Translate') == 'machine_translate'


def test_the_fields_survive_the_round_trip_to_json():
    r = LA.Result(url='https://x.org/')
    r.switcher_languages = ['Somali', 'Spanish']
    r.switcher_unresolved = 12
    d = r.to_dict()
    assert d['switcher_languages'] == ['Somali', 'Spanish']
    assert d['switcher_unresolved'] == 12


def test_a_result_that_was_never_asked_has_the_unrecorded_default():
    """A row without the field reads as an empty list and a zero."""
    r = LA.Result(url='https://x.org/')
    assert r.switcher_languages == []
    assert r.switcher_unresolved == 0


# ------------------------------------------------------------------------------------------------
# the stored capture


def test_rejudge_reads_the_switcher_off_the_stored_document():
    """A stored page is `page.content()`, the document the menu is rendered in, so the field
    reproduces exactly and is not listed as unreproducible."""
    rec = {'url': 'https://z.org/', 'classification': 'machine_translate', 'note': '', 'pages_read': 1,
           'audited_at': '2026-07-30T00:00:00Z', 'tool_version': '0.2.0', 'evidence': [],
           'pages': {'https://z.org/': _page(
               '<div id="google_translate_element"></div>', GOOG_COMBO,
               '<p>We serve immigrants and refugees in the county.</p>')}}
    r = LA.rejudge(rec)
    assert r.switcher_languages == ['Afrikaans', 'Albanian']
    assert r.switcher_unresolved == 5
    assert LA.REJUDGE_CLICKED_CONTROLS in r.unreproducible
    assert not any('switcher' in reason for reason in r.unreproducible)


def test_rejudge_of_a_record_with_no_switcher_answers_empty():
    rec = {'url': 'https://z.org/', 'classification': 'english_only', 'note': '', 'pages_read': 1,
           'audited_at': '2026-07-30T00:00:00Z', 'tool_version': '0.2.0', 'evidence': [],
           'pages': {'https://z.org/': _page('<p>We serve immigrants and refugees.</p>')}}
    r = LA.rejudge(rec)
    assert r.switcher_languages == []
    assert r.switcher_unresolved == 0


# ------------------------------------------------------------------------------------------------
# the platform declaration
#
# Fragments below are synthetic: what is pinned is which structures are read and which refused.
# A Wix menu is drawn by JavaScript, so the document holds no clickable control, but it declares
# each language and the address of its tree in a `siteLanguages` structure.

_WIX_ENTRY = ('{"languageCode":"%s","locale":"%s","countryCode":"%s","resolutionMethod":'
              '"Subdirectory","url":"%s","visitorPrimary":%s,"name":"%s","seoLang":"%s",'
              '"localizedName":"%s","isPrimaryLanguage":%s,"status":"%s"}')
_WIX_PT = _WIX_ENTRY % ('pt', 'pt-pt', 'PRT', 'https://x.example/pt', 'false', 'Portuguese',
                        'pt-pt', 'Portugues', 'false', 'Active')
_WIX_EN = _WIX_ENTRY % ('en', 'en-us', 'USA', 'https://x.example/', 'true', 'English',
                        'en-us', 'English', 'true', 'Active')


def _wix(*entries):
    return _page('<script>window.__cfg={"siteLanguages":[' + ','.join(entries) + ']};</script>'
                 '<p>The center offers classes and legal help to families in the county.</p>')


def test_a_wix_declaration_names_the_language_no_control_names():
    """No clickable switcher, and a declaration that the site is also in Portuguese."""
    assert LA.switcher_languages(_wix(_WIX_PT, _WIX_EN)) == (['Portuguese'], 0)


def test_a_declaration_gives_the_address_of_the_tree_it_names():
    langs, unresolved, roots, off = LA.declared_languages(_wix(_WIX_PT, _WIX_EN),
                                                          'https://x.example/')
    assert langs == ['Portuguese'] and unresolved == []
    assert roots == ['https://x.example/pt'], 'the crawl reads this, and reads the page it reaches'
    assert off == {'alternates': 0, 'languages': []}, 'nothing left the site, so nothing is noted'


def test_a_language_the_owner_switched_off_is_not_on_offer():
    off = _WIX_ENTRY % ('pt', 'pt-pt', 'PRT', 'https://x.example/pt', 'false', 'Portuguese',
                        'pt-pt', 'Portugues', 'false', 'Inactive')
    assert LA.switcher_languages(_wix(off, _WIX_EN)) == ([], 0)


def test_a_declaration_off_another_site_keeps_its_language_and_says_the_address_left():
    """An entry naming another host keeps its language, and the address is recorded as off-site."""
    other = _WIX_ENTRY % ('pt', 'pt-pt', 'PRT', 'https://elsewhere.example/pt', 'false',
                          'Portuguese', 'pt-pt', 'Portugues', 'false', 'Active')
    langs, unresolved, roots, off = LA.declared_languages(_wix(other, _WIX_EN),
                                                          'https://x.example/')
    assert langs == ['Portuguese'] and unresolved == []
    assert roots == [], "the crawl still does not fetch somebody else's page"
    assert off == {'alternates': 1, 'languages': ['Portuguese']}


def test_the_county_that_lapsed_declares_turkish_and_says_the_address_left():
    """A lapsed domain serving a Turkish page with one off-site alternate.

    The language is named and the off-site observation recorded beside it. Refusing off-site
    languages would also remove languages that organizations publish on a second domain of their
    own, and no document can tell the two apart.
    """
    head = '<link rel="alternate" hreflang="tr" href="https://tr.gambling-mirror11.example/"/>'
    langs, unresolved, roots, off = LA.declared_languages(_page(head), 'https://lapsed.example/')
    assert langs == ['Turkish'] and unresolved == [] and roots == []
    assert off == {'alternates': 1, 'languages': ['Turkish']}
    assert LA.switcher_languages(_page(head)) == (['Turkish'], 0), (
        'the menu is what a visitor is offered, and a visitor clicking it is offered Turkish')


def test_a_locale_subdomain_did_not_leave_the_site():
    """The observation uses `_same_site`, so `es.` of the site's own domain is not off-site."""
    head = '<link rel="alternate" hreflang="es" href="https://es.x.example/"/>'
    langs, _un, roots, off = LA.declared_languages(_page(head), 'https://x.example/')
    assert langs == ['Spanish'] and roots == ['https://es.x.example/']
    assert off == {'alternates': 0, 'languages': []}


def test_a_language_declared_both_here_and_elsewhere_is_not_named_as_off_site():
    """`languages` in the observation lists only languages no on-site alternate named."""
    head = ('<link rel="alternate" hreflang="es" href="/es/"/>'
            '<link rel="alternate" hreflang="es-mx" href="https://partner.example/es/"/>'
            '<link rel="alternate" hreflang="vi" href="https://partner.example/vi/"/>')
    langs, _un, _roots, off = LA.declared_languages(_page(head), 'https://x.example/')
    assert langs == ['Spanish', 'Vietnamese']
    assert off == {'alternates': 2, 'languages': ['Vietnamese']}


def test_with_no_base_nothing_is_observed_because_no_site_was_named():
    """With no address given there is no site to leave, so the observation is empty."""
    head = '<link rel="alternate" hreflang="tr" href="https://tr.gambling-mirror11.example/"/>'
    langs, _un, _roots, off = LA.declared_languages(_page(head))
    assert langs == ['Turkish']
    assert off == {'alternates': 0, 'languages': []}


def test_an_ordinary_json_array_of_language_codes_is_not_a_declaration():
    """Country lists, caption tracks and analytics payloads hold language codes too, so only the
    named key of the named platform is read."""
    for js in ('<script>var opts={"countries":[{"languageCode":"pt","url":"/pt"}]};</script>',
               '<script>var t={"captionTracks":[{"languageCode":"vi","url":"/v.vtt"}]};</script>',
               '<script>var a={"languages":[{"languageCode":"ko","url":"/ko"}]};</script>'):
        assert LA.declared_languages(_page(js)) == ([], [], [], dict(LA.NO_OFF_SITE))


def test_an_entry_without_the_fields_of_the_structure_is_refused():
    """`siteLanguages` without Wix's entry fields is not Wix's."""
    js = '<script>var x={"siteLanguages":["pt","en"]};</script>'
    assert LA.declared_languages(_page(js)) == ([], [], [], dict(LA.NO_OFF_SITE))
    js = '<script>var x={"siteLanguages":[{"languageCode":"pt"}]};</script>'
    assert LA.declared_languages(_page(js)) == ([], [], [], dict(LA.NO_OFF_SITE))


def test_an_hreflang_alternate_is_a_declaration_too():
    """`_routes` reads an alternate's address; this reads its language."""
    head = ('<link rel="alternate" hreflang="es" href="/es/"/>'
            '<link rel="alternate" hreflang="vi" href="/vi/"/>'
            '<link rel="alternate" hreflang="en" href="/"/>'
            '<link rel="alternate" hreflang="x-default" href="/"/>')
    assert LA.switcher_languages(_page(head)) == (['Spanish', 'Vietnamese'], 0)
    langs, _un, roots, off = LA.declared_languages(_page(head), 'https://x.example/')
    assert roots == ['https://x.example/es/', 'https://x.example/vi/']
    assert off == {'alternates': 0, 'languages': []}


def test_a_declared_language_this_package_cannot_name_is_counted_not_dropped():
    """As in the menu reader, unknown languages are counted."""
    head = '<link rel="alternate" hreflang="es" href="/es/"/><link hreflang="ab" href="/ab/"/>'
    assert LA.switcher_languages(_page(head)) == (['Spanish'], 1)


def test_a_declaration_moves_no_class():
    """A site that declares Portuguese and serves nothing at that address is english_only, and
    rule 17's count of advertised roots is not fed from the declaration."""
    import asyncio

    from test_engineering import _MapBrowser
    home = _wix(_WIX_PT, _WIX_EN)
    r = asyncio.run(LA._audit_async('https://x.example/',
                                    browser=_MapBrowser({'https://x.example/': (home, 'The center '
                                                         'offers classes and legal help to '
                                                         'families in the county.', 200)})))
    assert r.classification == 'english_only' and r.languages == []
    assert r.switcher_languages == ['Portuguese']
    assert 17 not in r.rules


# ---------------------------------------------------------------------------------------------
# The vocabulary's own invariants. Each case is a string a real switcher writes.


def test_no_name_for_english_already_meant_another_language():
    """`ENGLISH_EXONYM` shares the label table, so an entry that already meant another language
    would retire it. Each token is checked against the vocabulary without the English list.

    Example: `af-ingiriisi` (Somali for English) must not split to `af`, the Afrikaans code.
    """
    clean = dict(LA.LANG_TOKEN)
    for tok in LA.ENGLISH_EXONYM:
        clean.pop(LA._nfc(tok), None)
    wrong = {tok: LA._lookup_language(clean, tok) for tok in LA.ENGLISH_EXONYM}
    wrong = {k: v for k, v in wrong.items() if v and v != LA.SWITCHER_ENGLISH}
    assert wrong == {}, 'these already meant another language: %r' % wrong


@pytest.mark.parametrize('label', ['Ingl\u00e9s', 'Ingles', '\u82f1\u8a9e', '\u82f1\u8bed',
                                   '\uc601\uc5b4', 'Anglais',
                                   '\u0410\u043d\u0433\u043b\u0438\u0439\u0441\u043a\u0438\u0439',
                                   'Ti\u1ebfng Anh', 'Englisch', 'Af-Ingiriisi'])
def test_english_is_recognised_when_the_menu_is_not_written_in_english(label):
    """A localized menu writes its English option in that language. Unrecognized, it would be a
    control that produced no language, which rule 16 reads as a dead control."""
    assert LA._lookup_language(LA.LANG_TOKEN, label) == LA.SWITCHER_ENGLISH


@pytest.mark.parametrize('label,want', [
    ('Af-Soomaali', 'Somali'), ('af soomaali', 'Somali'), ('AfSoomaali', 'Somali'),
    ('zh-Hans', 'Chinese'), ('pt-BR', 'Portuguese'), ('es-MX', 'Spanish'), ('fr-CA', 'French'),
])
def test_the_hyphen_split_reads_a_region_tag_and_not_an_ordinary_word(label, want):
    """The split before a hyphen is only for region tags (`BCP47_SHAPE`); on an ordinary word the
    head would usually hit some two-letter code."""
    assert LA._lookup_language(LA.LANG_TOKEN, label) == want


@pytest.mark.parametrize('label', ['Espa\u00f1ol', 'Ti\u1ebfng Vi\u1ec7t', 'Fran\u00e7ais',
                                   'Portugu\u00eas', 'Krey\u00f2l', 'T\u00fcrk\u00e7e',
                                   'Rom\u00e2n\u0103', 'Latvie\u0161u'])
def test_a_decomposed_autonym_resolves_like_a_composed_one(label):
    """NFD and NFC render identically, and WordPress and Drupal emit NFD on some paths."""
    import unicodedata
    nfd = unicodedata.normalize('NFD', label)
    assert nfd != label, 'this case is not testing anything: %r has no decomposed form' % label
    assert LA._lookup_language(LA.LANG_TOKEN, nfd) == LA._lookup_language(LA.LANG_TOKEN, label)
    assert LA._lookup_language(LA.LANG_TOKEN, nfd) != ''


@pytest.mark.parametrize('label', ['Somalia', 'Russian Federation', 'French Guiana',
                                   'French Polynesia', 'Germany', 'Thailand', 'Cambodia'])
def test_a_country_option_is_not_a_language_control(label):
    """A country option clicked and changing nothing would be recorded as a dead control (rule 16),
    so it would be a wrong classification, not just a wasted click."""
    assert LA._langlabel(label) is None
    assert LA._lookup_language(LA.LANG_TOKEN, label) == ''


@pytest.mark.parametrize('label', ['Espa\u00f1ol', 'En Espa\u00f1ol', '\u4e2d\u6587',
                                   '\u4e2d\u6587\u7248', '\ud55c\uad6d\uc5b4', 'Deutsch',
                                   'T\u00fcrk\u00e7e', 'Hmoob', 'Shqip', 'Magyar',
                                   'Krey\u00f2l Ayisyen', 'Soomaali',
                                   '\u067e\u069a\u062a\u0648'])
def test_a_label_the_package_can_name_a_language_for_is_a_label_it_will_work(label):
    """`_click_vocabulary` is generated from the switcher vocabulary, so every nameable label is
    clickable."""
    assert LA._langlabel(label) is not None


def test_english_is_not_a_click_candidate():
    """English is in COVERED but excluded from clicks: it is the commonest label, a click on it
    yields English, and `limit` counts controls worked, so each would take a real language's turn."""
    for label in ('English', 'en', 'Ingl\u00e9s', '\u82f1\u8a9e', '\uc601\uc5b4'):
        assert LA._langlabel(label) is None, label
    # other languages are still candidates
    for label in ('Espa\u00f1ol', 'Deutsch', '\u4e2d\u6587', 'Hmoob'):
        assert LA._langlabel(label) is not None, label


def test_the_menu_threshold_sits_in_the_gap_between_the_two_populations():
    """Distinct language labels per page run 1 to 28 for authored switchers and 39 or more for
    vendor menus. MENU_SIZE lies in the empty gap so it does not move with the next capture."""
    assert 28 < LA.MENU_SIZE < 39, LA.MENU_SIZE
    assert LA.SELECT_OPTION_CANDIDATES < LA.MENU_SIZE


class _StubEl:
    """One clickable thing. Records that it was worked and reports the page it swaps to."""

    def __init__(self, page, tag, label, href='#', produces=None):
        self.page, self.tag, self.label, self.href = page, tag, label, href
        self.produces = produces          # the body text a click swaps in, or None for no change

    async def inner_text(self):
        return self.label

    async def evaluate(self, js, *a):
        if 'tagName' in js:
            return self.tag.upper()
        if 'closest' in js:               # the per-select tally
            return -1
        return None

    async def get_attribute(self, name):
        return self.href if name == 'href' else None

    async def is_visible(self):
        return True

    async def bounding_box(self):
        return {'x': 0, 'y': 0, 'width': 40, 'height': 20}

    async def click(self, timeout=None):
        self.page.worked.append(self.label)
        if self.produces is not None:
            self.page.body = self.produces


class _StubPage:
    """Enough of a page for `_click_language_controls`, and nothing else."""

    def __init__(self, els, body='Welcome to the center. We help families every day of the week.'):
        self.url = 'https://x.example/'
        self.body = body
        self.worked = []
        self._els = els
        for e in els:
            e.page = self

    async def query_selector_all(self, sel):
        return list(self._els)

    async def evaluate(self, js, *a):
        return None

    async def inner_text(self, sel):
        return self.body

    async def wait_for_timeout(self, ms):
        return None

    async def goto(self, url, **kw):
        return None

    async def query_selector(self, sel):
        return None


NAMES = ['Afrikaans', 'Albanian', 'Amharic', 'Arabic', 'Armenian', 'Assamese', 'Azerbaijani',
         'Basque', 'Bengali', 'Bosnian', 'Bulgarian', 'Catalan', 'Chinese', 'Croatian', 'Czech',
         'Danish', 'Dutch', 'Estonian', 'Filipino', 'Finnish', 'French', 'Galician', 'Georgian',
         'German', 'Greek', 'Gujarati', 'Hebrew', 'Hindi', 'Hungarian', 'Icelandic', 'Indonesian',
         'Irish', 'Italian', 'Japanese', 'Kannada', 'Kazakh', 'Khmer', 'Korean', 'Lao', 'Latvian']


def _work(els, limit=8):
    import asyncio
    page = _StubPage(els)
    out, dead, _stuck = asyncio.run(LA._click_language_controls(
        page, page.body, 'https://x.example/', limit=limit))
    return page.worked, out, dead


def test_a_vendor_menu_does_not_spend_the_control_budget():
    """A vendor menu is alphabetical, so document order would spend the budget on Afrikaans and
    Albanian. A page over MENU_SIZE is given SELECT_OPTION_CANDIDATES controls, picked by
    MENU_PREFERENCE.

    Driven against a stub, not `_audit_async`: through the map browser the test passes even with
    MENU_SIZE set to 9999.
    """
    assert len(NAMES) > LA.MENU_SIZE, 'the fixture is not a menu under this threshold'
    worked, _out, _dead = _work([_StubEl(None, 'a', n) for n in NAMES], limit=8)
    assert len(worked) == LA.SELECT_OPTION_CANDIDATES, worked
    # no Spanish here, so the top of the preference present is Chinese and Korean; page order
    # would have taken the next line's two
    assert worked == ['Chinese', 'Korean'], worked
    assert NAMES[:LA.SELECT_OPTION_CANDIDATES] == ['Afrikaans', 'Albanian']


def test_an_authored_switcher_still_gets_the_whole_budget():
    """A page under MENU_SIZE is given the full `limit`."""
    six = ['Espa\u00f1ol', '\u4e2d\u6587', 'Ti\u1ebfng Vi\u1ec7t', '\ud55c\uad6d\uc5b4',
           'Soomaali', 'Krey\u00f2l']
    assert len(six) < LA.MENU_SIZE
    worked, _out, _dead = _work([_StubEl(None, 'a', n) for n in six], limit=8)
    assert worked == six, worked


def test_the_menu_rule_is_what_produces_that_difference():
    """With the threshold lifted, the same forty controls are worked to the limit, so the first
    test cannot pass on a build where MENU_SIZE does nothing."""
    saved = LA.MENU_SIZE
    try:
        LA.MENU_SIZE = 9999
        worked, _out, _dead = _work([_StubEl(None, 'a', n) for n in NAMES], limit=8)
        assert len(worked) == 8, worked
    finally:
        LA.MENU_SIZE = saved
