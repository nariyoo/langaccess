# -*- coding: utf-8 -*-
"""A visitor's words are not the organization's, wherever the page prints them.

Client statements in `<pre>` blocks, readers' and spam comments, and a gallery of donors' names
are not the organization's writing. An attributed quotation and a comment thread are taken out of the counted text
and recorded as `testimonial` evidence; Vietnamese is read only where its marks are written.
"""
import pytest

from langaccess import core as LA

ENGLISH = '<p>' + 'We offer low-cost legal advice to our immigrant neighbors in West Tennessee. ' * 12 + '</p>'
STATEMENT = ('“He recibido las mejores atenciones del equipo de ASIS. Aclararon mis dudas, me guiaron en '
             'todo el proceso y asesoraron dedicadamente para mi entrevista. Además consideraron mis bajos '
             'ingresos obteniendo beneficio en los costos. ¡Gracias a ASIS obtuve mi naturalización como '
             'ciudadana Americana! -ASIS client, Mexico')
NOTICE = ('La oficina ofrece clases de inglés gratis todos los viernes en la biblioteca. No es necesario '
          'registrarse y los estudiantes de nivel principiante son bienvenidos. Para más información, '
          'llame a la oficina durante el horario de atención.')


def _site(body):
    home = 'https://example.org/'
    return {'url': home, 'machine_translation': '', 'pages_read': 1, 'evidence': [],
            'pages': {home: '<html><body>' + ENGLISH + body + '</body></html>'}}


def test_a_quotation_closed_by_a_dash_and_a_name_is_quoted_speech():
    assert LA._quoted_speech(STATEMENT)
    assert LA._quoted_speech('“Nuestra ciudad necesita este teatro y lo necesita ahora.”',
                             '— María López, vecina')


def test_the_site_s_own_sentences_are_not():
    assert not LA._quoted_speech(NOTICE)
    # a quoted word at the head of a sentence, and a dash inside one
    assert not LA._quoted_speech('“Bienvenidos” es nuestro lema y por eso ofrecemos clases de inglés '
                                 'todos los viernes en la biblioteca.')
    assert not LA._quoted_speech('Ofrecemos clases de inglés gratis - todos los viernes en la sala Rogers')
    # a quotation with nobody named under it
    assert not LA._quoted_speech('“Nuestra ciudad necesita este teatro y lo necesita ahora.”',
                                 'Read the full statement on our news page.')


def test_an_attributed_statement_does_not_make_the_site_multilingual():
    r = LA.rejudge(_site('<pre><code>' + STATEMENT + '</code></pre>'))
    assert r.classification == 'english_only'
    quoted = [e for e in r.evidence if e.mechanism == LA.MECH_TESTIMONIAL]
    assert [e.language for e in quoted] == ['Spanish'] and quoted[0].sufficiency == LA.SUFF_TOKEN


def test_the_same_words_as_the_site_s_notice_still_count():
    # Counted as the site's own passage; under rule 3 a passage inside an English page is recorded
    # (criteria C3) and does not make the site true_multilingual.
    r = LA.rejudge(_site('<p>' + NOTICE + '</p>'))
    assert r.classification == 'english_only'
    assert 'Spanish' in r.criteria['passages']


@pytest.mark.parametrize('open_tag', ['<div id="comments" class="comments-area"><ol class="comment-list">',
                                      '<ol class="commentlist">',
                                      '<section class="wfoQBm wc-comments-root">'])
def test_a_comment_thread_is_visitors_words(open_tag):
    close = '</ol></div>' if 'comments-area' in open_tag else ('</ol>' if '<ol' in open_tag else '</section>')
    r = LA.rejudge(_site(open_tag + '<li><p>' + NOTICE + '</p></li>' + close))
    assert r.classification == 'english_only'


def test_a_comment_icon_or_form_field_is_not_a_thread():
    for attrs in ('class="fa fa-comment"', 'class="comment-form-comment"', 'id="comment"'):
        assert not LA._is_quoted_element('span', ' ' + attrs)


