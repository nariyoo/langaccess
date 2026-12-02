# -*- coding: utf-8 -*-
"""Known-answer cases for the widget patterns, taken from a captured website corpus.

Each case in `fixtures/widget_fixtures.json` holds the exact bytes a pattern matched and 100
characters of context either side. The file is copied into the package so the tests do not depend
on the capture's drive.

Cases hold no identifier of the organization: `url` is an opaque handle, `page` is the match's
path under a placeholder host built from it, and `document` says whether the bytes are `server` or
`rendered`. Excerpts are verbatim except that a page's own address or name is replaced by a
placeholder of the same shape and length, and a site's Weglot key reads `REDACTED`.

What the cases guard:

  A bare vendor token can match unrelated text: `smartling` as a JSON key, `crowdin` inside
  "overcrowding". Under rule 14 a widget that never renders is still a widget, so either would move
  a site to machine_translate on nothing. `smartling_real` is the contrast.

  Each vendor is on the list it belongs on: MotionPoint and Elfsight name a machine translation,
  Wix Multilingual and UserWay only say machinery is present.

  MT_RX and MT_NAME must agree about the same bytes.
"""
import asyncio
import json
import os
import re

import pytest

from langaccess import core as LA
from test_engineering import _MapBrowser, _page


FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fixtures',
                        'widget_fixtures.json')
CASES = json.load(open(FIXTURES, encoding='utf-8'))
BY_ID = {c['id']: c for c in CASES}


# What this package should say about the quoted bytes of each case, and nothing more. Some entries
# say '' where the case names a vendor, because the quoted window holds an asset this package does
# not look at.
#
#   id -> (vendor MT_NAME names, vendors AMBIGUOUS_NAME names, the CMS_RX marker, why)
EXPECTED = {
    'google_element_consent_gate': (
        'Google Translate', (), '',
        'the loader in the server document, with the widget node in neither document. Rule 14: a '
        'widget that never appears is still a widget, so the loader has to name it.'),
    'google_loader_only_no_runtime': (
        '', (), '',
        'a loader and no content anywhere. This is also the case that caught MT_RX and MT_NAME '
        'disagreeing: the loader address was in one and not the other. The bytes are a consent '
        'registry that loads Google only when a visitor clicks an `.iwt_switcher_wrapper`, and the '
        'window holds no switcher, so nothing is named (see IWT_LOADER_RX).'),
    'google_runtime_render_only': (
        'Google Translate', (), '',
        "NAMED off the widget's RUNTIME, which is a different marker from its loader and behaves "
        'the opposite way: translate.googleapis.com/_/translate_http/ appears only in rendered '
        'documents.'),
    'wpml_with_authored_content': (
        '', (), 'wpml',
        'a server-side plugin, not a widget. Rule 11 decides what the marker is worth.'),
    'wpml_chinese_both_documents': (
        '', (), 'polylang',
        'Polylang, Chinese in the server response. Same shape as the case above.'),
    'weglot_injected_client_side': (
        'Weglot', (), '',
        'Weglot in no server document at all, because another script injects it; this is why '
        'Weglot is not in CLIENT_SIDE_WIDGET.'),
    'weglot_in_server_document': (
        'Weglot', (), '', 'the same vendor, this time in the server response.'),
    'proxy_and_bare_link': (
        '', (), '',
        'NOT NAMED OFF THE BYTES ALONE, which is what `_named` asks here. The quoted bytes are a "Translate this site" hyperlink to '
        'translate.google.com, and on the document alone nothing says where it points. Given the '
        "site's own address it does: the target is the host serving the link, "
        'and `widget_name(bytes, url)` names Google Translate. '
        '`test_an_own_target_google_translate_link_is_a_control_and_a_bare_one_is_not` is that '
        'half, on these same bytes.'),
    'wix_locale_mirrors_no_marker': (
        '', (), '',
        'eight locale subdomains and no vendor marker anywhere. Nothing names this and nothing '
        'should: it is what rule 17 counts.'),
    'locale_mirrors_unknown_platform': (
        '', (), '',
        'fourteen locale paths on an unidentified platform. Rule 17 again.'),
    'widget_marker_no_nonenglish': (
        'Google Translate', (), '',
        'a widget marker with no non-English text behind it. Google Translate rather than '
        'GTranslate because MT_NAME is an ordered list and the Google alternative is first.'),
    'motionpoint_server_proxy': (
        'MotionPoint', (), '',
        'a SERVER-side proxy. Named as a machine translation, and kept out of CLIENT_SIDE_WIDGET, '
        'because its output IS the server response.'),
    'elfsight_website_translator': (
        'Elfsight Website Translator', (), '',
        'an ordinary commercial browser widget.'),
    'smartling_false_positive': (
        '', (), '',
        'THE REGRESSION GATE. The word smartling here is a key inside a data-localized-strings '
        'JSON blob a shop platform emits on every page, not a vendor.'),
    'crowdin_substring_false_positive': (
        '', (), '',
        'THE OTHER GATE. The bytes are the English word "overcrowding". No constant here carries '
        'crowdin and this case is why none ever should.'),
    'smartling_real': (
        'Smartling', (), '',
        "the contrast case: the vendor's own smartling-es body class on the Spanish route."),
    'userway_live_translations': (
        '', ('UserWay',), '',
        'an accessibility widget that also ships a live translation module. Named, and named as '
        'ambiguous: the asset path says translations, the presence of the widget does not say the '
        'module was ever configured.'),
    'wix_multilingual_linguist': (
        '', ('Wix Multilingual',), '',
        'Ambiguous, because Wix serves an authored and a machine translation through the same '
        'selector.'),
    'squarespace_google_translate': (
        'Google Translate', (), '', 'the Google element behind a Squarespace styling helper.'),
    'adabundle_google_translate': (
        '', (), '',
        "NOT NAMED. The case is about a renamed callback, adabundleGoogleTranslateElementInit, "
        "which MT_NAME does match; the quoted 100-character window holds the plugin's stylesheet "
        'and script instead, and this package does not fingerprint the plugin itself.'),
    'gtranslate_tdn_proxy': (
        'GTranslate', (), '', 'the same vendor in its proxy deployment.'),
    'goog_te_marker_is_css': (
        'Google Translate', (), '',
        'the only goog-te bytes in the server response are stylesheet rules that hide the '
        "widget's own nodes. Still a widget under rule 14, and the case records that this is a "
        'weaker piece of evidence than it looks.'),
    'localize_real': (
        '', (), '',
        "NOT NAMED. The quoted bytes are Localize's own CSS class names, localize-powered-by and "
        'localize-dark. MT_NAME asks for `localizejs`, which is the vendor domain and the script, '
        'and the bare token `localize` is not usable: it is an ordinary English word.'),
    'widget_menu_read_as_language': (
        'Weglot', (), '',
        'a negative case for the language reader, kept here for the vendor it does carry.'),
}


