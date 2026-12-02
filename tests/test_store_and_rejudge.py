# -*- coding: utf-8 -*-
"""The store, resuming and re-judging.

A resume of a run killed mid-write, a re-judge asked for a redirected site or a site written twice,
a re-judge of an empty store, a store path that cannot be written, and the parity of `rejudge` with
the live audit on the sector, on notes it computes again, and on a Google proxy click.
"""
import gzip
import json
import os
import subprocess
import sys

from langaccess import core as LA
from langaccess import cli

BODY = '<p>' + 'Welcome to our community resource center for immigrant families. ' * 15 + '</p>'


def _rec(url='https://example.org/', requested='example.org', note='', **kw):
    d = {'url': url, 'requested_url': requested, 'machine_translation': '', 'pages_read': 1,
         'evidence': [], 'note': note, 'pages': {url: '<html><body>' + BODY + '</body></html>'}}
    d.update(kw)
    return d


def test_a_resume_reads_a_store_cut_mid_write(tmp_path):
    path = tmp_path / 'run.jsonl.gz'
    with gzip.open(path, 'wt', encoding='utf-8') as fh:
        for u in ('a.org', 'b.org'):
            fh.write(json.dumps({'url': 'https://' + u + '/', 'requested_url': u}) + '\n')
    whole = path.read_bytes()
    path.write_bytes(whole + gzip.compress(b'{"url": "https://c.org/", "requested')[:-12])
    seen, lines, _old = cli._addresses_already_done(str(path))
    assert {'a.org', 'b.org'} <= seen
    assert cli._builds_already_done(str(path))


def test_a_resume_skips_a_line_that_is_not_a_record(tmp_path):
    path = tmp_path / 'run.jsonl'
    path.write_text('null\n[1, 2]\n' + json.dumps({'requested_url': 'a.org'}) + '\n', encoding='utf-8')
    seen, lines, _old = cli._addresses_already_done(str(path))
    assert seen == {'a.org'} and lines == 3


def test_a_redirected_site_is_found_by_the_address_it_was_given_as(tmp_path):
    path = tmp_path / 'store.jsonl'
    path.write_text(json.dumps(_rec(url='https://www.example.org/home', requested='example.org')) + '\n',
                    encoding='utf-8')
    assert len(LA.rejudge_store(str(path), ['example.org'])) == 1
    assert len(LA.rejudge_store(str(path), ['https://www.example.org/home'])) == 1


def test_a_site_written_twice_is_judged_once_on_its_last_row(tmp_path):
    path = tmp_path / 'store.jsonl'
    first, last = _rec(note='first'), _rec(note='last')
    path.write_text(json.dumps(first) + '\n' + json.dumps(last) + '\n', encoding='utf-8')
    got = LA.rejudge_store(str(path))
    assert len(got) == 1 and got[0].note == 'last'


def _cli(*args, cwd):
    # the package under test, not whichever copy is installed
    src = os.path.dirname(os.path.dirname(os.path.abspath(LA.__file__)))
    env = dict(os.environ, PYTHONPATH=src + os.pathsep + os.environ.get('PYTHONPATH', ''))
    return subprocess.run([sys.executable, '-m', 'langaccess', *args], cwd=cwd, capture_output=True,
                          text=True, encoding='utf-8', timeout=120, env=env)


def test_a_rejudge_of_nothing_is_not_a_success(tmp_path):
    (tmp_path / 'empty.jsonl').write_text('', encoding='utf-8')
    assert _cli('--rejudge', 'empty.jsonl', cwd=tmp_path).returncode == cli.EXIT_NOTHING


def test_a_store_in_a_missing_folder_is_a_store_failure(tmp_path):
    got = _cli('--store', 'missing_dir/run.jsonl', 'https://example.org', cwd=tmp_path)
    assert got.returncode == cli.EXIT_STORE_FAILED
    assert 'No site was opened' in got.stderr


def test_rejudge_keeps_the_sector():
    assert LA.rejudge(_rec(sector='government')).sector == 'government'


def test_rejudge_computes_its_own_notes_again():
    stale = 'crawl cut short by the time budget after 1 pages; ' + LA.INJECTED_NOTE
    r = LA.rejudge(_rec(note=stale))
    assert LA.INJECTED_NOTE not in r.note
    assert 'crawl cut short' in r.note


def test_a_google_proxy_click_survives_a_rejudge():
    r = LA.rejudge(_rec(note=LA.GOOGLE_PROXY_NOTE, machine_translation='Google Translate'))
    assert r.machine_translation == 'Google Translate'
    assert LA.rejudge(_rec()).machine_translation == ''
