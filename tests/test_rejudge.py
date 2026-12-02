# -*- coding: utf-8 -*-
"""Judging a stored capture again, without going back to the web.

Two things have to hold. The re-judge must not touch the network, because one that refetches is a
live audit under another name. And it must apply the same detection and judgment the live audit
applies, because a second copy of the rule is a second answer.
"""
import asyncio
import hashlib
import json
import re

import pytest

from langaccess import core as LA
from test_engineering import _MapBrowser, _PlainClient, _page


# An English home page linking a Spanish /servicios page. Small so that the browser text and what
# `_text_from_html` reads back from the stored HTML are the same, and the round trip tests the
# judgment and not the two extractors.
_ES = ('Nuestros servicios para la comunidad son gratuitos. Ofrecemos informacion y recursos '
       'para las familias que necesitan ayuda con este proceso, y todos pueden hacer una cita. ')
_HOME_TEXT = 'Welcome to our center. We help families with legal questions every day of the week.'
_SITE = {
    'https://x.org/': ('<html><head><title>Centro</title></head><body>'
                       '<a href="/servicios">Servicios</a><p>' + _HOME_TEXT + '</p></body></html>',
                       _HOME_TEXT, 200),
    'https://x.org/servicios': _page(_ES * 3),
}


def _audit_and_store(site, path, url='https://x.org/', **kw):
    """Run the crawl over a fake browser and write the record the way `audit_async(store=)` does."""
    b = _MapBrowser(site, plain=_PlainClient({}))
    r = asyncio.run(LA._audit_async(url, browser=b, keep_pages=True, **kw))
    LA._store_result(str(path), r)
    return r


def test_a_stored_capture_is_judged_to_the_same_answer_as_the_live_run(tmp_path):
    """Audit, store, re-judge: every judged field matches the live crawl."""
    path = tmp_path / 'run.jsonl'
    live = _audit_and_store(_SITE, path)
    assert live.classification == 'true_multilingual', 'the fixture has to have something to find'

    again = LA.rejudge(str(path), 'https://x.org/')
    assert again.classification == live.classification
    assert again.languages == live.languages == ['English', 'Spanish']
    assert again.authorship == live.authorship == LA.AUTHOR_AUTHORED
    assert again.sufficiency == live.sufficiency
    assert again.by_language == live.by_language
    assert again.machine_translation == live.machine_translation
    assert again.rules == live.rules
    assert [e.mechanism for e in again.evidence] == [e.mechanism for e in live.evidence]
    assert [e.language for e in again.evidence] == [e.language for e in live.evidence]
    assert [e.sufficiency for e in again.evidence] == [e.sufficiency for e in live.evidence]
    assert [e.authorship for e in again.evidence] == [e.authorship for e in live.evidence]
    # a re-judged row describes the site as captured, so it keeps the capture's date and version
    assert again.audited_at == live.audited_at
    assert again.tool_version == live.tool_version


def test_a_re_judge_says_what_it_could_not_reproduce(tmp_path):
    """Fields a re-judge cannot reproduce are named; a live audit's list is empty.

    No browser-text code: the live audit reads the stored document through `_page_text`, so the
    reading is reproduced exactly. A capture cannot hold a fetch, a click, a probe, a page's
    origin or a pass that was never made.
    """
    path = tmp_path / 'run.jsonl'
    live = _audit_and_store(_SITE, path)
    again = LA.rejudge(str(path), 'https://x.org/')

    assert live.unreproducible == []
    assert set(again.unreproducible) == {LA.REJUDGE_SERVER_CONFIRMATION,
                                         LA.REJUDGE_CLICKED_CONTROLS, LA.REJUDGE_ROUTE_PROBE,
                                         LA.REJUDGE_PAGE_ORIGIN, LA.REJUDGE_ESCALATION}
    assert not hasattr(LA, 'REJUDGE_BROWSER_TEXT'), (
        'the code is retired, and a constant nothing emits is a limit a reader would still look up')
    for code in again.unreproducible:
        assert code in LA.REJUDGE_LIMITS
        assert len(LA.REJUDGE_LIMITS[code]) > 80, f'{code} needs a reason a person can act on'
    # and the codes survive into the row a census would store
    back = json.loads(json.dumps(again.to_dict(), ensure_ascii=False))
    assert LA.REJUDGE_SERVER_CONFIRMATION in back['unreproducible']