def _named(text):
    """Everything this package can say about one document: vendor, ambiguous vendor, plugin."""
    return (LA.widget_name(text),
            tuple(nm for nm, pat in LA.AMBIGUOUS_NAME if re.search(pat, text, re.I)),
            (LA.CMS_RX.search(text).group(0).lower() if LA.CMS_RX.search(text) else ''))


def test_the_fixture_file_is_whole():
    """24 cases and 66 quoted matches. A truncated copy would otherwise pass every remaining case."""
    assert len(CASES) == 24
    assert sum(len(c['matches']) for c in CASES) == 66
    assert set(BY_ID) == set(EXPECTED), 'every case has a recorded expected answer'
    for c in CASES:
        for m in c['matches']:
            assert m['matched_bytes'] in m['context'], (
                c['id'] + ': the quoted bytes have to be inside the quoted context, or the case '
                'is not evidence of anything')


@pytest.mark.parametrize('case_id', sorted(EXPECTED))
def test_each_corpus_case_is_read_the_way_the_corpus_says(case_id):
    """Every quoted match of a case, put through the constants, answers what the case pins."""
    vendor, ambiguous, cms, why = EXPECTED[case_id]
    case = BY_ID[case_id]
    got_v, got_a, got_c = set(), set(), set()
    for m in case['matches']:
        v, a, c = _named(m['context'])
        got_v.add(v)
        got_a.add(a)
        got_c.add(c)
    assert got_v == {vendor}, f'{case_id}: {why}'
    assert got_a == {tuple(ambiguous)}, f'{case_id}: {why}'
    assert got_c == {cms}, f'{case_id}: {why}'


@pytest.mark.parametrize('case_id', sorted(EXPECTED))
def test_the_kind_of_every_named_vendor_is_recorded(case_id):
    """An MT_NAME vendor means a machine produced the second language; an AMBIGUOUS_NAME vendor
    only means machinery is present. Every named vendor has that kind in WIDGET_KIND."""
    vendor, ambiguous, _cms, why = EXPECTED[case_id]
    for nm in ([vendor] if vendor else []):
        assert LA.WIDGET_KIND[nm][0] == 'machine_translate', why
    for nm in ambiguous:
        assert LA.WIDGET_KIND[nm][0] == 'ambiguous', why


