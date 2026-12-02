# -*- coding: utf-8 -*-
"""Connected prose the word lists miss is read off a run of sentences.

FUNC leaves out the commonest words of each language, since Spanish `de la los en es no son` are
names and English too. A plain paragraph can therefore clear no four-word window, so the
identifier is asked a sentence at a time and a language is read off a run of sentences it names.

A label, a list of names and a calendar row are not a run; a sentence has to be written mostly in
lower case.
"""
import pytest

from langaccess import core as LA

needs_identifier = pytest.mark.skipif(LA._ft() is None, reason='the bundled identifier is absent')

FOREST_GROVE = (
    'Goodwill offers free English classes at the Forest Grove Library. Fridays from 2:00-3:30pm in '
    'the Rogers Room. Registration is not required. Students at the beginning level are welcome! '
    'Goodwill ofrece clases de inglés gratis a la biblioteca de Forest Grove. Todos los viernes, '
    '2:00-3:30pm en la sala Rogers. No es necesario registrarse. Estudiantes de nivel principiante '
    'son bienvenidos! Map Agenda Facility Submit Event Print Email')
CASS = (
    'Pay a ticket online. • Se cobra un cargo fijo por conveniencia. La tarifa no es retenida por '
    'el secretario. • Acuerdo, pago y cierre de caso se registran automáticamente. • Ir a '
    'www.Judici.com Siga las instrucciones de la página de búsqueda de Judici E-Pay/E-Plea para '
    'localizar el caso e introduzca una petición y pague la multa. For Public Records: Any court '
    'records before 1998 will be indexed by book in our office.')
HOLLYWOOD = (
    'Calendar 29 30 3 Fri, Sep. 18 Live Music at Hollywood Beach Theatre Fri, Sep. 18 ArtsPark '
    'Movie Night featuring: Goat Sat, Sep. 19 Peace & Love in the Community Art Workshop Sat, Sep. '
    '19 Classic Car Show at the Beach Sun, Sep. 20 Farmers Market View All Events')


@needs_identifier
def test_a_run_of_spanish_sentences_beside_english_is_read():
    assert 'Spanish' in LA._prose_runs(FOREST_GROVE)
    assert LA.languages_in(FOREST_GROVE) == ['English', 'Spanish']


@needs_identifier
def test_the_word_lists_alone_did_not_read_it():
    hits = {m.group(0).lower() for m in LA.FUNC_RX['Spanish'].finditer(LA._fold(FOREST_GROVE))}
    assert len(hits) < LA.FUNC_DISTINCT_MIN


@needs_identifier
def test_a_paragraph_whose_listed_words_are_all_shared_is_read():
    assert 'Spanish' in LA.languages_in(CASS)


@needs_identifier
def test_the_quote_is_the_run_itself():
    assert 'Goodwill ofrece clases' in LA._quote(FOREST_GROVE, 'Spanish')


@needs_identifier
def test_english_calendar_rows_are_not_a_run():
    assert LA._prose_runs(HOLLYWOOD) == {}
    assert LA.languages_in(HOLLYWOOD) == ['English'] or LA.languages_in(HOLLYWOOD) == []


@needs_identifier
def test_place_names_and_a_roster_are_not_a_run():
    names = ('Our partners include Casa de Maryland. La Clinica del Pueblo. Centro de los Derechos '
             'del Migrante. Mary De La Cruz and Jose Del Rio lead the board. Los Angeles, San '
             'Diego, El Cajon and La Mesa are served.')
    assert LA._prose_runs(names) == {}


@needs_identifier
def test_one_short_sentence_is_not_a_run():
    assert LA._prose_runs('Welcome to the clinic. No es necesario registrarse. Open daily.') == {}


def test_a_sentence_of_prose_is_mostly_lower_case():
    assert LA._prose_shape('Todos los viernes en la sala Rogers.')
    assert not LA._prose_shape('18 ArtsPark Movie Night featuring: Goat Sat, Sep.')
    assert not LA._prose_shape('TORRES TAX AND ACCOUNTING Contabilidad e Impuestos.')
    assert not LA._prose_shape('Sí.')
    # letter-spaced display type, which the identifier can name Spanish
    assert not LA._prose_shape('Y o u r w e l l n e s s j o u r n e y i s u n i q u e')
    assert LA._prose_shape('Vino a la clínica y se fue a casa.')


def test_only_languages_the_word_lists_cover_can_be_named():
    assert set(LA.PROSE_LID.values()) <= set(LA.FUNC)
    assert LA.ENGLISH not in LA.PROSE_LID.values()


def test_without_the_identifier_nothing_is_read(monkeypatch):
    monkeypatch.setattr(LA, '_ft', lambda: None)
    assert LA._prose_runs(FOREST_GROVE) == {}