def test_a_re_judge_makes_no_network_call_at_all(tmp_path, monkeypatch):
    """Every network entry point is patched to fail; the re-judge still answers."""
    path = tmp_path / 'run.jsonl'
    _audit_and_store(_SITE, path)

    def boom(*a, **k):
        raise AssertionError('the re-judge reached the network')

    async def aboom(*a, **k):
        raise AssertionError('the re-judge reached the network')

    for name in ('_playwright', '_launch', '_plain_fetch', '_confirm_server_html',
                 '_robots_allowed', '_sitemap_pages', '_host_is_public', '_read',
                 '_click_language_controls', '_install_host_guard'):
        monkeypatch.setattr(LA, name, aboom if name != '_playwright' else boom)
    monkeypatch.setattr(LA.asyncio, 'get_running_loop', boom)

    r = LA.rejudge(str(path), 'https://x.org/')
    assert isinstance(r, LA.Result)
    assert r.classification == 'true_multilingual'
    assert r.languages == ['English', 'Spanish']


def test_the_judgement_is_the_same_functions_and_not_a_second_copy(tmp_path, monkeypatch):
    """If `classification_for` changes, the re-judge changes with it."""
    path = tmp_path / 'run.jsonl'
    _audit_and_store(_SITE, path)
    monkeypatch.setattr(LA, 'classification_for', lambda *a, **k: 'a made-up class')
    assert LA.rejudge(str(path), 'https://x.org/').classification == 'a made-up class'


def test_a_record_can_be_handed_over_directly_as_well_as_by_path(tmp_path):
    path = tmp_path / 'run.jsonl'
    _audit_and_store(_SITE, path)
    rec = list(LA.read_store(str(path)))[0]
    assert LA.rejudge(rec).classification == 'true_multilingual'
    # a file with one record needs no url; a file with several does
    _audit_and_store(_SITE, path, url='https://x.org/')
    with pytest.raises(ValueError):
        LA.rejudge(str(path))
    assert LA.rejudge(str(path), 'https://x.org').classification == 'true_multilingual'
    with pytest.raises(KeyError):
        LA.rejudge(str(path), 'https://not-in-the-file.org')


def test_a_gzipped_store_is_read_back(tmp_path):
    path = tmp_path / 'run.jsonl.gz'
    _audit_and_store(_SITE, path)
    assert LA.rejudge(str(path)).classification == 'true_multilingual'


def test_a_site_that_was_never_read_re_judges_to_what_it_was(tmp_path):
    """A record with no pages keeps its stored classification; deriving `english_only` from an empty
    capture would claim something never checked."""
    path = tmp_path / 'run.jsonl'
    b = _MapBrowser({'https://www.facebook.com/someorg': _page('A page about the organization.')})
    live = asyncio.run(LA._audit_async('https://www.facebook.com/someorg', browser=b,
                                       keep_pages=True))
    LA._store_result(str(path), live)
    again = LA.rejudge(str(path))
    assert again.classification == live.classification == 'unreachable'
    assert again.rules == live.rules == [1]
    assert again.unreproducible == [LA.REJUDGE_NO_PAGES]


# ---------------------------------------------------------------- what a capture cannot carry
_WIDGET_SITE = {
    'https://y.org/': ('<html><head><title>Casa</title>'
                       '<script src="//translate.google.com/translate_a/element.js"></script>'
                       '</head><body><p>' + _HOME_TEXT + '</p>'
                       '<a href="/services">Services</a></body></html>',
                       _HOME_TEXT, 200),
    'https://y.org/services': _page('Our office helps with paperwork. ' + _ES * 2),
}


def test_the_server_confirmation_is_carried_forward_rather_than_re_derived(tmp_path):
    """The server-HTML check fetches without JavaScript. A stored page is the rendered DOM, which a
    widget has already written into, so the flag is kept from the capture and the limit is recorded."""
    path = tmp_path / 'run.jsonl'
    server = {'https://y.org/services': '<html><body><p>' + _ES * 2 + '</p></body></html>'}
    b = _MapBrowser(_WIDGET_SITE, plain=_PlainClient(server))
    live = asyncio.run(LA._audit_async('https://y.org/', browser=b, keep_pages=True))
    LA._store_result(str(path), live)

    assert live.machine_translation == 'Google Translate'
    assert any(e.server_html for e in live.evidence), 'the fixture has to confirm one page'
    assert live.classification == 'true_multilingual'

    again = LA.rejudge(str(path))
    assert again.machine_translation == 'Google Translate'
    assert again.classification == live.classification
    assert again.authorship == live.authorship == LA.AUTHOR_AUTHORED
    assert [e.server_html for e in again.evidence] == [e.server_html for e in live.evidence]
    assert LA.REJUDGE_SERVER_CONFIRMATION in again.unreproducible