def test_unmarked_vietnamese_names_are_not_vietnamese():
    names = ('Quan Nguyen Read Hoa and Anh Thi Khong Read Nguyen Tu Tu Nguyen Read Tran Thi Nhu Y Read '
             'Phong Vo and Dao Huynh Thi Huyen Dong and Suong Tran Read Hieu Trong Phan Ban Nguyen Read '
             'Khong Nhu Trong Dong Thi')
    hits = {m.group(0) for m in LA.FUNC_RX['Vietnamese'].finditer(LA._fold(names))}
    assert len(hits) >= LA.FUNC_DISTINCT_MIN            # the word lists alone would read it
    assert 'Vietnamese' not in LA.languages_in(names, aux=False)


def test_written_vietnamese_is_still_read():
    text = ('Chúng tôi cung cấp dịch vụ miễn phí cho cộng đồng người Việt. '
            'Xin vui lòng liên hệ với văn phòng của chúng tôi để biết thêm thông tin '
            'về các chương trình và những dịch vụ khác trong khu vực này.')
    assert 'Vietnamese' in LA.languages_in(text, aux=False)


# ---- the site's own words, which still count

def test_a_quoted_word_or_title_at_the_head_of_a_sentence_is_not_quoted_speech():
    assert not LA._quoted_speech('\u201cBienvenidos\u201d es nuestro lema: ofrecemos clases de ingl\u00e9s gratis todos los '
                                 'viernes para toda la comunidad de 9 a.m.\u201312 p.m. en la sala principal.')
    assert not LA._quoted_speech('\u201cPrograma de Asistencia Legal y Ciudadan\u00eda para Familias\u201d \u2014 informaci\u00f3n '
                                 'sobre horarios y requisitos.')
    assert not LA._quoted_speech('"Classes are held every Tuesday and Thursday at the St.-Mary Community Center"')
    assert not LA._quoted_speech('\u201cTodos tienen derecho a un abogado y a un int\u00e9rprete gratuito en el tribunal.\u201d',
                                 '---')


def test_only_the_attributed_copy_is_taken_out():
    quote = '\u201cOfrecemos clases de ingl\u00e9s gratis todos los viernes en el centro.\u201d'
    body = LA._drop_boilerplate(quote + '\n- Mar\u00eda L\u00f3pez\nSome other text.\n' + quote, set())
    assert body.count(quote) == 1


def test_spanish_accents_beside_vietnamese_names_are_not_vietnamese_marks():
    names = ('Quan Nguyen, Trong Phan, Khong Nhu, Dong Thi, Ban Le, Jos\u00e9 Garc\u00eda, Mar\u00eda L\u00f3pez, '
             'Sof\u00eda P\u00e9rez, Ra\u00fal G\u00f3mez')
    assert 'Vietnamese' not in LA.languages_in(names, aux=False)


def test_tilde_and_capital_vietnamese_letters_are_marks():
    rx = LA.MARKED_WORD_RX['Vietnamese']
    assert {'c\u0169ng', 'ngh\u0129', 'V\u0169'} <= set(rx.findall('T\u00f4i c\u0169ng ngh\u0129 b\u00e1c s\u0129 V\u0169 cho em'))
    assert rx.findall('NG\u01af\u1edcI VI\u1ec6T') == ['NG\u01af\u1edcI', 'VI\u1ec6T']
    assert rx.findall('a' * 20000) == []                # anchored: no quadratic scan


def test_an_apostrophe_inside_a_quotation_does_not_close_it():
    assert LA._quoted_speech('\u201cWe\u2019ve received the best help from ASIS and they guided us through everything.\u201d '
                             '-ASIS client, Mexico')
    assert LA._quoted_speech('\u00ab J\u2019ai re\u00e7u un excellent service juridique pour toute ma famille aujourd\u2019hui. \u00bb',
                             '\u2014 Marie Dupont')


def test_an_attribution_opens_with_a_capital():
    assert not LA._quoted_speech('"Estoy muy agradecida con todo el equipo de esta organizacion." - \u00e9l dijo ayer')


def test_a_bare_comment_list_is_a_thread():
    r = LA.rejudge(_site('<ol class="comment-list"><li><p>' + NOTICE + '</p></li></ol>'))
    assert r.classification == 'english_only'