# Machinery MT_RX sees and widget_name does not name: the IWT consent loader is a translation
# marker whether or not a switcher exists to fire it.
MARKER_ONLY = {'google_loader_only_no_runtime'}


@pytest.mark.parametrize('case_id', sorted(EXPECTED))
def test_MT_RX_answers_for_every_marker_MT_NAME_can_name(case_id):
    """MT_RX, the public "is there translation machinery here" test, matches exactly where some
    name is found, so the audit and a caller testing the same bytes agree."""
    vendor, ambiguous, _cms, why = EXPECTED[case_id]
    expected = bool(vendor or ambiguous) or case_id in MARKER_ONLY
    for m in BY_ID[case_id]['matches']:
        assert bool(LA.MT_RX.search(m['context'])) is expected, f'{case_id}: {why}'


def test_the_two_false_vendor_markers_stay_dead():
    """A vendor name as an ordinary JSON key, and inside an ordinary English word, inline so the
    shape is readable without the JSON file."""
    shop_json = 'data-localized-strings="{&quot;smartling&quot;:{&quot;string_format&quot;'
    assert LA.widget_name(shop_json) == ''
    assert not LA.MT_RX.search(shop_json)
    assert not LA.ROUTE_WIDGET.search(shop_json)

    prose = 'subpar housing plagued with overcrowding and unsanitary conditions'
    assert LA.widget_name(prose) == ''
    assert not LA.MT_RX.search(prose)

    # real installs, one per alternative of the pattern
    assert LA.widget_name('hellotools is_translated lang-es is_safari smartling-es"') == 'Smartling'
    assert LA.widget_name(
        '<script src="https://pinchjs-cdn.gdn.smartling.com/sl-tran-935b68372-es-LA.js">'
    ) == 'Smartling'


def test_the_vendor_lists_and_the_kind_table_agree():
    """One vendor cannot be a machine translation in one list and ambiguous in another.

    MT_ADDRESS_NAME holds vendors `widget_name` names off an address, not a byte pattern. It is a
    tuple of names because the freeze hashes module-level assignments and a function object renders
    with its memory address.
    """
    mt = [nm for nm, _ in LA.MT_NAME]
    amb = [nm for nm, _ in LA.AMBIGUOUS_NAME]
    addr = list(LA.MT_ADDRESS_NAME)
    assert len(set(mt)) == len(mt) and len(set(amb)) == len(amb), 'no vendor named twice'
    assert len(set(addr)) == len(addr), 'no vendor named twice by an address either'
    assert not set(mt) & set(amb), 'a vendor is on one list or the other'
    assert not set(addr) & set(amb), 'an address fingerprint cannot name an ambiguous vendor'
    assert set(mt) | set(amb) | set(addr) == set(LA.WIDGET_KIND), (
        'every named vendor has a recorded kind')
    for nm in mt + addr:
        assert LA.WIDGET_KIND[nm][0] == 'machine_translate'
    for nm in amb:
        assert LA.WIDGET_KIND[nm][0] == 'ambiguous'


def test_only_browser_side_widgets_let_the_server_document_settle_authorship():
    """CLIENT_SIDE_WIDGET lists vendors whose output cannot be in the server response. A server
    proxy, or a vendor sold in both shapes, must never be on it."""
    for nm in LA.CLIENT_SIDE_WIDGET:
        assert LA.WIDGET_KIND[nm] == ('machine_translate', 'client_widget'), nm
    assert 'MotionPoint' not in LA.CLIENT_SIDE_WIDGET, 'a server proxy is not a browser widget'
    assert LA.WIDGET_KIND['MotionPoint'][1] == 'server_proxy'
    for sold_both_ways in ('Weglot', 'Localize', 'Bablic', 'Smartling'):
        assert sold_both_ways not in LA.CLIENT_SIDE_WIDGET
        assert LA.WIDGET_KIND[sold_both_ways][1] == 'ambiguous'