def test_a_clicked_control_is_carried_forward_because_it_cannot_be_clicked_again():
    """A control with no href is found by clicking, which a stored document cannot record, so the
    evidence is kept and the limit is stated."""
    rec = {'url': 'https://z.org/', 'classification': 'true_multilingual', 'machine_translation': '',
           'note': '', 'pages_read': 1, 'audited_at': '2026-07-30T00:00:00Z',
           'tool_version': '0.2.0',
           'evidence': [{'mechanism': 'language_control', 'url': 'https://z.org/',
                         'quote': 'Nuestros servicios son gratuitos', 'language': 'Spanish',
                         'server_html': False, 'server_plugin': False,
                         'authorship': '', 'sufficiency': 0, 'rules': [6, 8, 9]}],
           'pages': {'https://z.org/': '<html><body><p>' + _HOME_TEXT + '</p></body></html>'}}
    r = LA.rejudge(rec)
    assert [e.mechanism for e in r.evidence] == ['language_control']
    assert r.evidence[0].language == 'Spanish'
    assert r.evidence[0].rules == [6, 8, 9]
    assert LA.REJUDGE_CLICKED_CONTROLS in r.unreproducible
    assert r.classification == LA.classification_for(r.evidence, '')


def test_rule_fifteen_comes_off_the_stored_note_because_the_route_is_not_captured():
    """A route that returned the home page is not stored, so rule 15 is read from the note the live
    audit wrote, and the limit says so."""
    rec = {'url': 'https://w.org/', 'note': 'locale route returned English',
           'machine_translation': 'Weglot', 'pages_read': 1, 'evidence': [],
           'pages': {'https://w.org/':
                     '<html><head><script src="//cdn.weglot.com/weglot.min.js"></script></head>'
                     '<body><p>' + _HOME_TEXT + '</p><aside class="weglot-container"></aside>'
                     '</body></html>'}}
    r = LA.rejudge(rec)
    assert r.machine_translation == 'Weglot', 'the widget is re-read from the stored document'
    assert r.classification == 'english_only'
    assert 15 in r.rules
    assert LA.REJUDGE_ROUTE_PROBE in r.unreproducible
    # without the note the same capture is machine_translate
    r2 = LA.rejudge(dict(rec, note=''))
    assert r2.classification == 'machine_translate'


def test_a_whole_store_file_is_judged_at_once(tmp_path):
    path = tmp_path / 'run.jsonl'
    _audit_and_store(_SITE, path)
    b = _MapBrowser(_WIDGET_SITE, plain=_PlainClient({}))
    LA._store_result(str(path), asyncio.run(LA._audit_async('https://y.org/', browser=b,
                                                            keep_pages=True)))
    got = LA.rejudge_store(str(path))
    assert [r.url for r in got] == ['https://x.org/', 'https://y.org/']
    assert [r.url for r in LA.rejudge_store(str(path), ['https://y.org'])] == ['https://y.org/']


def test_the_cli_re_judges_a_store_file_without_a_browser(tmp_path, capsys):
    from langaccess import cli as CLI

    path = tmp_path / 'run.jsonl'
    _audit_and_store(_SITE, path)
    assert CLI.main(['--rejudge', str(path), '--json']) == 0
    rows = [json.loads(l) for l in capsys.readouterr().out.splitlines() if l.strip()]
    assert len(rows) == 1
    assert rows[0]['classification'] == 'true_multilingual'
    assert rows[0]['languages'] == ['English', 'Spanish']
    assert LA.REJUDGE_SERVER_CONFIRMATION in rows[0]['unreproducible']
    assert rows[0]['rules']

    assert CLI.main(['--rejudge', str(path)]) == 0
    out = capsys.readouterr().out
    assert 'rules' in out and 'not re-run' in out


