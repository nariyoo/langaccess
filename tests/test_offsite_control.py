# -*- coding: utf-8 -*-
"""A language control that opens an encyclopedia article has not shown the site's own writing.

A language name linked to a Wikipedia article changes the page's language when clicked, but the
text is not the site's. The record names the control and has no language. Other hosts are not
refused in general: an organization's Spanish site on a domain of its own is its writing.
"""
from langaccess import core as LA


def test_an_encyclopedia_article_is_not_the_sites_writing():
    for landed in ('https://en.wikipedia.org/wiki/Idioma_espa%C3%B1ol',
                   'https://es.wikipedia.org/wiki/Idioma_espa%C3%B1ol',
                   'https://es.wiktionary.org/wiki/espa%C3%B1ol'):
        assert LA._control_left_site('https://www.dekalbny.org/', landed), landed


def test_an_organizations_other_domain_is_kept():
    assert not LA._control_left_site('https://www.healthyamericas.org/',
                                     'https://www.nuestrasalud.org/')
    assert not LA._control_left_site('https://www.city.gov/', 'https://www.ciudad.example/')


def test_the_sites_own_addresses_are_kept():
    for landed in ('https://www.lasvegasnevada.gov/es',
                   'https://es.lng.lasvegasnevada.gov/',
                   'https://lasvegasnevada.gov/'):
        assert not LA._control_left_site('https://www.lasvegasnevada.gov/', landed), landed


def test_a_translation_proxy_of_the_site_is_kept():
    """Google's rendering of the site is the widget at work, and other rules read it."""
    for landed in ('https://www-city-gov.translate.goog/?_x_tr_sl=en&_x_tr_tl=es',
                   'https://translate.google.com/translate?_x_tr_sl=en&u=https://www.city.gov/'):
        assert not LA._control_left_site('https://www.city.gov/', landed), landed


def test_an_address_that_is_not_one_is_left_alone():
    for landed in ('', None, 'javascript:void(0)', '#'):
        assert not LA._control_left_site('https://www.city.gov/', landed), landed


def test_the_record_it_leaves_counts_for_nothing():
    off = LA.Evidence('language_control', 'https://en.wikipedia.org/wiki/X',
                      LA.CONTROL_OFF_SITE_QUOTE % 'Español', '')
    assert LA.counted_evidence([off], '') == []
    assert LA.classification_for([off], '') == 'english_only'
    # the same landing with its language named counts as the site's own writing
    was = LA.Evidence('language_control', 'https://en.wikipedia.org/wiki/X', 'Idioma español',
                      'Spanish', rules=[10])
    assert LA.classification_for([was], '') == 'true_multilingual'