def test_the_dead_alternatives_are_the_ones_that_were_measured_dead():
    """Which pattern alternatives are kept and which are not.

    `doGTranslate` is redundant: patterns are case-insensitive and it contains `GTranslate`.
    `sitepress` is kept as a folder name the plugin really uses. `pll_` finds Polylang installs that
    never emit the word polylang. `qtranxf` is replaced by `qtranslate`, which the plugin emits and
    which also matches its `qtranslate-x` folder.
    """
    assert 'doGTranslate'.lower() not in LA.MT_RX.pattern.lower()
    assert not any('dogtranslate' in pat.lower() for _nm, pat in LA.MT_NAME)
    assert 'dogtranslate' not in LA.ROUTE_WIDGET.pattern.lower()
    # still matched without its own alternative
    assert LA.MT_RX.search('doGTranslate')
    assert LA.widget_name('<script>doGTranslate(this);</script>') == 'GTranslate'

    assert 'sitepress' in LA.CMS_RX.pattern
    assert 'pll_' in LA.CMS_RX.pattern
    assert LA.CMS_RX.search('var pll_data = {}')

    assert 'qtranxf' not in LA.CMS_RX.pattern
    assert not LA.CMS_RX.search('qtranxf_conf')
    assert LA.CMS_RX.search('<meta name="qtranslate_lang" content="es">').group(0) == 'qtranslate'
    assert LA.CMS_RX.search('/wp-content/plugins/qtranslate-xt/qtranslate.css')
    assert LA.CMS_RX.search('/wp-content/plugins/wpglobus/includes/js/wpglobus.js')


def test_the_new_vendors_are_named_off_the_patterns_the_corpus_measured():
    """One captured address per vendor. `org_` stands in for a site's own module prefix."""
    assert LA.widget_name(
        'src="https://universe-static.elfsightcdn.com/app-releases/website-translator/stable/'
        'v1.13.1/0745e/widget/websiteTranslator.js"') == 'Elfsight Website Translator'
    assert LA.widget_name(
        'src="/modules/custom/org_international_motionpoint_language_toggle/js/mp_linkcode.js"'
    ) == 'MotionPoint'
    assert LA.widget_name(
        "<!--Processed by MotionPoint's TransMotion (r) translation engine v22.46.6-->"
    ) == 'MotionPoint'
    # the guard that keeps the MotionPoint token out of ordinary words
    assert LA.widget_name('id="promotionpoints" class="promotionpoint"') == ''

    wix = 'src="https://static.parastorage.com/services/linguist-flags/1.1005.0/assets/flags/'
    assert LA.widget_name(wix) == '', 'a platform selector is not a machine translation'
    assert ([nm for nm, pat in LA.AMBIGUOUS_NAME if re.search(pat, wix, re.I)]
            == ['Wix Multilingual'])
    assert LA.MT_RX.search(wix), 'it is still translation machinery, and MT_RX is that question'

    uw = 'src="https://cdn.userway.org/widgetapp/2026-07-07-10-43-48/translations/live_x.js"'
    assert LA.widget_name(uw) == ''
    assert [nm for nm, pat in LA.AMBIGUOUS_NAME if re.search(pat, uw, re.I)] == ['UserWay']
    # the accessibility widget without the translation module is not translation machinery
    assert not LA.MT_RX.search('src="https://cdn.userway.org/widget.js"')