# Old-shape records: `authorship` was stored as `provenance`. Stored captures are read long after
# they are taken, so the old key is read for good. The deprecated code aliases are a separate
# promise and last one release.
def _as_old_shape(rec):
    """The same record with the old key name at every depth."""
    def ren(o):
        if isinstance(o, dict):
            return {('provenance' if k == 'authorship' else k): ren(v) for k, v in o.items()}
        if isinstance(o, list):
            return [ren(v) for v in o]
        return o
    out = ren(rec)
    out['tool_version'] = '0.2.0'
    return out


def test_a_record_in_the_old_shape_still_round_trips(tmp_path):
    """Re-judge a capture in the old shape and get the answer the same capture gives today."""
    path = tmp_path / 'run.jsonl'
    _audit_and_store(_SITE, path)
    now = json.loads((tmp_path / 'run.jsonl').read_text(encoding='utf-8').splitlines()[0])
    old = _as_old_shape(now)
    assert 'provenance' in old['evidence'][0] and 'authorship' not in old['evidence'][0], (
        'the fixture has to actually be in the old shape or this test proves nothing')

    a, b = LA.rejudge(now), LA.rejudge(old)
    assert b.classification == a.classification == 'true_multilingual'
    assert b.languages == a.languages == ['English', 'Spanish']
    assert b.authorship == a.authorship == LA.AUTHOR_AUTHORED
    assert b.sufficiency == a.sufficiency
    assert b.by_language == a.by_language
    assert b.rules == a.rules
    assert [(e.mechanism, e.language, e.authorship, e.sufficiency) for e in b.evidence] == \
           [(e.mechanism, e.language, e.authorship, e.sufficiency) for e in a.evidence]
    assert b.tool_version == '0.2.0'


def test_the_old_key_is_read_off_a_stored_row_and_not_merely_re_derived(tmp_path):
    """`authorship_of` prefers a stored value over deriving one. Here the stored `server_plugin`
    differs from the derived `authored`, so only reading the old key gives the right answer."""
    row = {'mechanism': 'inline_text', 'url': 'https://x.org/a', 'language': 'Spanish',
           'quote': '...', 'server_html': True, 'server_plugin': False}
    assert LA.authorship_of(dict(row)) == LA.AUTHOR_AUTHORED, 'the derivation says authored'
    assert LA.authorship_of(dict(row, provenance='server_plugin')) == LA.AUTHOR_SERVER_PLUGIN
    assert LA.authorship_of(dict(row, authorship='server_plugin')) == LA.AUTHOR_SERVER_PLUGIN
    # the new key wins when a row has both
    assert LA.authorship_of(dict(row, authorship='client_widget',
                                 provenance='server_plugin')) == LA.AUTHOR_CLIENT_WIDGET


def test_read_store_hands_back_an_old_shape_row_untouched_and_the_judgement_reads_it(tmp_path):
    """`read_store` returns raw dicts, so the judgment functions must read the old key directly,
    without `rejudge`."""
    path = tmp_path / 'run.jsonl'
    _audit_and_store(_SITE, path)
    now = json.loads(path.read_text(encoding='utf-8').splitlines()[0])
    old = _as_old_shape(now)
    old_path = tmp_path / 'old_shape.jsonl'
    old_path.write_text(json.dumps(old, ensure_ascii=False) + '\n', encoding='utf-8')

    got = list(LA.read_store(str(old_path)))
    assert len(got) == 1 and 'provenance' in got[0]['evidence'][0]

    ev_old, ev_now = got[0]['evidence'], now['evidence']
    assert LA.classification_for(ev_old, '') == LA.classification_for(ev_now, '') == 'true_multilingual'
    assert LA.authorship_summary(ev_old, '') == LA.authorship_summary(ev_now, '')
    assert LA.language_summary(ev_old, '') == LA.language_summary(ev_now, '')
    assert [LA.authorship_of(e) for e in ev_old] == [LA.authorship_of(e) for e in ev_now]


