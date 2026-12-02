# -*- coding: utf-8 -*-
"""A window of function words has to be prose in the language.

English sentences built from words the lists share with English, and lists of names built from
words they share with surnames, are not another language.
"""
import time
import unicodedata

import pytest

from langaccess import core as LA

needs_identifier = pytest.mark.skipif(LA._ft() is None, reason='the bundled identifier is absent')


def L(text, **kw):
    return LA.languages_in(text, script_words=True, **kw)


@needs_identifier
@pytest.mark.parametrize('sentence', [
    'Our DEI committee invites everyone to come learn about transit fare subsidies and join the dove release event.',
    'Our primary care center offers face-to-face support with alt formats and welcomes director Mai Tran for a LOR workshop.',
    'Meet at the Bay View parking lot with Nan Lee and bring an EPI kit for the tout community event.',
    'Take the city bus to see the ant exhibit with Kai Chen; we bet you will enjoy the DAR tour.',
    'In compliance with ADA rules, Dr. Yang and Kita Patel work with Kami Davis on lain accessibility.',
])
def test_an_english_sentence_of_shared_spellings_is_not_another_language(sentence):
    assert [x for x in L(sentence) if x != 'English'] == []


def test_a_staff_directory_is_not_spanish():
    assert L('Staff directory: Juan Carlos Del Rio, Maria Elena De La Cruz, Jose Antonio Dos Santos, '
             'Ana Lucia Como, Carlos Eduardo Para, Rosa Maria Peña, Luis Fernando Muñoz.') == []


def test_marked_vietnamese_names_are_not_vietnamese():
    assert L('Donors: Nguyễn Trọng Bảo, Trần Thị Như, Lê Văn Đông, Phạm Minh Đức, '
             'Hoàng Thị Mai, Vũ Quốc Dũng, Đặng Thị Lan, Bùi Văn Hùng.') == []


@needs_identifier
def test_a_form_printed_line_by_line_in_two_languages_is_read():
    form = ('Must be at least one year old. Debe tener un año de edad o más. Can Provide EIN / Puede '
            'proporcionar comprobante de EIN. Must be able to meet all criteria above. Debe poder cumplir '
            'todos los criterios anteriores para participar en el programa con nosotros.')
    assert 'Spanish' in L(form)


def test_capitals_are_prose_and_a_sentence_opening_capital_is_not_a_name():
    assert L('NUESTRA ORGANIZACIÓN OFRECE SERVICIOS GRATUITOS PARA TODAS LAS FAMILIAS. SI USTED NECESITA '
             'AYUDA, COMUNÍQUESE CON NOSOTROS DURANTE EL HORARIO DE ATENCIÓN TAMBIÉN POR CORREO.') == ['Spanish']
    assert LA._name_cased('Para') and not LA._name_cased('para') and not LA._name_cased('PARA')
    body = 'above. Debe poder'
    assert LA._opens_sentence(body, body.index('Debe')) and not LA._opens_sentence(body, body.index('poder'))


def test_a_name_is_taken_out_as_a_word():
    text = 'La oficina ofrece información sobre educación, vivienda y comunidad para el barrio.'
    assert L(text, exclude=['Info']) == L(text) == ['Spanish']


def test_decomposed_text_reads_like_composed_text():
    ko = ('우리 단체는 이민자 가정을 위해 무료 법률 상담과 지역 사회 지원 '
          '서비스를 제공합니다. 자세한 내용은 사무실로 문의해 주시기 바랍니다.')
    assert L(unicodedata.normalize('NFD', ko)) == L(ko) == ['Korean']


def test_russian_and_belarusian_are_named():
    ru = ('От имени нашего центра мы не принимаем плату за участие в '
          'этих важных встречах, да и регистрация открыта свободно.')
    be = ('Наша арганізацыя дапамагае сем’ям імігрантаў атрымаць '
          'бясплатную юрыдычную дапамогу і сацыяльную падтрымку ў '
          'нашым горадзе.')
    assert L(ru) == ['Russian'] and L(be) == ['Belarusian']


def test_nothing_and_long_runs_of_separators_are_read_without_delay():
    assert L(None) == [] and L('') == []
    start = time.time()
    L('word   ' * 10000)
    assert time.time() - start < 2.0


# ---- what the name test must not refuse


def test_a_title_case_heading_over_its_paragraph_is_read():
    assert 'Spanish' in L('Servicios Para Familias De Nuestra Comunidad\nOfrecemos orientacion legal gratuita y '
                          'apoyo con formularios de inmigracion para usted.')


def test_german_with_its_capitalized_nouns_is_read():
    assert L('Unsere Programme bieten Dienste, Gemeinschaft und Hilfe.') == ['German']


def test_a_bulleted_list_of_spanish_sentences_is_read():
    assert 'Spanish' in L('\u2022 Para familias de bajos ingresos. \u2022 Como solicitar citas. '
                          '\u2022 Tambien hay clases. \u2022 Puede llamar hoy.')


def test_short_vietnamese_sentences_that_open_with_marked_words_are_read():
    assert L('\u0110\u1ec3 gi\u00fap gia \u0111\u00ecnh b\u1ea1n. \u0110\u1ebfn v\u1edbi ch\u00fang ta. '
             '\u0110\u1ecdc tin moi. \u0110\u1eebng lo ngay.') == ['Vietnamese']


@needs_identifier
def test_bulgarian_without_its_own_listed_words_is_still_bulgarian():
    assert L('\u0417\u0430 \u0434\u0430 \u043d\u0435 \u0441\u0435 \u043d\u0430\u043b\u0430\u0433\u0430 \u0434\u0430 '
             '\u0447\u0430\u043a\u0430\u0442\u0435 \u043c\u043d\u043e\u0433\u043e \u0432\u0440\u0435\u043c\u0435 \u043e\u0442 '
             '\u0441\u0443\u0442\u0440\u0438\u043d\u0442\u0430, \u043c\u043e\u0436\u0435\u0442\u0435 \u0434\u0430 \u043d\u0438 '
             '\u043f\u0438\u0448\u0435\u0442\u0435 \u043e\u043d\u043b\u0430\u0439\u043d.') == ['Bulgarian']