def test_the_six_vendors_of_the_leakage_measurement_are_named():
    """One captured address per vendor. `true_multilingual` is defined by exclusion, so every
    machine translator the instrument cannot name inflates it."""
    assert LA.widget_name(
        'src="/wp-content/plugins/transposh-translation-filter-for-wordpress/js/'
        'transposh-js-extra.js"') == 'Transposh'
    assert LA.widget_name(
        'id="widget_prisna-google-website-translator-2" class="widget prisna-wp-translate"'
    ) == 'Prisna Website Translator'
    assert LA.widget_name(
        'href="/wp-content/plugins/linguise/assets/css/front.bundle.css?ver=2.2.23"') == 'Linguise'
    assert LA.widget_name('<div id="linguise_popup_container"></div>') == 'Linguise'
    assert LA.widget_name(
        'src="//app.easyling.com/client/asl38rvv/0/stub.js?disableSelector=true"') == 'Easyling'
    assert LA.widget_name(
        'src="https://ssl.microsofttranslator.com/ajax/v3/WidgetV3.ashx?siteData=ueOIGRSKkd9"'
    ) == 'Microsoft Translator'
    assert LA.widget_name('<div id="MicrosoftTranslatorWidget"></div>') == 'Microsoft Translator'
    assert LA.widget_name(
        'src="https://translate.yandex.net/website-widget/v1/widget.js?widgetId=ytWidget"'
    ) == 'Yandex Translate'
    # MT_RX agrees with MT_NAME on each
    for asset in ('/plugins/transposh-translation-filter-for-wordpress/',
                  'widget_prisna-google-website-translator-2', 'linguise_popup_container',
                  '//app.easyling.com/client/x/0/stub.js',
                  'ssl.microsofttranslator.com/ajax/v3/WidgetV3.ashx',
                  'translate.yandex.net/website-widget/v1/widget.js'):
        assert LA.MT_RX.search(asset), asset

    # Transposh, Linguise and Easyling serve translations at their own addresses, which rule 15 can
    # check. Microsoft, Yandex and Prisna (which wraps the Google element) rewrite in place.
    assert LA.ROUTE_WIDGET.search('/plugins/transposh-translation-filter-for-wordpress/')
    assert LA.ROUTE_WIDGET.search('/wp-content/plugins/linguise/assets/js/front.bundle.js')
    assert LA.ROUTE_WIDGET.search('//app.easyling.com/client/asl38rvv/0/stub.js')
    assert not LA.ROUTE_WIDGET.search('ssl.microsofttranslator.com/ajax/v3/WidgetV3.ashx')
    assert not LA.ROUTE_WIDGET.search('translate.yandex.net/website-widget/v1/widget.js')
    assert not LA.ROUTE_WIDGET.search('widget_prisna-google-website-translator-2')

    # a second Wix marker, beside the flag assets, answering the same limited question
    sel = ('static.parastorage.com/services/editor-elements-library/dist/thunderbolt/'
           'rb_wixui.thunderbolt[LanguageSelector].abc123.bundle.min.js')
    assert LA.widget_name(sel) == '', 'a platform selector is not a machine translation'
    assert [nm for nm, pat in LA.AMBIGUOUS_NAME if re.search(pat, sel, re.I)] == ['Wix Multilingual']
    assert LA.MT_RX.search(sel)

    # vendor tokens that occur inside ordinary words and must never be added
    for prose, why in (
            ('<a href="/donate">Give through MillionBridges</a>', 'lionbridge inside MillionBridges'),
            ('href="https://catalog.smartcatalogiq.com/en/2024-2025/Catalog"', 'smartcat inside '
             'smartcatalogiq'),
            ('<div class="smartcat_our_team">Our team</div>', 'smartcat as a staff plugin'),
            ('families living in overcrowding and unsanitary conditions', 'crowdin inside '
             'overcrowding')):
        assert LA.widget_name(prose) == '', why
        assert not LA.MT_RX.search(prose), why


def test_the_google_widget_is_named_off_its_runtime_as_well_as_its_loader():
    """The loader is the install, usually in the server document; the runtime is the widget
    running, only in a rendered one. Each address is anchored to the asset path, because the host
    alone is not this widget."""
    assert LA.widget_name(
        'src="https://translate.googleapis.com/_/translate_http/_/js/'
        'k=translate_http.tr.en_US.Qm6zfyAGhvw.O/am=BIAABw/d=1/rs=AN8SPfolnSA1iF5EK06x/m=el_main"'
    ) == 'Google Translate'
    assert LA.widget_name(
        'href="https://www.gstatic.com/_/translate_http/_/ss/'
        'k=translate_http.tr.1RvRdG4PDmq889IXXRnXixFQ/m=el_main_css"') == 'Google Translate'
    assert LA.widget_name(
        'src="https://fonts.gstatic.com/s/i/productlogos/translate/v14/24px.svg"'
    ) == 'Google Translate'
    # MT_RX agrees
    for asset in ('https://translate.googleapis.com/_/translate_http/_/js/k=x',
                  'https://www.gstatic.com/_/translate_http/_/ss/k=x',
                  'https://fonts.gstatic.com/s/i/productlogos/translate/v14/24px.svg'):
        assert LA.MT_RX.search(asset), asset

    # a "Translate this site" hyperlink names nothing off the bytes alone; the site's own address
    # decides it (see the address tests below)
    link = ('<p><strong>Translate this site:</strong> <a href="http://translate.google.com/'
            'translate?u=www.wf-08.example/&amp;hl=en&amp;ie=UTF-8&amp;sl=en&amp;tl=es">'
            'Español</a></p>')
    assert LA.widget_name(link) == ''
    assert not LA.MT_RX.search(link)
    # Google's server-side translation API is a different product on the same host
    assert LA.widget_name(
        'https://translate.googleapis.com/language/translate/v2?key=AIza&q=hello') == ''


