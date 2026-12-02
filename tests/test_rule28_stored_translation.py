"""Rule 28: a live widget's translation is machine_translate; a stored, owner-editable
translation is published text and counts as true_multilingual."""
from langaccess import core as C


def _page(url, lang='Spanish', server=True):
    return C.Evidence('translated_page', url, 'texto', lang, server_html=server)


def _control(url='https://x.org/', lang='Spanish'):
    return C.Evidence('language_control', url, 'texto', lang)


def test_google_translate_stays_a_live_widget():
    assert C.classification_for([_control()], 'Google Translate') == 'machine_translate'
    # Granicus runs Google on the server: sent by the server, still a live machine translation
    assert C.classification_for([_page('https://x.gov/Home?lang_update=6393')], 'Google Translate') == 'machine_translate'
    # by behavior, a page the server sends at the site's own /es/ is published whatever widget sits
    # on the home page; Google cannot put its output in the server's response
    assert C.classification_for([_page('https://x.gov/es/')], 'Google Translate') == 'true_multilingual'
    assert C.classification_for([_page('https://x.gov/es/', server=False)], 'Google Translate') == 'machine_translate'


def test_a_stored_translation_system_is_published_text():
    for vendor in ('Weglot', 'Bablic', 'Localize', 'ConveyThis', 'MotionPoint'):
        assert C.classification_for([_page('https://x.org/es/')], vendor) == 'true_multilingual', vendor
        assert 18 in C.classification_rules([_page('https://x.org/es/')], vendor)


def test_gtranslate_counts_as_published_only_when_the_server_sends_the_page():
    # the free widget rewrites the page in place through Google
    assert C.classification_for([_control()], 'GTranslate') == 'machine_translate'
    assert C.classification_for([_page('https://x.org/es/', server=False)], 'GTranslate') == 'machine_translate'
    # the paid tier serves the stored translation at /es/ or es.
    assert C.classification_for([_page('https://x.org/es/')], 'GTranslate') == 'true_multilingual'
    assert C.classification_for([_page('https://es.x.org/')], 'GTranslate') == 'true_multilingual'


def test_a_stored_system_that_produced_nothing_is_not_published_text():
    assert C.classification_for([], 'Weglot', route_was_english=True) == 'english_only'
    assert C.classification_for([], 'Weglot', control_dead=True) == 'machine_translate'


def test_mirrors_with_no_system_named_are_not_moved_by_rule_28():
    ev = [_page(f'https://x.org/{c}', l) for c, l in
          (('de', 'German'), ('fr', 'French'), ('es', 'Spanish'), ('it', 'Italian'), ('nl', 'Dutch'))]
    assert C.classification_for(ev, '') == 'machine_translate'
