# -*- coding: utf-8 -*-
"""Widget signs: Google's customization tag alone, the Frenglish plugin, and a cloned marketplace
help footer, which is injected text and not the site's Indonesian.
"""
from langaccess import core as LA

BODY = '<p>' + 'Health care programs and affordable housing for the community. ' * 15 + '</p>'
META = '<meta name="google-translate-customization" content="9e3dc681658fdc6e-8291331ddc0424ce">'


def _rec(head='', body='', mt='Google Translate'):
    home = 'https://example.org/'
    return {'url': home, 'machine_translation': mt, 'pages_read': 1, 'evidence': [],
            'pages': {home: '<html><head>' + head + '</head><body>' + BODY + body + '</body></html>'}}


def test_the_customization_tag_alone_names_no_widget():
    r = LA.rejudge(_rec(head=META))
    assert r.machine_translation == '' and r.classification == 'english_only'
    assert LA.GOOGLE_META_ONLY_NOTE in r.note


def test_a_control_with_no_runtime_does_not_keep_it():
    # a class token that could be a trigger, with nothing for it to operate
    r = LA.rejudge(_rec(head=META, body='<div class="Language">ESL classes</div>'))
    assert r.machine_translation == ''


def test_the_tag_beside_the_element_still_names_google():
    r = LA.rejudge(_rec(head=META, body='<div id="google_translate_element"></div>'))
    assert r.machine_translation == 'Google Translate'
    # the tag with the template's language select
    r = LA.rejudge(_rec(head=META, body='<select id="google_translate_languages"><option>Spanish</option></select>'))
    assert r.machine_translation == 'Google Translate'


def test_frenglish_is_named_by_its_plugin_path_and_its_selector():
    script = '<script src="https://icdayton.org/wp-content/plugins/frenglish-translations/frenglish.bundle_v2.js"></script>'
    assert LA.widget_name(script, 'https://icdayton.org/en/') == 'Frenglish'
    assert LA.widget_name('<div class="frenglish-language-selector-wrapper no-translate">',
                          'https://icdayton.org/en/') == 'Frenglish'
    assert LA.WIDGET_KIND['Frenglish'][0] == 'machine_translate'
    # the attribute the plugin writes on every string is not the plugin
    assert LA.widget_name('<p data-frenglish-key="75dd5f23">Prayer times</p>', 'https://icdayton.org/en/') == ''


def test_a_cloned_marketplace_footer_is_injected_text():
    footer = ('RAJABANDOT Result Togel Online Login Daftar Hubungi Kami Pusat Bantuan Order & Pembayaran '
              'Pembatalan Pesanan Pengiriman Pengembalian Barang & Dana Pesanan Saya Wishlist')
    assert LA._injected(footer)
    assert not LA._injected('Hubungi kami untuk informasi tentang kelas bahasa Indonesia dan acara komunitas.')


# ---- edge cases

def test_google_named_without_the_tag_is_not_the_tag_case():
    cookie = ('<script>document.cookie="googtrans=/en/es";</script><iframe class="skiptranslate"></iframe>'
              '<button class="translate-btn">Spanish</button>')
    for body in (cookie, '<button id="translate-btn"><a href="#googtrans(en|es)">Spanish</a></button>'):
        r = LA.rejudge(_rec(body=body))
        assert r.machine_translation == 'Google Translate', body
        assert LA.GOOGLE_META_ONLY_NOTE not in r.note


def test_the_tag_pattern_reads_one_meta_element():
    assert LA.GOOGLE_META_RX.sub('', META) == ''
    assert LA.GOOGLE_META_RX.sub('', '<metadata name="google-translate-customization">') != ''
    assert LA.GOOGLE_META_RX.sub('', '<meta ' * 10000) == '<meta ' * 10000      # linear on unclosed tags


def test_a_class_that_only_contains_the_frenglish_selector_name_is_not_frenglish():
    assert LA.widget_name('<div class="my-frenglish-language-selector-test"></div>', 'https://x.org/') == ''


def test_a_help_centre_in_indonesian_is_not_injected_text():
    assert not LA._injected_quote('Selamat datang di Pusat Bantuan untuk komunitas kami dan keluarga Anda yang '
                                  'membutuhkan layanan hukum serta pendidikan gratis setiap minggu.', 'Indonesian')


def test_a_leftover_tag_does_not_hide_another_vendor():
    gt = ('<div class="gtranslate_wrapper"><a href="#" class="glink">Espa\u00f1ol</a></div>'
          '<script src="https://cdn.gtranslate.net/widgets/latest/float.js"></script>')
    assert LA.widget_name(META + gt, 'https://example.org/') == 'GTranslate'
    assert LA.widget_name(META, 'https://example.org/') == 'Google Translate'     # alone


def test_the_google_language_translator_plugin_beside_the_tag_is_google():
    plug = '<script src="https://example.org/wp-content/plugins/google-language-translator/js/scripts.js"></script>'
    assert LA.rejudge(_rec(head=META, body=plug)).machine_translation == 'Google Translate'