def test_a_wix_isMultilingualEnabled_flag_is_not_a_marker():
    """The global is present with the feature switched off too, and the package does not parse its
    value, so the token names nothing."""
    assert not LA.MT_RX.search('window.isMultilingualEnabled = false;')
    assert LA.widget_name('window.isMultilingualEnabled = true;') == ''


# ------------------------------------------------------ the five vendors named off an ADDRESS
#
# Positive strings are captured bytes with each address replaced by a placeholder of the same
# shape; both sides of every ownership test use placeholders together. The one real host is the
# state portal below: `SUFFIX_HOST` is a frozen list, and a portal not on it would make that case
# pass for the wrong reason.

_COUNTY_SELECT = ('<option value="https://translate.google.com/translate?hl=en&amp;sl=en&amp;'
                  'tl=ar&amp;u=https://www.co.alpha.example/default.aspx">Arabic</option>')
_CIVICPLUS = ("""onclick="Core.Layout.dynamicJavascript('window.open(\\&#39;https://translate."""
              """google.com/translate?js=n&amp;sl=auto&amp;tl=es&amp;u=\\&#39; + document."""
              """location.href, \\&quot;TranslateWindow\\&quot;);'); return false;\"""")
_APPTEGY = ('<script src="https://cmsv2-static-cdn-prod.apptegy.net/app.js"></script>'
            '<script>window.__DATA__="{\\"clientId\\":4469,\\"translation\\":{\\"languages\\":'
            '[{\\"language\\":\\"English\\",\\"code\\":\\"en\\"},{\\"language\\":\\"Spanish\\",'
            '\\"code\\":\\"es\\"}],\\"language\\":\\"English\\",\\"locale\\":\\"en\\"}"</script>')


def test_an_own_target_google_translate_link_is_a_control_and_a_bare_one_is_not():
    """A translate.google.com link whose target is the site itself is a widget; `_same_site` reads
    the target. Without an address the bytes cannot say whose page is behind the link."""
    assert LA.widget_name(_COUNTY_SELECT, 'https://www.co.alpha.example/') == 'Google Translate'
    assert LA.widget_name(_COUNTY_SELECT, 'https://www.example.org/') == ''
    assert LA.widget_name(_COUNTY_SELECT) == '', 'no address given, so the question has no answer'

    # the same bytes `proxy_and_bare_link` holds, read with and without the address
    link = ('<a href="http://translate.google.com/translate?u=www.wf-08.example/&amp;hl=en&amp;'
            'sl=en&amp;tl=es">Espanol</a>')
    assert LA.widget_name(link, 'https://www.wf-08.example/') == 'Google Translate'
    assert LA.widget_name(link, 'https://example.net/') == ''

    # a newsletter archive entry linking a translated Mailchimp campaign is content, not a control
    mailchimp = ('<a href="https://translate.google.com/website?sl=en&amp;tl=es&amp;'
                 'u=http://eepurl.com/jzYSGo">translate</a>')
    assert LA.widget_name(mailchimp, 'https://example.net/') == ''

    # a state portal above a county subdomain, where string similarity would fail. The portal is a
    # real `SUFFIX_HOST` entry; the county subdomain is a placeholder.
    portal = 'href="https://translate.google.com/translate?tl=es&u=https://www.nebraska.gov/"'
    assert LA.widget_name(portal, 'https://examplecounty.nebraska.gov/') == ''
    # a co-tenant under the same parent host
    cotenant = 'href="https://translate.google.com/translate?tl=es&u=https://co.beta.example/"'
    assert LA.widget_name(cotenant, 'https://www.co.alpha.example/') == ''
    # the site's own subdomain is the site
    own = 'href="https://translate.google.com/translate?tl=es&u=https://es.example.org/"'
    assert LA.widget_name(own, 'https://www.example.org/') == 'Google Translate'


def test_a_target_built_from_the_address_bar_needs_no_address_at_all():
    """A target built from `location.href` is the current page by construction, so it needs no
    ownership clause. Several content managers write this shape, so none is named by filename."""
    assert LA.widget_name(_CIVICPLUS) == 'Google Translate'
    assert LA.widget_name(_CIVICPLUS, '') == 'Google Translate'
    # a vendor script that builds the same address the same way
    ez = ('var currentURL = encodeURIComponent(window.location.href);\n'
          'var url = "https://translate.google.com/translate?hl=en&sl=auto&tl=es&u=" + currentURL;')
    assert LA.widget_name(ez) == 'Google Translate'
    # a literal address with no concatenation is not this fingerprint
    assert LA.widget_name(
        '<a href="https://translate.google.com/translate?tl=es&u=http://eepurl.com/x">go</a>') == ''


