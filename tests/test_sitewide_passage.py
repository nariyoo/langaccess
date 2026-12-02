# -*- coding: utf-8 -*-
"""A passage in another language printed on every page is not the site's furniture.

Furniture is found by repetition: a segment on most pages read is the nav, the footer or the cookie
banner. On the home read a repeated segment is kept when it is a passage and not a label, so a
class schedule in Arabic printed on every page still counts.
"""
import pytest

from langaccess import core as LA

ARABIC = ('دروس اللغة الإنجليزية كلغة ثانية نقدمها يومي الإثنين والأربعاء من الساعة العاشرة حتى '
          'الثانية عشرة، ودروس الهجرة والتجنس نقدمها يومي الثلاثاء والخميس من الساعة العاشرة حتى '
          'الثانية عشرة. الدروس تعطى في مركز عدن للنساء فقط، ونقوم بتعبئة طلبات الهجرة.')
SPANISH = ('Si usted tiene una queja con respecto a su capacidad para participar en un programa o '
           'actividad de la Ciudad, por favor comuníquese con la oficina del administrador. La '
           'oficina responderá a su queja dentro de quince días hábiles.')
FOOTER = ('Copyright 2026 City of Example. All rights reserved. The City of Example does not '
          'discriminate on the basis of disability in admission to its programs or activities. '
          'Contact the office of the city manager for more information.')
PAGE = '\n'.join(['Home', 'About', 'Contact', ARABIC, 'Welcome to our organization.', FOOTER])
BOILER = {'Home', 'About', 'Contact', ARABIC, FOOTER}


def test_a_passage_in_another_script_is_a_sitewide_passage():
    assert LA._sitewide_passage(ARABIC)


@pytest.mark.skipif(LA._ft() is None, reason='the bundled identifier is absent')
def test_a_spanish_notice_is_a_sitewide_passage():
    assert LA._sitewide_passage(SPANISH)


def test_labels_and_english_furniture_are_not():
    assert not LA._sitewide_passage('Inicio')
    assert not LA._sitewide_passage('中文 | Español | Tiếng Việt | 한국어')
    assert not LA._sitewide_passage(FOOTER)
    assert not LA._sitewide_passage('2026 ' * 40)


def test_the_home_read_keeps_it_and_an_interior_read_does_not():
    home = LA._drop_boilerplate(PAGE, BOILER, 'https://example.org/', home=True)
    inner = LA._drop_boilerplate(PAGE, BOILER, 'https://example.org/about')
    assert ARABIC in home and ARABIC not in inner
    # the nav and the English footer are furniture on both
    assert 'Copyright' not in home and 'Contact' not in home
    assert 'Welcome to our organization.' in home and 'Welcome to our organization.' in inner


def test_a_page_with_no_furniture_reads_as_before():
    assert (LA._drop_boilerplate(PAGE, set(), 'https://example.org/', home=True)
            == LA._drop_boilerplate(PAGE, set(), 'https://example.org/'))