def test_the_deprecated_names_still_answer_for_one_release():
    """The `provenance` names still answer. No warning: they are read on every piece of evidence,
    so the deprecation is stated in the docstrings instead."""
    import langaccess

    assert (langaccess.PROV_AUTHORED, langaccess.PROV_SERVER_PLUGIN,
            langaccess.PROV_CLIENT_WIDGET, langaccess.PROV_NONE) == (
        LA.AUTHOR_AUTHORED, LA.AUTHOR_SERVER_PLUGIN, LA.AUTHOR_CLIENT_WIDGET, LA.AUTHOR_NONE)
    for name in ('provenance_of', 'provenance_summary',
                 'PROV_AUTHORED', 'PROV_SERVER_PLUGIN', 'PROV_CLIENT_WIDGET', 'PROV_NONE'):
        assert name in langaccess.__all__, '%s is deprecated, not withdrawn' % name

    ev = [{'mechanism': 'inline_text', 'url': 'https://x.org/a', 'language': 'Spanish',
           'quote': '...'}]
    assert langaccess.provenance_of(ev[0]) == LA.authorship_of(ev[0])
    assert langaccess.provenance_summary(ev, '') == LA.authorship_summary(ev, '')
    assert 'authorship' in langaccess.provenance_of.__doc__

    r = LA.Result(url='https://x.org/', authorship=LA.AUTHOR_SERVER_PLUGIN)
    assert r.provenance == r.authorship == LA.AUTHOR_SERVER_PLUGIN
    e = LA.Evidence('inline_text', 'https://x.org/', language='Spanish',
                    authorship=LA.AUTHOR_CLIENT_WIDGET)
    assert e.provenance == e.authorship == LA.AUTHOR_CLIENT_WIDGET
    # the written record has only the new name
    assert 'authorship' in r.to_dict() and 'provenance' not in r.to_dict()


# ---------------------------------------------------------------- which bytes did the judging
#
# A re-judged Result records both the capturing build and the judging build, so a figure computed
# from it can name the code that applied the rules.


def test_a_re_judged_result_names_both_the_build_that_captured_it_and_the_one_that_judged_it(
        tmp_path, monkeypatch):
    """Capture version and time, judging version and time."""
    path = tmp_path / 'run.jsonl'
    monkeypatch.setattr(LA, '_tool_version', lambda: '0.0.1-capture')
    monkeypatch.setattr(LA, '_utc_now', lambda: '2020-01-01T00:00:00Z')
    live = _audit_and_store(_SITE, path)
    assert live.tool_version == live.judged_version == '0.0.1-capture', (
        'a live audit captures and judges in one act, so the two versions agree there')
    assert live.audited_at == live.judged_at == '2020-01-01T00:00:00Z'

    monkeypatch.setattr(LA, '_tool_version', lambda: '9.9.9-rejudge')
    monkeypatch.setattr(LA, '_utc_now', lambda: '2026-08-05T12:00:00Z')
    again = LA.rejudge(str(path), 'https://x.org/')
    assert again.tool_version == '0.0.1-capture', 'the capture keeps its own version'
    assert again.audited_at == '2020-01-01T00:00:00Z', 'and its own clock'
    assert again.judged_version == '9.9.9-rejudge', 'the judging build is the one running now'
    assert again.judged_at == '2026-08-05T12:00:00Z'
    # the pair that tells a re-judged row from a live one
    assert (again.tool_version == again.judged_version) is False
    assert (live.tool_version == live.judged_version) is True
    assert LA.rejudge(again.to_dict(with_pages=True)).judged_version == '9.9.9-rejudge'


def test_a_capture_with_no_pages_still_names_the_build_that_judged_it(monkeypatch):
    """The early return for a record with no pages also sets the judging build."""
    rec = {'url': 'https://x.org/', 'classification': 'unreachable', 'pages': {},
           'tool_version': '0.0.1-capture', 'audited_at': '2020-01-01T00:00:00Z'}
    monkeypatch.setattr(LA, '_tool_version', lambda: '9.9.9-rejudge')
    r = LA.rejudge(rec)
    assert r.unreproducible == [LA.REJUDGE_NO_PAGES]
    assert r.tool_version == '0.0.1-capture' and r.judged_version == '9.9.9-rejudge'
    assert r.judged_at


def test_a_live_audit_names_the_bytes_that_took_the_reading(tmp_path):
    """`tool_build` is the sha256 of `core.py`, so two builds under one version label differ."""
    path = tmp_path / 'run.jsonl'
    live = _audit_and_store(_SITE, path)
    assert re.fullmatch(r'[0-9a-f]{12}', live.tool_build), live.tool_build
    assert live.tool_build == live.judged_build == LA.build_id(), (
        'a live audit captures and judges in one act, so the two builds agree there')
    with open(LA.__file__, 'rb') as fh:
        assert live.tool_build == hashlib.sha256(
            fh.read().replace(b'\r\n', b'\n')).hexdigest()[:12]