def test_an_own_host_google_proxy_address_is_a_name_and_a_stranger_s_is_not():
    """A `translate.goog` proxy address names Google Translate only when its encoded host is the
    site's own; pages can link another site's proxy."""
    proxy = '<a href="https://www-example-org.translate.goog/es/">Espanol</a>'
    assert LA.widget_name(proxy, 'https://www.example.org/') == 'Google Translate'
    assert LA.widget_name(proxy, 'https://www.example.net/') == ''
    assert LA.widget_name(proxy) == ''
    # a real hyphen in the host is written doubled, so it has to come out first
    assert LA.widget_name('https://www-a--b-example.translate.goog/',
                          'https://www.a-b.example/') == 'Google Translate'


def test_the_google_element_runtime_needs_both_halves_of_its_conjunction():
    """Both `googtrans` and `skiptranslate` are required: sites copy `skiptranslate` into their own
    stylesheets, and either alone is a loose match."""
    assert LA.widget_name('document.cookie="googtrans=/en/es"; <iframe class="skiptranslate">'
                          ) == 'Google Translate'
    assert LA.widget_name('document.cookie="googtrans=/en/es";') == ''
    assert LA.widget_name('.skiptranslate{display:none}') == ''


def test_a_content_manager_declaring_its_own_translation_languages_is_named():
    """Three clauses: the vendor's asset host, the translation payload key, and a second declared
    language besides English. Naming the widget does not class the site; a site with this name can
    still be true_multilingual by its own evidence.
    """
    assert LA.widget_name(_APPTEGY) == 'Apptegy'
    assert LA.WIDGET_KIND['Apptegy'] == ('machine_translate', 'server_plugin')
    assert 'Apptegy' not in LA.CLIENT_SIDE_WIDGET, (
        'the payload carries the content manager\'s own locale, so the translation is chosen on '
        'the server and a server document is that vendor\'s output')
    english_only = _APPTEGY.replace(',{\\"language\\":\\"Spanish\\",\\"code\\":\\"es\\"}', '')
    assert LA.widget_name(english_only) == '', 'a feature declaring English alone offers nothing'
    assert LA.widget_name('<script src="https://cmsv2-static-cdn-prod.apptegy.net/app.js">'
                          '</script>') == '', 'the content manager is not the feature'
    assert LA.widget_name('"translation":{"languages":[{"language":"English"},'
                          '{"language":"Spanish"}]}') == '', 'the key alone is anybody\'s JSON'


def test_a_bare_element_labelled_translate_names_nothing_and_is_still_recorded():
    """A bare Translate button may open a help page or appear on a site that publishes its own
    languages, so it is recorded as an observation and names no vendor."""
    assert LA.widget_name('<button>Translate</button>', 'https://www.example.org/') == ''
    assert LA.unnamed_control('<button>Translate</button>')
    assert LA.unnamed_control('<button aria-label="Translate">x</button>')
    # anchored on both sides: a sentence the site wrote is not a control's whole label
    assert not LA.unnamed_control('<h2>Translation Services</h2>')
    assert not LA.unnamed_control('<button aria-label="Translate Site">x</button>')
    assert not LA.unnamed_control('')


def test_MT_RX_cannot_answer_for_a_vendor_named_off_an_address():
    """The edge of the MT_RX invariant. MT_RX reads bytes only, and three address fingerprints
    answer a question about the site, so the invariant holds over MT_NAME and AMBIGUOUS_NAME and
    not over these."""
    assert LA.widget_name(_COUNTY_SELECT, 'https://www.co.alpha.example/') == 'Google Translate'
    assert not LA.MT_RX.search(_COUNTY_SELECT), (
        'a hyperlink is not a marker, and MT_RX reads markers')
    # fingerprints whose bytes are the vendor's own do match MT_RX
    assert LA.MT_RX.search('https://www-example-org.translate.goog/es/')
    for nm in LA.MT_ADDRESS_NAME:
        assert nm in LA.WIDGET_KIND
    # the names `widget_name` returns this way are exactly MT_ADDRESS_NAME, so the constant cannot
    # drift from the literals in the function
    reached = {LA.widget_name(_COUNTY_SELECT, 'https://www.co.alpha.example/'),
               LA.widget_name(_CIVICPLUS), LA.widget_name(_APPTEGY),
               LA.widget_name('https://www-example-org.translate.goog/',
                              'https://www.example.org/'),
               LA.widget_name('googtrans <iframe class="skiptranslate">'),
               LA.widget_name('<div class="toolbar-item toolbar-language"><a href="/Home?oc_lang=es">'
                              'Espanol</a></div>'),
               LA.widget_name('<div class="ulsti userway_dark" id="userwayLstIcon" role="button">')}
    assert reached == set(LA.MT_ADDRESS_NAME)


# --------------------------------------------------------------- the marker on an interior page
#
# A home-page-only scan misses some widgets and plugins (about 4 to 6 per cent of sites with a
# marker). Every page the crawl reads is scanned for markers; these cases keep the scan from being
# narrowed back to the home document.
_EN_HOME = ('Welcome to our community center. We help families with legal questions, housing and '
            'school enrolment every day of the week.')
_EN_INSIDE = ('Our services include intake appointments, referrals to legal counsel and help with '
              'benefit applications for families across the county.')


def _site(interior_html):
    return {
        'https://x.org/': _page(_EN_HOME,
                                '<html><body><a href="/services">Services</a><p>'
                                + _EN_HOME + '</p></body></html>'),
        'https://x.org/services': (interior_html, _EN_INSIDE, 200),
    }


def _inside(extra):
    return '<html><body>' + extra + '<p>' + _EN_INSIDE + '</p></body></html>'


def test_a_widget_on_an_interior_page_is_still_the_site_s_widget():
    b = _MapBrowser(_site(_inside(
        '<script src="//translate.google.com/translate_a/element.js?cb=x"></script>')))
    r = asyncio.run(LA._audit_async('https://x.org/', browser=b))
    assert r.pages_read >= 2, 'the interior page has to have been read for the scan to see it'
    assert r.machine_translation == 'Google Translate'


def test_a_cms_plugin_marker_on_an_interior_page_is_still_evidence():
    """Rule 11's marker, recorded at the address it was found at."""
    b = _MapBrowser(_site(_inside('<link rel="stylesheet" href="/wp-content/plugins/sitepress-'
                                  'multilingual-cms/wpml.css">')))
    r = asyncio.run(LA._audit_async('https://x.org/', browser=b))
    plugin = [e for e in r.evidence if e.mechanism == 'translation_plugin']
    assert len(plugin) == 1, 'one marker for the site, not one per page'
    assert plugin[0].url == 'https://x.org/services'
    assert 11 in plugin[0].rules


def test_the_home_page_still_answers_first_when_both_pages_carry_a_marker():
    """The home page names the widget; interior pages fill in only when it has none."""
    site = _site(_inside('<script src="//cdn.weglot.com/weglot.min.js"></script>'))
    home_html, home_text, st = site['https://x.org/']
    site['https://x.org/'] = (home_html.replace(
        '<body>', '<body><script src="//translate.google.com/translate_a/element.js"></script>'),
        home_text, st)
    r = asyncio.run(LA._audit_async('https://x.org/', browser=_MapBrowser(site)))
    assert r.machine_translation == 'Google Translate'


def test_a_site_with_no_marker_anywhere_still_names_no_widget():
    """The control: more pages scanned, no false marker."""
    b = _MapBrowser(_site(_inside('<div class="translateY-hero">')))
    r = asyncio.run(LA._audit_async('https://x.org/', browser=b))
    assert r.machine_translation == ''
    assert not [e for e in r.evidence if e.mechanism == 'translation_plugin']


def test_a_re_judge_finds_the_interior_marker_the_live_crawl_found(tmp_path):
    """`rejudge` scans the same pages as the live crawl, so an interior marker gives the same
    answer."""
    path = tmp_path / 'run.jsonl'
    site = _site(_inside('<script src="//cdn.weglot.com/weglot.min.js"></script>'
                         '<aside class="weglot-container"></aside>'
                         '<link href="/wp-content/plugins/polylang/style.css">'))
    live = asyncio.run(LA._audit_async('https://x.org/', browser=_MapBrowser(site),
                                       keep_pages=True))
    LA._store_result(str(path), live)
    assert live.machine_translation == 'Weglot', 'the fixture has to have an interior marker'

    again = LA.rejudge(str(path), 'https://x.org/')
    assert again.machine_translation == live.machine_translation
    assert ([(e.mechanism, e.url) for e in again.evidence if e.mechanism == 'translation_plugin']
            == [(e.mechanism, e.url) for e in live.evidence if e.mechanism == 'translation_plugin'])
    assert again.classification == live.classification