def test_the_build_does_not_depend_on_line_endings(tmp_path, monkeypatch):
    """The same source with CRLF and with LF line endings has one build id."""
    with open(LA.__file__, 'rb') as fh:
        lf = fh.read().replace(b'\r\n', b'\n')
    ids = []
    for name, data in (('lf.py', lf), ('crlf.py', lf.replace(b'\n', b'\r\n'))):
        f = tmp_path / name
        f.write_bytes(data)
        monkeypatch.setattr(LA, '__file__', str(f))
        monkeypatch.delattr(LA.build_id, '_cached', raising=False)
        ids.append(LA.build_id())
    monkeypatch.delattr(LA.build_id, '_cached', raising=False)
    assert ids[0] == ids[1] == hashlib.sha256(lf).hexdigest()[:12]


def test_the_build_is_computed_once(monkeypatch):
    """The file is read on the first call and cached on the function. It is not a module constant,
    so it does not change the constant freeze."""
    assert LA.build_id() == LA.build_id()
    monkeypatch.setattr(LA, 'open', _refuses_to_open, raising=False)
    assert re.fullmatch(r'[0-9a-f]{12}', LA.build_id()), 'the cached answer survives'


def _refuses_to_open(*a, **k):
    raise AssertionError('build_id read the file a second time')


def test_a_re_judged_result_names_the_capturing_build_and_the_judging_build(tmp_path, monkeypatch):
    """Builds behave as versions do, and still differ on a working tree where the version label
    does not change."""
    path = tmp_path / 'run.jsonl'
    monkeypatch.setattr(LA, 'build_id', lambda: 'aaaaaaaaaaaa')
    live = _audit_and_store(_SITE, path)
    assert live.tool_build == live.judged_build == 'aaaaaaaaaaaa'

    monkeypatch.setattr(LA, 'build_id', lambda: 'bbbbbbbbbbbb')
    again = LA.rejudge(str(path), 'https://x.org/')
    assert again.tool_build == 'aaaaaaaaaaaa', 'the capture keeps the build that fetched the bytes'
    assert again.judged_build == 'bbbbbbbbbbbb', 'and the judging build is the one running now'
    assert (again.tool_build == again.judged_build) is False
    assert LA.rejudge(again.to_dict(with_pages=True)).tool_build == 'aaaaaaaaaaaa'


def test_the_stored_record_carries_both_builds_and_an_old_record_carries_neither(monkeypatch):
    """A record without `tool_build` re-judges to `''` beside a filled `judged_build`."""
    path_rec = {'url': 'https://x.org/', 'classification': 'unreachable', 'pages': {},
                'tool_version': '0.1.0', 'audited_at': '2020-01-01T00:00:00Z'}
    monkeypatch.setattr(LA, 'build_id', lambda: 'cccccccccccc')
    r = LA.rejudge(path_rec)
    assert r.tool_build == '' and r.judged_build == 'cccccccccccc'

    d = r.to_dict()
    assert d['tool_build'] == '' and d['judged_build'] == 'cccccccccccc'
    assert LA.rejudge(dict(d, pages={})).tool_build == ''


def test_a_re_judge_under_a_different_build_is_recorded_and_never_refused(tmp_path, monkeypatch):
    """Judging a capture under other code is what `rejudge` is for, so the difference is recorded
    on the row and never refused.

    `_store_result` writes no crawl settings, so captures under different settings cannot be told
    apart. The second half fails once settings are stored, and someone then has to decide what a
    re-judge does with them.
    """
    path = tmp_path / 'run.jsonl'
    monkeypatch.setattr(LA, '_tool_version', lambda: '0.0.1-capture')
    _audit_and_store(_SITE, path)
    monkeypatch.setattr(LA, '_tool_version', lambda: '9.9.9-rejudge')
    r = LA.rejudge(str(path), 'https://x.org/')
    assert r.classification == 'true_multilingual'
    assert r.judged_version != r.tool_version

    stored = json.loads(open(str(path), encoding='utf-8').readline())
    settings = [k for k in stored
                if k in ('max_pages', 'deep', 'escalate', 'respect_robots', 'settings')]
    assert settings == [], (
        'the store now records %s, so a re-judge can compare the capture it was taken under with '
        'the one it is being judged under, and this package has to decide whether that is a '
        'refusal, a note on the Result, or nothing' % settings)
