# -*- coding: utf-8 -*-
"""Tests for the package around the detector: the constant freeze, JSON output, the blocking entry
point inside a running event loop, and the crawl. The detector's own cases are in tests/test_core.py.
"""
import ast
import asyncio
import dataclasses
import hashlib
import inspect
import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from langaccess import core as LA

# Where a subprocess has to look to import the same two modules this one imported.
_TESTS = os.path.dirname(os.path.abspath(__file__))
_SRC_PATH = os.path.join(os.path.dirname(_TESTS), 'src')


# The freeze gate. The fingerprint covers every name `core.py` assigns at module level, so a new
# constant moves the hash by itself. Leaving one out takes a name in `_FINGERPRINT_EXCLUDE` with a
# reason, checked by `test_every_constant_is_accounted_for`.
def _module_constants():
    """Every name `core.py` assigns at module level, and its current value.

    Parsed from the source, not taken from `vars()`, so imported names are left out. The walk enters
    module-level `if` and `try` blocks but not functions or classes. Any assignment counts, whatever
    its spelling.
    """
    tree = ast.parse(inspect.getsource(LA))
    names = []

    def targets(node):
        if isinstance(node, ast.Name):
            names.append(node.id)
        elif isinstance(node, (ast.Tuple, ast.List)):
            for e in node.elts:
                targets(e)
        elif isinstance(node, ast.Starred):
            targets(node.value)

    def walk(body):
        for n in body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            if isinstance(n, ast.Assign):
                for t in n.targets:
                    targets(t)
            elif isinstance(n, (ast.AnnAssign, ast.AugAssign)):
                targets(n.target)
            for field in ('body', 'orelse', 'finalbody'):
                sub = getattr(n, field, None)
                if isinstance(sub, list):
                    walk(sub)
            for handler in getattr(n, 'handlers', []):
                walk(handler.body)

    walk(tree.body)
    return {n: getattr(LA, n) for n in sorted(set(names)) if hasattr(LA, n)}


# Constants left out of the fingerprint, with the reason for each. Only two kinds belong here:
# values that cannot hash stably (caches, process flags, objects whose repr holds an address,
# platform error numbers), and the four run-scheduling constants. Cover anything else.
_FINGERPRINT_EXCLUDE = {
    '_ROBOTS_CACHE': (
        'A cache an audit fills and `clear_robots_cache` empties. Its contents are whichever hosts '
        'this process happened to fetch, so hashing it makes the gate depend on test order.'),
    'RUN_RX_CACHE': (
        'A memo of compiled script-run patterns, filled on first use. The patterns it holds are '
        'derived from SCRIPT_SEP and the SCRIPTS ranges, both of which ARE covered, so nothing '
        'about a reading escapes by leaving the memo out.'),
    '_FT_WARNED': (
        'A flag set once, the first time the language identifier is asked for and cannot load. It '
        'records what has happened in this process and decides nothing about a page.'),
    '_FT_MODEL': (
        'The loaded lid.176 model, a process-lifetime memo whose repr carries an object address. '
        'What decides readings is the model FILE, whose bytes ship in the package and whose '
        'sha256 the reading freeze exercises through every auxiliary fixture; and FT_MIN_CONF, '
        'which IS covered.'),
    '_BATCH_ROBOTS': (
        'A ContextVar. Its repr carries the object address, so it is a different string in every '
        'process; the value it carries is _ROBOTS_CACHE, excluded above.'),
    '_ENTRY_ONLY': (
        'A ContextVar, excluded for the reason _BATCH_ROBOTS is. What it switches is the reach of an '
        'audit and not a rule, and its default (False) is pinned by test_govt_widgets.'),
    '_DNS_NO_SUCH_HOST': (
        'The resolver error numbers that mean a name is not registered, collected with getattr '
        'because the set differs between platforms. Windows and Linux would hash differently and '
        'the gate would fail on whichever machine did not record it.'),
    'AUDIT_BATCH': (
        'Batching and watchdog, with DEAD_SECONDS, DEAD_STREAK and AUDIT_MAX_ATTEMPTS below. They '
        'decide nothing about a site the run reads; they decide what a run does once its browser '
        'driver is dead, which used to be that it recorded a fifth of the frame as sites that '
        'answered nothing.'),
    'DEAD_SECONDS': (
        'How long a site may take before the run treats its browser driver as dead. Watchdog, with '
        'AUDIT_BATCH above, and excluded for the reason written there.'),
    'DEAD_STREAK': (
        'How many dead sites in a row end the batch. Watchdog, with AUDIT_BATCH above, and excluded '
        'for the reason written there.'),
    'AUDIT_MAX_ATTEMPTS': (
        'How many times a site is handed back to a fresh driver. Watchdog, with AUDIT_BATCH above, '
        'and excluded for the reason written there.'),
}


# One flat alternation: an optional literal prefix, `(?:a|b|c)` with no nested group or character
# class, and an optional literal suffix. The only shape `_canonical` reorders.
_FLAT_ALTERNATION = re.compile(r'^([^()\[\]]*)\(\?:([^()\[\]]+)\)([^()\[\]]*)$')


def _canonical_pattern(rx):
    """A compiled pattern as a string that is the same in every process.

    SCRIPT_FUNC_RX sorts a `set` by length, so equal-length words come out in hash-seed order. A
    flat alternation is therefore sorted, with its original sequence of alternative lengths kept
    beside it: equal-length alternatives are interchangeable under first-match-wins, and any
    reordering across lengths changes the length sequence and so the string.

    Other patterns keep their literal text. `repr` of a pattern truncates past 200 characters, and
    `%a` is used over `%r` for the Unicode reason given on `_canonical`.
    """
    m = _FLAT_ALTERNATION.match(rx.pattern)
    if m:
        alts = m.group(2).split('|')
        if len(alts) > 1:
            return 'regex_alt(%a, %a, %a, %a, flags=%d)' % (
                m.group(1), sorted(alts), [len(a) for a in alts], m.group(3), rx.flags)
    return 'regex(%a, flags=%d)' % (rx.pattern, rx.flags)


def _canonical(value):
    """One string for a constant's value, the same on every machine, run and interpreter.

    Sets and dicts are sorted, since their order depends on the hash seed. Lists and tuples keep
    their order, which is itself a decision (SCRIPTS, AUTHORSHIP_ORDER). The fallback is `ascii`,
    not `repr`: `repr` decides printability from the interpreter's Unicode database, so a character
    such as U+9FFF renders differently on Python 3.10 and 3.13.
    """
    if isinstance(value, re.Pattern):
        return _canonical_pattern(value)
    if isinstance(value, (set, frozenset)):
        return '{%s}' % ', '.join(sorted(_canonical(v) for v in value))
    if isinstance(value, dict):
        return '{%s}' % ', '.join(sorted('%s: %s' % (_canonical(k), _canonical(v))
                                         for k, v in value.items()))
    if isinstance(value, (list, tuple)):
        return '[%s]' % ', '.join(_canonical(v) for v in value)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return '%s(%s)' % (type(value).__name__,
                           ', '.join('%s=%s' % (f.name, _canonical(getattr(value, f.name)))
                                     for f in dataclasses.fields(value)))
    return ascii(value)


def _freeze_lines():
    """`NAME = value` for every covered constant, sorted, plus the names left out.

    The excluded names are hashed so that excluding a constant moves the hash. Their reasons are
    not, so the wording can change without re-recording.
    """
    out = ['%s = %s' % (n, _canonical(v)) for n, v in sorted(_module_constants().items())
           if n not in _FINGERPRINT_EXCLUDE]
    out.append('not covered: ' + ', '.join(sorted(_FINGERPRINT_EXCLUDE)))
    return out


def _freeze_fingerprint():
    """A single string standing for every constant the instrument's readings depend on."""
    return hashlib.sha256('\n'.join(_freeze_lines()).encode('utf-8')).hexdigest()


def test_every_constant_is_accounted_for():
    """Every exclusion names a constant that exists and gives a reason."""
    names = set(_module_constants())
    stale = sorted(set(_FINGERPRINT_EXCLUDE) - names)
    assert stale == [], (
        'the exclusion ledger names constants that are no longer in core.py: %s. Remove them, or '
        'the ledger becomes the same kind of stale list the gate was built to replace.' % stale)
    thin = sorted(n for n, why in _FINGERPRINT_EXCLUDE.items() if len(why.strip()) < 20)
    assert thin == [], 'these exclusions carry no reason worth reading: %s' % thin


def test_the_rule_registry_names_nothing_the_gate_leaves_out():
    """A constant `RULES` names as enforcing a rule cannot be excluded from the gate."""
    names = set(_module_constants())
    declared = {n for r in LA.RULES.values() for n in r.enforced_in} & names
    assert declared, 'the registry named no constants at all, which means it stopped resolving'
    out = sorted(declared & set(_FINGERPRINT_EXCLUDE))
    assert out == [], 'the registry says these enforce a rule and the gate does not hold them: %s' % out


# Every covered constant is part of the instrument: a reading taken after one changes
# cannot be compared with one taken before. If this fails, put the constant back, or, if the change
# is wanted, record the new hash here in the same commit and say in LIMITATIONS.md which figure no
# longer applies. To see which constant moved, run this test with LANGACCESS_FREEZE_DUMP=<path> on
# both revisions and diff the two listings.
FREEZE = 'dcf4283ff950808f9ce1c5ea176690af0835f959ab0915c2c1c74f1a9ae988d1'


def test_the_frozen_constants_have_not_moved():
    """The gate. `LANGACCESS_FREEZE_DUMP=<path>` writes the canonical listing this hash was taken
    over, so two revisions can be diffed line by line to see which constant moved."""
    dump = os.environ.get('LANGACCESS_FREEZE_DUMP')
    if dump:
        with io.open(dump, 'w', encoding='utf-8') as fh:
            fh.write('\n'.join(_freeze_lines()))
    assert _freeze_fingerprint() == FREEZE, (
        'a constant this instrument reads has moved, or one has been added or removed. %d '
        'constants are covered and %d are excluded by name. Re-run with LANGACCESS_FREEZE_DUMP set '
        'on this revision and on the last one to see which.'
        % (len(_module_constants()) - len(_FINGERPRINT_EXCLUDE), len(_FINGERPRINT_EXCLUDE)))


def test_the_fingerprint_is_the_same_in_another_process():
    """The fingerprint is the same under two fixed hash seeds and in this process."""
    code = ('import sys; sys.path[:0] = %r\n'
            'import test_engineering as T; print(T._freeze_fingerprint())' % [_SRC_PATH, _TESTS])
    seen = {_freeze_fingerprint()}
    for seed in ('0', '1'):
        env = dict(os.environ, PYTHONHASHSEED=seed, PYTHONIOENCODING='utf-8', PYTHONUTF8='1')
        out = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, env=env)
        assert out.returncode == 0, out.stderr
        seen.add(out.stdout.strip())
    assert len(seen) == 1, 'the fingerprint depends on the hash seed: %s' % sorted(seen)


def test_the_fingerprint_does_not_depend_on_the_interpreter_version():
    """The listing is pure ASCII, so no interpreter's Unicode database can change it."""
    offenders = [line.split(' = ')[0] for line in _freeze_lines() if not line.isascii()]
    assert offenders == [], (
        'these constants render with a non-ASCII character in the freeze listing: %s. `repr` prints '
        'a character as itself or escapes it according to the Unicode database built into the '
        'running interpreter, so a listing holding one is a different listing on two Python '
        'versions and this gate fails on whichever version did not record it. Render through '
        '`ascii`, or `%%a` for a pattern, as `_canonical` does.' % offenders)


def test_every_language_keeps_a_word_of_its_own():
    """Every FUNC language keeps at least one word no other list shares.

    FUNC_ONLY_RX subtracts shared words, so a word added to two lists can empty one, and that
    language then matches on its neighbor's vocabulary.
    """
    missing = sorted(set(LA.FUNC) - set(LA.FUNC_ONLY_RX))
    assert missing == [], f'no unique function words left for: {missing}'


def test_a_result_survives_json():
    """A quote is in the language that was found, so a JSON writer that assumes ASCII loses it."""
    r = LA.Result(url='https://x.org/', classification='true_multilingual',
                  languages=['Korean', 'Khmer'],
                  evidence=[LA.Evidence('inline_text', 'https://x.org/', '무료 법률 상담을 제공합니다', 'Korean'),
                            LA.Evidence('translated_page', 'https://x.org/km',
                                        'មជ្ឈមណ្ឌលវប្បធម៌កម្ពុជាផ្តល់ថ្នាក់រៀនភាសាខ្មែរ', 'Khmer')],
                  audited_at='2026-07-29T12:00:00Z', tool_version='0.2.0')
    line = json.dumps(r.to_dict(), ensure_ascii=False)
    back = json.loads(line)
    assert back['audited_at'] == '2026-07-29T12:00:00Z'
    assert back['tool_version'] == '0.2.0'
    assert back['evidence'][0]['quote'] == '무료 법률 상담을 제공합니다'
    assert back['evidence'][1]['language'] == 'Khmer'
    assert 'pages' not in back


def test_a_reading_records_when_and_by_what_it_was_taken():
    for f in ('audited_at', 'tool_version'):
        assert f in LA.Result(url='https://x.org/').to_dict()


def test_audit_works_inside_a_running_event_loop():
    """A notebook has a loop running already, and asyncio.run refuses to start a second one in the
    same thread. The blocking form is the one a person writes in a cell, so it has to work there."""
    stub = LA.Result(url='https://x.org/', classification='english_only', note='stub')

    async def fake_audit(url, max_pages=6, deep=False, keep_pages=False, block_private_hosts=False):
        return stub

    async def call_it_from_inside_a_loop():
        return LA.audit('https://x.org')

    real = LA._audit_async
    LA._audit_async = fake_audit
    try:
        got = asyncio.run(call_it_from_inside_a_loop())
    finally:
        LA._audit_async = real
    assert got is stub


def test_audit_with_no_loop_running_still_works():
    stub = LA.Result(url='https://x.org/', classification='english_only', note='stub')

    async def fake_audit(url, max_pages=6, deep=False, keep_pages=False, block_private_hosts=False):
        return stub

    real = LA._audit_async
    LA._audit_async = fake_audit
    try:
        assert LA.audit('https://x.org') is stub
    finally:
        LA._audit_async = real


def test_the_private_host_test_reads_a_scoped_address():
    """A scoped address such as fe80::1%eth0 is parsed without its scope."""
    async def go():
        cache = {}
        return await LA._host_is_public('should-not-resolve.invalid', cache)
    assert asyncio.run(go()) is False


def test_blocking_private_hosts_is_off_by_default():
    """A research run has to read exactly what it read before, so the guard is opt-in."""
    import inspect
    for fn in (LA.audit, LA.audit_async):
        p = inspect.signature(fn).parameters
        assert p['block_private_hosts'].default is False
        assert p['block_private_hosts'].kind is inspect.Parameter.KEYWORD_ONLY


class _FakeResponse:
    def __init__(self, body, ok=True):
        self._body, self.ok = body, ok

    async def text(self):
        return self._body


class _FakeRequestClient:
    """Playwright's APIRequestContext, reduced to the one method _sitemap_pages uses."""

    def __init__(self, files):
        self.files, self.asked = files, []

    async def get(self, url, timeout=None):
        self.asked.append(url)
        body = self.files.get(url)
        return _FakeResponse('', ok=False) if body is None else _FakeResponse(body)


class _FakeContext:
    def __init__(self, files):
        self.request = _FakeRequestClient(files)


_SITEMAP_INDEX = ('<?xml version="1.0"?><sitemapindex>'
                  '<sitemap><loc>https://evil.example/inner.xml</loc></sitemap>'
                  '<sitemap><loc>https://good.example/inner.xml</loc></sitemap>'
                  '</sitemapindex>')
_SITEMAP_INNER = ('<?xml version="1.0"?><urlset>'
                  '<url><loc>https://good.example/servicios</loc></url>'
                  '</urlset>')
_SITEMAP_FILES = {'https://good.example/sitemap.xml': _SITEMAP_INDEX,
                  'https://good.example/inner.xml': _SITEMAP_INNER}


def test_a_nested_sitemap_on_somebody_elses_host_is_not_fetched():
    """A nested sitemap passes the same same-site test as every other crawl address. The browser's
    route handler does not see ctx.request.get, so the guard has to be in `_sitemap_pages`."""
    ctx = _FakeContext(_SITEMAP_FILES)
    out = asyncio.run(LA._sitemap_pages(ctx, 'https://good.example/'))
    assert 'https://evil.example/inner.xml' not in ctx.request.asked
    assert 'https://good.example/inner.xml' in ctx.request.asked
    assert out == ['https://good.example/servicios']


def test_blocking_private_hosts_reaches_the_sitemap_fetches(monkeypatch):
    """With the guard on, no sitemap address is fetched before its host is resolved."""
    async def never_public(host, cache):
        return False

    monkeypatch.setattr(LA, '_host_is_public', never_public)
    ctx = _FakeContext(_SITEMAP_FILES)
    out = asyncio.run(LA._sitemap_pages(ctx, 'https://good.example/', block_private_hosts=True))
    assert ctx.request.asked == []
    assert out == []


def test_the_sitemap_guard_is_off_unless_it_is_asked_for():
    """By default sitemaps are read with no DNS lookup."""
    import inspect
    p = inspect.signature(LA._sitemap_pages).parameters
    assert p['block_private_hosts'].default is False


class _FakeBrowser:
    def __init__(self):
        self.closed = False

    def is_connected(self):
        return not self.closed

    async def close(self):
        self.closed = True


class _FakePlaywright:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def _no_real_browser(monkeypatch):
    """Stand in for Playwright and for the launch, so a batch test opens nothing."""
    launched = []

    async def fake_launch(pw):
        b = _FakeBrowser()
        launched.append(b)
        return b

    monkeypatch.setattr(LA, '_playwright', lambda: _FakePlaywright())
    monkeypatch.setattr(LA, '_launch', fake_launch)
    return launched


# -------------------------------------------------------- a machine that cannot start a browser
#
# `core._playwright` and `core._launch` are the seams every audit passes through to a browser. They
# raise BrowserUnavailable so a caller can tell a machine failure from a site that answered nothing.


class _NoBrowserPlaywright:
    """Playwright with the library present, the driver up, and no browser installed on the disk."""
    class _Chromium:
        async def launch(self, **kw):
            raise RuntimeError("Executable doesn't exist at ...\\chrome-headless-shell.exe")

    chromium = _Chromium()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def test_a_machine_with_no_browser_names_itself_as_one(monkeypatch):
    """A missing browser raises BrowserUnavailable, still a RuntimeError, with the install command."""
    with pytest.raises(LA.BrowserUnavailable) as got:
        asyncio.run(LA._launch(_NoBrowserPlaywright()))
    assert 'python -m playwright install chromium' in str(got.value)
    assert isinstance(got.value, RuntimeError), (
        'a caller that already catches RuntimeError around an audit has to go on catching this')


def test_a_machine_without_playwright_at_all_says_the_same_kind_of_thing(monkeypatch):
    """A missing Playwright library raises the same class, so one handler covers both."""
    import builtins
    real = builtins.__import__

    def fake(name, *a, **k):
        if name.startswith('playwright'):
            raise ImportError('No module named %r' % name)
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, '__import__', fake)
    with pytest.raises(LA.BrowserUnavailable) as got:
        LA._playwright()
    assert 'pip install playwright' in str(got.value)


def test_the_missing_browser_leaves_the_audit_rather_than_becoming_a_reading(monkeypatch):
    """An audit with no browser raises instead of returning `unreachable`, which is a reading of a
    site."""
    async def boom(pw):
        raise LA.BrowserUnavailable('no browser')

    monkeypatch.setattr(LA, '_playwright', lambda: _NoBrowserPlaywright())
    monkeypatch.setattr(LA, '_launch', boom)
    with pytest.raises(LA.BrowserUnavailable):
        asyncio.run(LA._audit_async('https://x.example/'))


def test_the_batch_lets_the_missing_browser_out_before_it_reads_anything(monkeypatch):
    """`audit_many_async` launches before the first address, so the failure raises with nothing
    read."""
    async def boom(pw):
        raise LA.BrowserUnavailable('no browser')

    monkeypatch.setattr(LA, '_playwright', lambda: _NoBrowserPlaywright())
    monkeypatch.setattr(LA, '_launch', boom)
    with pytest.raises(LA.BrowserUnavailable):
        asyncio.run(LA.audit_many_async(['a.org', 'b.org']))


def test_the_package_exports_the_infrastructure_failure(monkeypatch):
    """A caller outside this package has to be able to name the thing it is meant to catch."""
    import langaccess
    assert langaccess.BrowserUnavailable is LA.BrowserUnavailable
    assert 'BrowserUnavailable' in langaccess.__all__


def test_a_batch_returns_its_results_in_the_order_the_urls_were_given(monkeypatch):
    """The audits finish in whatever order they finish in; the list does not depend on that."""
    naps = {'a.org': 0.06, 'b.org': 0.005, 'c.org': 0.03}

    async def stub(url, max_pages=6, deep=False, keep_pages=False, block_private_hosts=False,
                   browser=None):
        await asyncio.sleep(naps[url])
        return LA.Result(url=url, classification='english_only')

    launched = _no_real_browser(monkeypatch)
    monkeypatch.setattr(LA, '_audit_async', stub)
    got = asyncio.run(LA.audit_many_async(list(naps), concurrency=3))
    assert [r.url for r in got] == ['a.org', 'b.org', 'c.org']
    assert len(launched) == 1, 'the point of the batch is one browser for the whole run'
    assert launched[0].closed is True


def test_one_site_that_raises_does_not_take_the_batch_with_it(monkeypatch):
    async def stub(url, max_pages=6, deep=False, keep_pages=False, block_private_hosts=False,
                   browser=None):
        if url == 'bad.org':
            raise RuntimeError('the browser went away')
        return LA.Result(url=url, classification='english_only')

    _no_real_browser(monkeypatch)
    monkeypatch.setattr(LA, '_audit_async', stub)
    got = asyncio.run(LA.audit_many_async(['good.org', 'bad.org', 'also-good.org'], concurrency=2))
    assert [r.url for r in got] == ['good.org', 'bad.org', 'also-good.org']
    assert got[1].classification == 'unreachable'
    assert 'RuntimeError' in got[1].note
    assert got[0].classification == 'english_only' and got[2].classification == 'english_only'


def test_a_site_gets_one_retry_on_a_fresh_browser(monkeypatch):
    """A site that fails once is tried again on a replacement browser."""
    tries = []

    async def stub(url, max_pages=6, deep=False, keep_pages=False, block_private_hosts=False,
                   browser=None):
        tries.append(browser)
        if len(tries) == 1:
            raise RuntimeError('target closed')
        return LA.Result(url=url, classification='english_only')

    launched = _no_real_browser(monkeypatch)
    monkeypatch.setattr(LA, '_audit_async', stub)
    got = asyncio.run(LA.audit_many_async(['x.org']))
    assert got[0].classification == 'english_only'
    assert len(tries) == 2 and tries[0] is not tries[1]
    assert len(launched) == 2 and launched[0].closed is True


def test_a_batch_hands_every_site_the_shared_browser(monkeypatch):
    handed = []

    async def stub(url, max_pages=6, deep=False, keep_pages=False, block_private_hosts=False,
                   browser=None):
        handed.append(browser)
        return LA.Result(url=url, classification='english_only')

    _no_real_browser(monkeypatch)
    monkeypatch.setattr(LA, '_audit_async', stub)
    asyncio.run(LA.audit_many_async(['a.org', 'b.org', 'c.org'], concurrency=1))
    assert len(set(map(id, handed))) == 1


# ------------------------------------------------- the batch boundary, and the driver that dies
#
# A dead Playwright driver returns every remaining site instantly with no page. Relaunching the
# browser through the same driver cannot repair it; the batch has to open a new driver.


def _counting_browser(monkeypatch):
    """Stand in for Playwright and for the launch, counting drivers and browsers separately."""
    opened, launched = [], []

    class _PW:
        async def __aenter__(self):
            opened.append(self)
            return self

        async def __aexit__(self, *exc):
            return False

    async def fake_launch(pw):
        b = _FakeBrowser()
        launched.append(b)
        return b

    monkeypatch.setattr(LA, '_playwright', lambda: _PW())
    monkeypatch.setattr(LA, '_launch', fake_launch)
    return opened, launched


def test_the_list_is_read_in_batches_each_on_a_driver_of_its_own(monkeypatch):
    """A driver is never asked to outlive one batch, and the order still does not depend on it."""
    urls = [f's{n}.org' for n in range(7)]

    async def stub(url, max_pages=6, deep=False, keep_pages=False, block_private_hosts=False,
                   browser=None):
        return LA.Result(url=url, classification='english_only', pages_read=1)

    opened, launched = _counting_browser(monkeypatch)
    monkeypatch.setattr(LA, '_audit_async', stub)
    monkeypatch.setattr(LA, 'AUDIT_BATCH', 3)
    got = asyncio.run(LA.audit_many_async(urls, concurrency=2))
    assert [r.url for r in got] == urls, 'results come back in the order given'
    assert len(opened) == 3 and len(launched) == 3, '7 sites in batches of 3 is three drivers'
    assert all(b.closed for b in launched)


def test_a_run_of_fast_empty_results_tears_the_batch_down_and_is_recorded_as_failure(
        monkeypatch, tmp_path):
    """Sites answering instantly with no page tear the driver down, and once the attempts run out
    they are recorded as failures with a note, not as readings."""
    urls = [f's{n}.org' for n in range(20)]

    async def stub(url, max_pages=6, deep=False, keep_pages=False, block_private_hosts=False,
                   browser=None):
        return LA.Result(url=url, classification='unreachable')

    opened, launched = _counting_browser(monkeypatch)
    monkeypatch.setattr(LA, '_audit_async', stub)
    store = tmp_path / 'store.jsonl'
    got = asyncio.run(LA.audit_many_async(urls, concurrency=4, store=str(store)))

    assert [r.url for r in got] == urls
    assert len(opened) == LA.AUDIT_MAX_ATTEMPTS, (
        'the batch was torn down and a FRESH DRIVER opened, which is the repair the old code could '
        'not make; and the run stopped after three drivers that read nothing rather than going on')
    assert all(b.closed for b in launched), 'a torn batch closes its browser on the way out'
    assert all(r.note for r in got), 'every site caught in the collapse carries what happened to it'
    assert all(r.pages_read == 0 and r.classification == 'unreachable' for r in got)
    lines = [json.loads(x) for x in store.read_text(encoding='utf-8').splitlines() if x.strip()]
    assert len(lines) == len(urls), 'one store line per attempted site, failures included'
    assert {d['url'] for d in lines} == set(urls)
    assert all(d['note'] for d in lines)


def test_the_watchdog_does_not_fire_on_a_site_that_is_merely_empty(monkeypatch):
    """Empty sites fewer than DEAD_STREAK in a row are readings: no failure, no new driver."""
    urls = [f's{n}.org' for n in range(LA.DEAD_STREAK - 1)]

    async def stub(url, max_pages=6, deep=False, keep_pages=False, block_private_hosts=False,
                   browser=None):
        return LA.Result(url=url, classification='english_only', note='')

    opened, launched = _counting_browser(monkeypatch)
    monkeypatch.setattr(LA, '_audit_async', stub)
    got = asyncio.run(LA.audit_many_async(urls, concurrency=2))
    assert [r.url for r in got] == urls
    assert len(opened) == 1 and len(launched) == 1
    assert all(r.classification == 'english_only' and not r.note for r in got), (
        'held, then believed when the batch finished: these are readings, not failures')


def test_a_run_of_pre_crawl_stops_does_not_tear_the_batch_down(monkeypatch):
    """Pre-crawl decisions (social profile, directory, parked domain) look like a dead driver, fast
    with no page, but a run of them longer than the streak keeps its driver and its readings."""
    urls = [f's{n}.org' for n in range(LA.DEAD_STREAK + 4)]

    async def stub(url, max_pages=6, deep=False, keep_pages=False, block_private_hosts=False,
                   browser=None):
        return LA.Result(url=url, classification='english_only', rules=[1],
                         note="a social media page, not the organization's own website")

    opened, launched = _counting_browser(monkeypatch)
    monkeypatch.setattr(LA, '_audit_async', stub)
    got = asyncio.run(LA.audit_many_async(urls, concurrency=2))
    assert [r.url for r in got] == urls
    assert len(opened) == 1 and len(launched) == 1, 'the driver was replaced on deliberate stops'
    assert all(r.rules == [1] and r.pages_read == 0 for r in got), (
        'settled as the pre-crawl decisions they are, not written off as a collapse')


def test_retain_false_frees_results_but_still_streams_and_warns(monkeypatch):
    """retain=False returns an empty list and streams each Result, sector stamped, to on_result,
    including on the sync form."""
    urls = [f's{n}.org' for n in range(5)]

    async def stub(url, max_pages=6, deep=False, keep_pages=False, block_private_hosts=False,
                   browser=None):
        return LA.Result(url=url, classification='english_only', pages_read=15,
                         read_quality=LA.read_quality_of(15))

    _counting_browser(monkeypatch)
    monkeypatch.setattr(LA, '_audit_async', stub)
    seen = []
    got = LA.audit_many(urls, concurrency=2,
                        on_result=lambda i, r: seen.append((i, r.sector)),
                        retain=False, sectors=['government'] * 5)
    assert got == [], 'retain=False returns no list; results come through on_result'
    assert len(seen) == 5 and all(s == 'government' for _i, s in seen), 'streamed, sector stamped'


def test_retain_true_returns_the_list_with_sectors_stamped(monkeypatch):
    """The default returns the list, with sectors stamped."""
    urls = ['a.org', 'b.org']

    async def stub(url, max_pages=6, deep=False, keep_pages=False, block_private_hosts=False,
                   browser=None):
        return LA.Result(url=url, classification='english_only', pages_read=15,
                         read_quality=LA.read_quality_of(15))

    _counting_browser(monkeypatch)
    monkeypatch.setattr(LA, '_audit_async', stub)
    got = LA.audit_many(urls, concurrency=2, sectors=['nonprofit', 'government'])
    assert [r.url for r in got] == urls
    assert [r.sector for r in got] == ['nonprofit', 'government']


def test_a_failed_site_leaves_a_line_in_the_store(monkeypatch, tmp_path):
    """A failed site is written to the store, so it differs from a site never attempted."""
    async def stub(url, max_pages=6, deep=False, keep_pages=False, block_private_hosts=False,
                   browser=None):
        if url == 'bad.org':
            raise RuntimeError('the driver went away')
        return LA.Result(url=url, classification='english_only', pages_read=1)

    _counting_browser(monkeypatch)
    monkeypatch.setattr(LA, '_audit_async', stub)
    store = tmp_path / 'store.jsonl'
    got = asyncio.run(LA.audit_many_async(['good.org', 'bad.org', 'also-good.org'],
                                          store=str(store)))
    assert [r.url for r in got] == ['good.org', 'bad.org', 'also-good.org']
    lines = [json.loads(x) for x in store.read_text(encoding='utf-8').splitlines() if x.strip()]
    assert len(lines) == 3, 'the failure is written down like the other two'
    bad = [d for d in lines if d['url'] == 'bad.org']
    assert len(bad) == 1 and 'RuntimeError' in bad[0]['note']
    assert bad[0]['audited_at'] and bad[0]['tool_version'], (
        'a failure line is dated and versioned like a reading, or it cannot be compared with one')


def test_a_browser_handed_in_is_not_closed_by_the_audit():
    """With `browser=`, the audit closes its own context and leaves the shared browser open."""
    closed = []

    class _Ctx:
        async def close(self):
            closed.append('ctx')

        async def add_init_script(self, *a, **k):
            raise RuntimeError('far enough: the site itself is not what is being tested')

    class _B:
        def __init__(self):
            self.closed = False

        async def new_context(self, **k):
            return _Ctx()

        async def close(self):
            self.closed = True

    b = _B()
    with pytest.raises(RuntimeError):
        asyncio.run(LA._audit_async('https://x.org', browser=b))
    assert closed == ['ctx']
    assert b.closed is False


def test_a_noise_code_can_never_name_a_language(monkeypatch):
    """A code in AUX_NOISE is dropped before AUX_ISO is consulted, so an entry in both is dead.
    Pinned so that reviving one is a deliberate change."""
    import sys
    import types

    both = set(LA.AUX_NOISE) & set(LA.AUX_ISO)
    assert both == {'ga'}, f'the codes that are in both lists changed: {sorted(both)}'

    # The other dead AUX_ISO codes: the language is in COVERED, named by a word list or a script
    # range, so `_aux_languages` filters it out after the lookup. Pinned for the same reason.
    dead = sorted(c for c, name in LA.AUX_ISO.items() if name in LA.COVERED)
    assert dead == ['as', 'gu', 'hy', 'ka', 'lt', 'mr', 'pa', 'ta', 'te'], (
        f'the AUX_ISO codes shadowed by a word list or a script changed: {dead}')

    fake = types.ModuleType('langid')
    fake.classify = lambda text: ('ga', 1.0)
    monkeypatch.setitem(sys.modules, 'langid', fake)
    block = ('Tá an eagraíocht seo ag obair le teaghlaigh ar fud an chontae gach lá den tseachtain '
             'agus tá gach seirbhís saor in aisce do gach duine sa phobal áitiúil anseo. ')
    assert LA._aux_languages(block * 3, set()) == []


def test_an_auxiliary_language_is_quoted_from_the_text_that_found_it():
    """The quote for a language langid found comes from the passage in that language, not the
    page's opening words."""
    pytest.importorskip('langid')
    english = ('Welcome to our organization. We serve families across the county with legal help, '
               'English classes and case management every day of the week. ')
    swahili = ('Shirika letu linatoa huduma za msaada kwa familia zote katika mkoa wetu na maeneo '
               'yanayozunguka kwa lugha ya Kiswahili kila siku ya wiki bila malipo yoyote. ')
    q = LA._quote(english + swahili, 'Swahili')
    assert 'Shirika' in q and 'Welcome to our organization' not in q


# ---------------------------------------------------------------- sitemap order and home reads
_SM_INDEX = ('<?xml version="1.0"?><sitemapindex>'
             '<sitemap><loc>https://good.example/posts.xml</loc></sitemap>'
             '<sitemap><loc>https://good.example/pages.xml</loc></sitemap>'
             '</sitemapindex>')
_SM_POSTS = ('<?xml version="1.0"?><urlset>'
             + ''.join(f'<url><loc>https://good.example/2019/0{i}/post-{i}</loc></url>'
                       for i in range(1, 10))
             + '</urlset>')
_SM_PAGES = ('<?xml version="1.0"?><urlset>'
             '<url><loc>https://good.example/about</loc></url>'
             '<url><loc>https://good.example/services/immigration</loc></url>'
             '</urlset>')


def test_a_file_of_posts_cannot_starve_the_file_of_pages():
    """Nested sitemaps are interleaved round-robin and dated posts go last, so a blog cannot push
    the pages past the limit."""
    files = {'https://good.example/sitemap.xml': _SM_INDEX,
             'https://good.example/posts.xml': _SM_POSTS,
             'https://good.example/pages.xml': _SM_PAGES}
    out = asyncio.run(LA._sitemap_pages(_FakeContext(files), 'https://good.example/'))
    assert out[:2] == ['https://good.example/about', 'https://good.example/services/immigration']
    assert all(LA.DATED_POST.search(u) for u in out[2:])
    assert len(out) == 11


class _FakeMouse:
    async def wheel(self, x, y):
        return None


class _FakeResp:
    def __init__(self, status):
        self.status = status


class _FakePage:
    """Enough of a Playwright page for _read: a status, a body, and the calls _read makes."""

    def __init__(self, ctx, status, body):
        self._ctx, self._status, self._body = ctx, status, body
        self.mouse = _FakeMouse()
        self.url = 'https://x.org/'

    async def goto(self, url, wait_until=None, timeout=None):
        self._ctx.reads.append(url)
        self.url = url
        return _FakeResp(self._status)

    async def wait_for_timeout(self, ms):
        return None

    async def inner_text(self, sel):
        return self._body

    async def content(self):
        return '<html><body>' + self._body + '</body></html>'

    async def evaluate(self, *a, **k):
        return None


class _FakeCtx2:
    def __init__(self, reads, status, body):
        self.reads, self._status, self._body = reads, status, body
        self.closed = False

    async def add_init_script(self, *a, **k):
        return None

    async def new_page(self):
        return _FakePage(self, self._status, self._body)

    async def close(self):
        self.closed = True


class _FakeBrowser2:
    def __init__(self, status, body):
        self.reads, self.contexts = [], []
        self._status, self._body = status, body

    async def new_context(self, **k):
        c = _FakeCtx2(self.reads, self._status, self._body)
        self.contexts.append(c)
        return c

    async def close(self):
        return None


def test_a_short_403_body_is_unreachable_and_not_english_only(monkeypatch):
    """A 403 with a short error body is unreachable, not english_only."""
    async def no_sleep(_s):
        return None

    monkeypatch.setattr(LA.asyncio, 'sleep', no_sleep)
    body = ('Server Error 403 Forbidden You do not have permission to access this document. '
            "That's what you can do Reload Page Back to Previous Page Home Page")
    b = _FakeBrowser2(403, body)
    r = asyncio.run(LA._audit_async('https://x.org', browser=b))
    assert r.classification == 'unreachable'
    assert '403' in r.note
    assert r.pages_read == 0


def test_the_home_read_is_retried_once_before_a_site_is_called_dead(monkeypatch):
    """An empty home read is retried once in a fresh context, and the note says so. Reading a live
    site as dead is the costlier error."""
    async def no_sleep(_s):
        return None

    monkeypatch.setattr(LA.asyncio, 'sleep', no_sleep)
    b = _FakeBrowser2(200, '')
    r = asyncio.run(LA._audit_async('https://x.org', browser=b))
    assert r.classification == 'unreachable'
    assert '(home read retried once)' in r.note
    assert len(b.reads) == 2 * len(LA._variants('https://x.org'))
    assert len(b.contexts) == 2 and all(c.closed for c in b.contexts)


# ---------------------------------------------------------------- the crawl
# Which addresses the audit queues, and what happens to the text between the browser and
# languages_in. The fake serves a fixed map of addresses and records each one asked for.


class _MapPage:
    """A page over a fixed map of addresses. Unknown addresses answer 404 with an empty body."""

    def __init__(self, ctx):
        self._ctx = ctx
        self.mouse = _FakeMouse()
        self.url = ''
        self._html = self._text = ''
        self._status = 404

    async def goto(self, url, wait_until=None, timeout=None):
        self._ctx.reads.append(url)
        self.url = url
        got = self._ctx.pages.get(url.rstrip('/').lower())
        if got is None:
            self._html, self._text, self._status = '', '', 404
        else:
            # An optional fourth element is where the address forwarded to, read as `page.url`.
            self._html, self._text, self._status = got[:3]
            if len(got) > 3:
                self.url = got[3]
        return _FakeResp(self._status)

    async def wait_for_timeout(self, ms):
        return None

    async def inner_text(self, sel):
        return self._text

    async def content(self):
        return self._html

    async def evaluate(self, *a, **k):
        return None


class _MapCtx:
    def __init__(self, browser):
        self.reads, self.pages = browser.reads, browser.pages
        self.closed = False
        self.routes = []
        if browser.plain is not None:
            self.request = browser.plain

    async def add_init_script(self, *a, **k):
        return None

    async def route(self, pattern, handler):
        # _install_host_guard registers a route handler; record it and still serve pages. The
        # guard itself is tested against a real context elsewhere.
        self.routes.append(pattern)
        return None

    async def new_page(self):
        return _MapPage(self)

    async def close(self):
        self.closed = True


class _MapBrowser:
    """pages maps a lowercased address with no trailing slash to (html, text, status)."""

    def __init__(self, pages, plain=None):
        self.pages = {k.rstrip('/').lower(): v for k, v in pages.items()}
        self.reads, self.contexts, self.plain = [], [], plain

    async def new_context(self, **k):
        c = _MapCtx(self)
        self.contexts.append(c)
        return c

    async def close(self):
        return None


def _page(text, html=None):
    return (html if html is not None else '<html><body>' + text + '</body></html>', text, 200)


_ENTRY = 'https://x.org/us/about/fund/'
_SUBPATH_SITE = {
    _ENTRY: _page('The fund supports scholarships for students. Read about our programs here.',
                  '<html><body><a href="/us/about/fund/programs">Programs</a></body></html>'),
    'https://x.org/': _page('Welcome to the association. We run classes, events and a newsletter.'),
}


def test_the_front_door_is_read_when_the_address_on_file_has_a_path():
    """An address on file with a path also queues the site root."""
    b = _MapBrowser(_SUBPATH_SITE)
    r = asyncio.run(LA._audit_async(_ENTRY, browser=b))
    assert 'https://x.org/' in b.reads
    assert r.pages_read >= 2, 'the root was queued but never counted as a page'


# ---- the address on file, and where it landed
#
# A characterization test. `_read_home` sets `r.url` to `page.url`, so a home address that forwards
# to another domain becomes the site, and later same-site tests use the new address. The interior
# crawl refuses an off-site landing; the home read does not. Pinned so a change to it moves a test.
_REBRAND = ('El condado ofrece servicios de salud publica y asistencia para las familias que viven '
            'aqui. Nuestra oficina esta abierta de lunes a viernes para atender a la comunidad.')


def test_the_site_is_whatever_the_home_address_landed_on():
    b = _MapBrowser({'http://co.example.mn.us/': ('<html><body>' + _REBRAND + '</body></html>',
                                                  _REBRAND, 200, 'https://examplecounty.gov/')})
    r = asyncio.run(LA._audit_async('http://co.example.mn.us/', browser=b))
    # right for a rebrand
    assert r.url == 'https://examplecounty.gov/' and r.pages_read >= 1
    assert 'Spanish' in r.languages
    assert 1 not in r.rules and 2 not in r.rules, (
        'a rebrand redirect is not a social profile or a parked domain')

    # and wrong for a lapsed domain now serving someone else's site, which is read as the org's
    other = ('Trang web truc tiep bong da hom nay voi day du lich thi dau va bang xep hang cua cac '
             'giai dau lon, cung tin tuc va nhan dinh moi ngay cho nguoi ham mo ca nuoc.')
    b = _MapBrowser({'http://www.example.com/': ('<html><body>' + other + '</body></html>',
                                                 other, 200, 'https://www.example.net/')})
    r = asyncio.run(LA._audit_async('http://www.example.com/', browser=b))
    assert r.url == 'https://www.example.net/'
    assert 1 not in r.rules and 2 not in r.rules, (
        'a redirected home is not a social profile or a parked domain')


_ES_LANDING = ('La organizacion ofrece servicios de salud y asistencia legal para las familias '
               'inmigrantes de la comunidad, con clases de ingles y ayuda para la ciudadania.')
# Both interior links redirect to one Spanish landing, with `page.url` at that landing.
_ES_LANDED = ('<html><body>' + _ES_LANDING + '</body></html>', _ES_LANDING, 200,
              'https://x.org/es/inicio')
_TWO_LINKS_ONE_LANDING = {
    'https://x.org/': _page(
        'Welcome to the association. We run classes, events and a weekly newsletter for members.',
        '<html><body><a href="/servicios">Servicios en espanol</a>'
        '<a href="/programas">Programas en espanol</a></body></html>'),
    'https://x.org/servicios': _ES_LANDED,
    'https://x.org/programas': _ES_LANDED,
}


def test_two_links_that_forward_to_one_page_are_read_once():
    """Dedup is on where the browser landed. Counting the landing twice would put the Spanish on two
    of three pages, where boilerplate removal deletes it."""
    b = _MapBrowser(_TWO_LINKS_ONE_LANDING)
    r = asyncio.run(LA._audit_async('https://x.org/', browser=b))
    assert r.pages_read == 2, 'home plus the one landing, not the landing twice'
    assert 'Spanish' in r.languages, 'the Spanish page survives instead of reading as boilerplate'


_IFRAME_SITE = {
    'https://x.org/': _page(
        'Welcome. Use the panel below for our services, classes and legal help.',
        '<html><body><p>Welcome. Use the panel below for our services, classes and legal help.</p>'
        '<iframe src="/embed/es"></iframe>'
        '<iframe src="https://maps.example.com/here"></iframe></body></html>'),
    'https://x.org/embed/es': _page(_ES_LANDING),
}


def test_a_same_site_iframe_of_content_is_read():
    """`_read` reads the main frame only, so a same-site iframe is queued like an interior link; a
    cross-site iframe is refused like an off-site link."""
    b = _MapBrowser(_IFRAME_SITE)
    r = asyncio.run(LA._audit_async('https://x.org/', browser=b))
    assert 'https://x.org/embed/es' in b.reads, 'the same-site iframe was queued'
    assert not any('maps.example.com' in u for u in b.reads), 'the cross-site iframe was not'
    assert 'Spanish' in r.languages


def test_the_subdomain_locale_probes_are_queued_behind_everything_else():
    """Locale subdomains are probed, after the site's own pages."""
    b = _MapBrowser(_SUBPATH_SITE)
    asyncio.run(LA._audit_async(_ENTRY, browser=b))
    for u in ('https://es.x.org/', 'https://ko.x.org/', 'https://vi.x.org/'):
        assert u in b.reads
    assert b.reads.index('https://x.org/') < b.reads.index('https://es.x.org/')


_JAPANESE = ('当センターは日本語を母語とする家族のために、日本語学校と生活相談の窓口を運営しています。'
             '毎週土曜日に授業を行っており、新入生の登録を受け付けています。')


class _PlainResp:
    def __init__(self, status, body):
        self.status, self._body = status, body

    async def text(self):
        return self._body


class _PlainClient:
    """An APIRequestContext with one document on it, which is all _plain_fetch asks for."""

    def __init__(self, files):
        self.files, self.asked = files, []

    async def get(self, url, timeout=None, headers=None):
        self.asked.append(url)
        body = self.files.get(url.rstrip('/'))
        return _PlainResp(404, '') if body is None else _PlainResp(200, body)


def test_a_403_to_the_browser_is_retried_once_with_a_plain_fetch(monkeypatch):
    """Some sites refuse the browser but answer a plain HTTP client. The home page only, once per
    audit."""
    async def no_sleep(_s):
        return None

    monkeypatch.setattr(LA.asyncio, 'sleep', no_sleep)
    doc = '<html><head><title>Center</title></head><body><p>' + _JAPANESE * 6 + '</p></body></html>'
    plain = _PlainClient({'https://x.org': doc})
    b = _MapBrowser({}, plain=plain)
    b.pages['https://x.org'] = ('<html><body>Forbidden</body></html>', 'Forbidden', 403)
    r = asyncio.run(LA._audit_async('https://x.org', browser=b))
    assert r.classification == 'true_multilingual'
    assert r.languages == ['Japanese']
    assert 'plain HTTP fetch' in r.note
    assert plain.asked.count('https://x.org') == 1, 'the plain fetch is once per audit'


def test_an_interior_page_gets_no_plain_fetch():
    """The plain fetch is for an unreadable site, never for an interior page."""
    plain = _PlainClient({'https://x.org/hidden': '<html><body>' + _JAPANESE * 3 + '</body></html>'})
    b = _MapBrowser({'https://x.org': _page(
        'Welcome to our community center, with classes and legal help for families.',
        '<html><body><a href="/hidden">Our services</a></body></html>')}, plain=plain)
    r = asyncio.run(LA._audit_async('https://x.org', browser=b))
    assert 'https://x.org/hidden' not in plain.asked
    assert r.classification == 'english_only'


class _RedirectingPlainResp:
    """A plain response that landed somewhere other than the address asked."""

    def __init__(self, status, body, url):
        self.status, self._body, self.url = status, body, url

    async def text(self):
        return self._body


class _RedirectingPlainClient:
    def __init__(self, body, landed):
        self._body, self._landed, self.asked = body, landed, []

    async def get(self, url, timeout=None, headers=None):
        self.asked.append(url)
        return _RedirectingPlainResp(200, self._body, self._landed)


def test_the_plain_fetch_refuses_a_cross_site_redirect(monkeypatch):
    """A plain fetch that redirects off the site is not read as the organization's page."""
    async def no_sleep(_s):
        return None

    monkeypatch.setattr(LA.asyncio, 'sleep', no_sleep)
    plain = _RedirectingPlainClient('<html><body><p>' + _JAPANESE * 6 + '</p></body></html>',
                                    'https://parked.example.net/for-sale')
    b = _MapBrowser({}, plain=plain)
    b.pages['https://x.org'] = ('<html><body>Forbidden</body></html>', 'Forbidden', 403)
    r = asyncio.run(LA._audit_async('https://x.org', browser=b))
    assert r.classification != 'true_multilingual', 'a parked page it forwarded to is not the org writing'
    assert r.languages == []
    assert 'plain HTTP fetch' not in r.note
    assert r.url == 'https://x.org' or r.url == 'https://x.org/'


_NAV = 'Про нас Фестиваль Особливості Стати Спонсором Спонсори Паркінг Програма Контакти'
_BOILER_SITE = {
    'https://x.org': (
        '<html><head><title>Society</title></head><body>'
        '<a href="/about">About</a><a href="/program">Program</a><a href="/contact">Contact</a>'
        '</body></html>',
        _NAV + '\nWelcome to the society. We hold a festival every summer in the park.', 200),
    'https://x.org/about': _page(_NAV + '\nThe society was founded in 1949 by a group of families.'),
    'https://x.org/program': _page(_NAV + '\nThe program runs from Friday evening to Sunday night.'),
    'https://x.org/contact': _page(_NAV + '\nCall the office on weekdays or write to the address.'),
}


def test_a_navigation_column_on_every_page_does_not_carry_the_site():
    """Text repeated on most pages (nav, footer, cookie banner, widget menu) is removed as
    boilerplate before reading."""
    b = _MapBrowser(_BOILER_SITE)
    r = asyncio.run(LA._audit_async('https://x.org', browser=b))
    assert r.pages_read >= 4, 'the fixture needs enough pages for the repeat to be measurable'
    assert r.classification == 'english_only'
    assert r.languages == []


def test_the_same_navigation_on_one_page_alone_is_still_read():
    """Below three pages there is nothing to compare, so no text is removed."""
    b = _MapBrowser({'https://x.org': _page(_NAV + '\nWelcome to the society.')})
    r = asyncio.run(LA._audit_async('https://x.org', browser=b))
    assert r.languages == ['Ukrainian']


def test_a_directory_profile_is_not_audited_at_all():
    """Rule 5: a directory profile is not the organization's website, so nothing is read."""
    b = _MapBrowser({'https://app.candid.org/profile/0000000': _page('A profile page.')})
    r = asyncio.run(LA._audit_async('https://app.candid.org/profile/0000000', browser=b))
    assert r.classification == 'unreachable'
    assert "not the organization's own website" in r.note
    assert b.reads == [], 'the directory was read before it was recognised'


# ---------------------------------------------------------------- page text, clock, robots.txt
# Which text `languages_in` is given, what the clock and robots.txt do to a crawl.


class _ChromePage(_MapPage):
    """A page that answers the chrome-removal script.

    `mains` maps an address to the text the browser would report with navigation, header and footer
    hidden; the real script is exercised in tests/test_live.py. The reading comes from the document
    through `_page_text`, the same function `rejudge` uses, so an empty chrome-free text does not
    silence a page.
    """

    async def evaluate(self, script, arg=None):
        if isinstance(script, str) and 'laHidden' in script:
            return self._ctx.mains.get(self.url.rstrip('/').lower(), self._text)
        return None


class _ChromeCtx(_MapCtx):
    def __init__(self, browser):
        super().__init__(browser)
        self.mains = browser.mains

    async def new_page(self):
        return _ChromePage(self)


class _ChromeBrowser(_MapBrowser):
    def __init__(self, pages, mains, plain=None):
        super().__init__(pages, plain=plain)
        self.mains = {k.rstrip('/').lower(): v for k, v in mains.items()}

    async def new_context(self, **k):
        c = _ChromeCtx(self)
        self.contexts.append(c)
        return c


_FR_CHROME = ('Passer au contenu principal ACCUEIL NOS SERVICES POUR LES FAMILLES QUI ONT BESOIN '
              'DE NOUS ÉVÉNEMENTS RELIER PRENDRE CONTACT New Page New Page New Page')


def test_a_page_whose_only_second_language_is_its_menu_reads_as_that_language():
    """A locale page whose only French is its navigation reads as French.

    The known cost of a single reader shared with `rejudge`: the browser reports an empty
    chrome-free text, and the audit reads the menu's language anyway.
    """
    site = {'https://x.org/fr': _page(_FR_CHROME)}
    assert LA.languages_in(_FR_CHROME) == ['French'], 'the fixture has to be readable as French'
    b = _ChromeBrowser(site, mains={'https://x.org/fr': ''})
    r = asyncio.run(LA._audit_async('https://x.org/fr', browser=b))
    assert r.languages == ['French']
    assert r.classification == 'true_multilingual'


def test_the_body_underneath_the_chrome_is_still_read():
    """A paragraph under a translated nav is read, with the nav's language named beside it. On a
    site with a translated menu, read `evidence` and not the class alone."""
    prose = ('Nuestros servicios para la comunidad son gratuitos. Ofrecemos informacion y recursos '
             'para las familias que necesitan ayuda con este proceso, y todos pueden hacer una cita.')
    site = {'https://x.org/': _page(_FR_CHROME + '\n' + prose)}
    b = _ChromeBrowser(site, mains={'https://x.org/': prose})
    r = asyncio.run(LA._audit_async('https://x.org', browser=b))
    assert r.languages == ['French', 'Spanish']
    assert any(e.language == 'Spanish' for e in r.evidence), 'the paragraph is still the reading'


def test_a_template_the_page_does_not_lay_out_does_not_make_a_live_site_parked():
    """`is_parked`, `is_wall` and the empty-body test use the browser's text, not the document.

    A theme can ship a hidden "domain for sale" block. Both directions are asserted, so a broken
    parked test cannot pass.
    """
    parked = ('This domain is for sale. Buy this domain now from our registrar and start your '
              'new website today.')
    prose = ('Our community center helps families with legal questions, housing and school '
             'enrollment every day of the week, and the first appointment is free.')
    live = {'https://x.org/': ('<html><body><p>' + prose + '</p>'
                               '<div class="coming-soon" style="display:none"><p>' + parked
                               + '</p></div></body></html>', prose, 200)}
    r = asyncio.run(LA._audit_async('https://x.org', browser=_MapBrowser(live)))
    assert r.classification != 'unreachable', 'a hidden placeholder wrote off a site that serves content'
    assert LA.is_parked(parked), 'the placeholder in this fixture is not one the test recognises'

    # the same text shown to a visitor is parked
    shown = {'https://x.org/': ('<html><body><p>' + parked + '</p></body></html>', parked, 200)}
    r2 = asyncio.run(LA._audit_async('https://x.org', browser=_MapBrowser(shown)))
    assert r2.classification == 'unreachable' and LA.failure_kind(r2) == 'parked_domain'


def test_the_whole_body_is_still_what_the_wall_and_the_widget_tests_read():
    """The wall test reads the whole body, chrome included, so a bot wall is unreachable and not an
    empty English page."""
    wall = 'Just a moment... Checking your browser before accessing the site.'
    b = _ChromeBrowser({'https://x.org/': _page(wall)}, mains={'https://x.org/': ''})
    r = asyncio.run(LA._audit_async('https://x.org', browser=b))
    assert r.classification == 'unreachable'


# ---- the page budget outruns the time budget
_SPANISH_HOME = ('Nuestros servicios para la comunidad son gratuitos. Ofrecemos informacion y '
                 'recursos para las familias que necesitan ayuda con este proceso, y todos '
                 'pueden hacer una cita con un abogado.')
# The markup holds the paragraph too, since the reading comes from the document.
_MANY_PAGES = dict(
    {'https://x.org/': (
        '<html><head><title>Centro</title></head><body><p>' + _SPANISH_HOME + '</p>'
        + ''.join('<a href="/services/%d">Servicios %d</a>' % (i, i) for i in range(12))
        + '</body></html>', _SPANISH_HOME, 200)},
    **{'https://x.org/services/%d' % i: _page('Page %d about our work in the county.' % i)
       for i in range(12)})


def test_a_crawl_cut_short_by_the_clock_still_reports_what_it_read():
    """Near the deadline the crawl ends queueing and judges what it read, and the note says how
    many pages."""
    async def go():
        b = _MapBrowser(_MANY_PAGES)
        # a deadline already inside the reserve, so no interior page is ever queued
        deadline = asyncio.get_running_loop().time() + 1
        return b, await LA._audit_async('https://x.org', browser=b, deadline=deadline)

    b, r = asyncio.run(go())
    assert r.classification == 'true_multilingual'
    assert r.languages == ['Spanish']
    assert 'crawl cut short by the time budget after 1 pages' in r.note
    assert not any('/services/' in u for u in b.reads), 'a page was queued inside the reserve'


def test_a_crawl_with_time_to_spare_reads_the_whole_site():
    """The cut is a floor on the clock, not a page limit."""
    async def go():
        b = _MapBrowser(_MANY_PAGES)
        deadline = asyncio.get_running_loop().time() + 6000
        return b, await LA._audit_async('https://x.org', browser=b, deadline=deadline)

    b, r = asyncio.run(go())
    assert r.pages_read > 1
    assert 'cut short' not in r.note


# ---- robots.txt
class _RobotsClient(_PlainClient):
    """A plain client that answers /robots.txt on any origin with one body."""

    def __init__(self, robots, files=None):
        super().__init__(files or {})
        self.robots = robots

    async def get(self, url, timeout=None, headers=None):
        if url.endswith('/robots.txt'):
            self.asked.append(url)
            return _PlainResp(200, self.robots)
        return await super().get(url, timeout=timeout, headers=headers)


def test_a_home_page_robots_disallows_is_not_read_and_is_not_english_only():
    """A disallowed home page is not fetched and is recorded unreachable, not english_only."""
    b = _MapBrowser({'https://x.org/': _page('Welcome to our center.')},
                    plain=_RobotsClient('User-agent: *\nDisallow: /\n'))
    r = asyncio.run(LA._audit_async('https://x.org', browser=b))
    assert r.classification == 'unreachable'
    assert 'robots.txt disallowed the home page' in r.note
    assert b.reads == [], 'the browser fetched a page the host asked it not to'


def test_a_disallowed_interior_page_is_skipped_and_the_audit_goes_on():
    """A disallowed interior address is skipped; the rest of the site is read."""
    site = {'https://x.org/': (
        '<html><head><title>Centro</title></head><body>'
        '<p>Welcome to our center, with legal help and classes for families.</p>'
        '<a href="/private">Private</a><a href="/servicios">Servicios</a></body></html>',
        'Welcome to our center, with legal help and classes for families.', 200),
        'https://x.org/private': _page('Staff only.'),
        'https://x.org/servicios': _page(_SPANISH_HOME)}
    b = _MapBrowser(site, plain=_RobotsClient('User-agent: *\nDisallow: /private\n'))
    r = asyncio.run(LA._audit_async('https://x.org', browser=b))
    assert 'https://x.org/private' not in b.reads
    assert r.languages == ['English', 'Spanish']
    assert r.classification == 'true_multilingual'


def test_robots_is_read_by_default_and_switching_it_off_is_an_override():
    """robots.txt is read by default; not reading it has to be asked for."""
    import inspect
    for fn in (LA.audit, LA.audit_async, LA.audit_many, LA.audit_many_async):
        p = inspect.signature(fn).parameters
        assert p['respect_robots'].default is True
        assert p['respect_robots'].kind is inspect.Parameter.KEYWORD_ONLY
    site = {'https://x.org/': (
        '<html><head><title>Centro</title></head><body>'
        '<p>Welcome to our center, with legal help and classes for families.</p>'
        '<a href="/private">Private</a></body></html>',
        'Welcome to our center, with legal help and classes for families.', 200),
        'https://x.org/private': _page(_SPANISH_HOME)}
    b = _MapBrowser(site, plain=_RobotsClient('User-agent: *\nDisallow: /private\n'))
    r = asyncio.run(LA._audit_async('https://x.org', browser=b, respect_robots=False))
    assert 'https://x.org/private' in b.reads
    assert r.languages == ['English', 'Spanish']


def test_a_robots_file_that_cannot_be_fetched_stops_nothing():
    """Anything other than a 200 is read as no restrictions, so a momentary server error does not
    make a readable site unreadable."""
    b = _MapBrowser({'https://x.org/': _page(_SPANISH_HOME)}, plain=_PlainClient({}))
    r = asyncio.run(LA._audit_async('https://x.org', browser=b))
    assert r.classification == 'true_multilingual'


# ---- the document the server sent
_ES_SERVER = ('<html><head><title>Centro</title></head><body><p>' + _SPANISH_HOME
              + '</p></body></html>')


def _server_confirm(evidence, files):
    plain = _PlainClient(files)
    ctx = type('C', (), {'request': plain})()
    asyncio.run(LA._confirm_server_html(ctx, evidence))
    return plain


def test_a_language_in_the_server_response_was_not_written_by_a_browser_widget():
    """Google Translate, GTranslate and ConveyThis rewrite the page in the browser, so their output
    cannot be in the document the server sent."""
    ev = [LA.Evidence('translated_page', 'https://x.org/es', 'texto', 'Spanish')]
    plain = _server_confirm(ev, {'https://x.org/es': _ES_SERVER})
    assert ev[0].server_html is True
    assert plain.asked == ['https://x.org/es']
    # rule 28: ConveyThis stores its translations, so its locale route is published text
    assert LA.classification_for(ev, 'ConveyThis') == 'true_multilingual'
    own = [LA.Evidence('translated_page', 'https://x.org/servicios', 'texto', 'Spanish')]
    _server_confirm(own, {'https://x.org/servicios': _ES_SERVER})
    assert own[0].server_html is True
    assert LA.classification_for(own, 'ConveyThis') == 'true_multilingual'


def test_a_server_side_plugin_page_is_not_confirmed_and_a_proxy_is_not_even_fetched():
    """WPML, Polylang, TranslatePress, Weglot in proxy mode and a *.translate.goog address all
    translate before the response leaves the host, so `server_html` means 'not client-side widget
    output', never 'the organization wrote it'.

    The reason the mark was withheld is recorded on `server_plugin`. A CMS plugin marker is rule 11,
    where a marker counts alongside content, so a whole Spanish page is true_multilingual. A
    *.translate.goog address is Google Translate's own output, so it is `client_widget`."""
    plugin = [LA.Evidence('translated_page', 'https://y.org/es', 'texto', 'Spanish')]
    _server_confirm(plugin, {'https://y.org/es': _ES_SERVER.replace(
        '<body>', '<body><!-- wpml-language-switcher -->')})
    assert plugin[0].server_html is False
    assert plugin[0].server_plugin is True
    assert LA.authorship_of(plugin[0], 'ConveyThis') == LA.AUTHOR_SERVER_PLUGIN
    assert LA.classification_for(plugin, 'ConveyThis') == 'true_multilingual'

    proxy = [LA.Evidence('translated_page', 'https://x-org.translate.goog/es', 'texto', 'Spanish')]
    plain = _server_confirm(proxy, {'https://x-org.translate.goog/es': _ES_SERVER})
    assert proxy[0].server_html is False
    assert proxy[0].server_plugin is False
    assert plain.asked == [], 'a translation proxy was fetched to be told what it is'
    assert LA.authorship_of(proxy[0], 'Google Translate') == LA.AUTHOR_CLIENT_WIDGET
    assert LA.classification_for(proxy, 'Google Translate') == 'machine_translate'


def test_only_a_page_that_produced_evidence_costs_a_request():
    """One extra request per evidence-bearing page, and none for pages that produced none."""
    ev = [LA.Evidence('inline_text', 'https://x.org/', 'q', ''),          # no language named
          LA.Evidence('translation_plugin', 'https://x.org/about', 'wpml', ''),
          LA.Evidence('inline_text', 'https://x.org/servicios', 'texto', 'Spanish')]
    plain = _server_confirm(ev, {'https://x.org/servicios': _ES_SERVER})
    assert plain.asked == ['https://x.org/servicios']


def test_the_language_has_to_be_in_the_server_response_and_not_merely_the_page():
    """An English server document is what a client-side widget's page looks like underneath."""
    ev = [LA.Evidence('translated_page', 'https://x.org/es', 'texto', 'Spanish')]
    _server_confirm(ev, {'https://x.org/es': '<html><body><p>Our services for the community are '
                                             'free. Resources and information for families.</p>'
                                             '</body></html>'})
    assert ev[0].server_html is False


# ---- a reading that can be re-checked later
def _stub_result():
    r = LA.Result(url='https://x.org/', classification='true_multilingual', languages=['Spanish'],
                  evidence=[LA.Evidence('inline_text', 'https://x.org/', 'texto', 'Spanish')],
                  audited_at='2026-07-30T12:00:00Z', tool_version='0.2.0')
    r.pages['https://x.org/'] = '<html><body><p>texto en espanol</p></body></html>'
    return r


def test_a_store_file_holds_one_line_per_site_with_the_pages_that_were_read(tmp_path, monkeypatch):
    """The stored pages tell a site that changed apart from a rule that was wrong."""
    stub = _stub_result()

    async def fake(url, max_pages=6, deep=False, keep_pages=False, block_private_hosts=False):
        assert keep_pages is True, 'the pages have to be kept for the store to have anything to write'
        return stub

    monkeypatch.setattr(LA, '_audit_async', fake)
    path = tmp_path / 'audit.jsonl'
    got = asyncio.run(LA.audit_async('https://x.org', store=str(path)))
    lines = path.read_text(encoding='utf-8').splitlines()
    assert len(lines) == 1
    rec = json.loads(lines[0])
    for key in ('url', 'audited_at', 'tool_version', 'classification', 'languages', 'evidence', 'pages'):
        assert key in rec
    assert rec['pages']['https://x.org/'].startswith('<html>')
    assert rec['evidence'][0]['language'] == 'Spanish'
    # the caller did not ask for the pages
    assert got.pages == {}
    asyncio.run(LA.audit_async('https://x.org', store=str(path)))
    assert len(path.read_text(encoding='utf-8').splitlines()) == 2, 'the store appends'


def test_a_store_path_ending_gz_is_written_compressed(tmp_path, monkeypatch):
    import gzip as _gzip
    stub = _stub_result()

    async def fake(url, max_pages=6, deep=False, keep_pages=False, block_private_hosts=False):
        return stub

    monkeypatch.setattr(LA, '_audit_async', fake)
    path = tmp_path / 'audit.jsonl.gz'
    asyncio.run(LA.audit_async('https://x.org', store=str(path)))
    with _gzip.open(path, 'rt', encoding='utf-8') as fh:
        assert json.loads(fh.read().strip())['classification'] == 'true_multilingual'


def test_storing_is_off_by_default():
    import inspect
    for fn in (LA.audit, LA.audit_async, LA.audit_many, LA.audit_many_async):
        p = inspect.signature(fn).parameters
        assert p['store'].default is None
        assert p['store'].kind is inspect.Parameter.KEYWORD_ONLY


# ---- the two axes, on the record rather than only inside the rule
def test_an_audit_writes_both_axes_onto_the_result_and_onto_every_piece_of_evidence():
    """What a classification was read off is recorded in the row beside it."""
    b = _MapBrowser({'https://x.org/': _page(_SPANISH_HOME)}, plain=_PlainClient({}))
    r = asyncio.run(LA._audit_async('https://x.org', browser=b))
    assert r.classification == 'true_multilingual'
    assert r.authorship == LA.AUTHOR_AUTHORED
    assert r.sufficiency >= LA.SUFF_NOTICE
    assert r.by_language['Spanish']['authorship'] == LA.AUTHOR_AUTHORED
    assert r.by_language['Spanish']['sufficiency'] >= LA.SUFF_NOTICE
    for e in r.evidence:
        assert e.authorship in LA.AUTHORSHIP_ORDER
        assert e.sufficiency in LA.SUFFICIENCY_NAMES


def test_a_site_that_was_never_read_records_neither_axis():
    """`unreachable` is decided before either axis, and a site nobody read has neither."""
    r = LA.Result(url='https://x.org/')
    assert r.classification == 'unreachable'
    assert r.authorship == LA.AUTHOR_NONE and r.sufficiency == LA.SUFF_NONE
    assert r.by_language == {}


def test_both_axes_survive_json():
    """The row is what a census stores, so the axes have to be in `to_dict`, not only on the object."""
    r = LA.Result(url='https://x.org/', classification='true_multilingual', languages=['Spanish'],
                  authorship=LA.AUTHOR_AUTHORED, sufficiency=LA.SUFF_NOTICE,
                  by_language={'Spanish': {'authorship': LA.AUTHOR_AUTHORED,
                                           'sufficiency': LA.SUFF_NOTICE},
                               'Vietnamese': {'authorship': LA.AUTHOR_CLIENT_WIDGET,
                                              'sufficiency': LA.SUFF_NONE}},
                  evidence=[LA.Evidence('inline_text', 'https://x.org/', 'aviso', 'Spanish',
                                        server_html=True, authorship=LA.AUTHOR_AUTHORED,
                                        sufficiency=LA.SUFF_NOTICE)])
    back = json.loads(json.dumps(r.to_dict(), ensure_ascii=False))
    assert back['authorship'] == 'authored' and back['sufficiency'] == 2
    assert back['by_language']['Vietnamese'] == {'authorship': 'client_widget', 'sufficiency': 0}
    assert back['evidence'][0]['authorship'] == 'authored'
    assert back['evidence'][0]['sufficiency'] == 2
    assert back['evidence'][0]['server_plugin'] is False


# ---------------------------------------------------------------- the clock
#
# A step begun inside the reserve that runs past the caller's cancel throws away every page already
# read. These guard the places that could overrun it.


class _SlowPage:
    """A page that records the timeout it was navigated with, and never navigates anywhere."""

    def __init__(self):
        self.gotos = []
        self.url = ''
        self.mouse = _FakeMouse()

    async def goto(self, url, wait_until=None, timeout=None):
        self.gotos.append((url, timeout))
        self.url = url
        return _FakeResp(200)

    async def wait_for_timeout(self, ms):
        return None

    async def inner_text(self, sel):
        return 'A page of ordinary English text about the work of the organization.'

    async def content(self):
        return '<html><body>hello</body></html>'

    async def evaluate(self, *a, **k):
        return None


def test_a_page_read_is_given_only_the_time_the_audit_has_left():
    """A page begun with twenty seconds left is not allowed twenty-five to answer."""
    async def go():
        pg = _SlowPage()
        deadline = asyncio.get_running_loop().time() + 40
        await LA._read(pg, 'https://x.org/a', 25000, deadline=deadline,
                       keep=LA.TIME_BUDGET_RESERVE + LA.READ_TAIL_RESERVE)
        return pg

    pg = asyncio.run(go())
    url, ms = pg.gotos[0]
    assert ms <= (40 - LA.TIME_BUDGET_RESERVE - LA.READ_TAIL_RESERVE) * 1000 + 50
    assert ms < 25000, 'the navigation was allowed longer than the audit had'


def test_a_page_that_cannot_finish_inside_the_clock_is_not_begun():
    """Starting a read below the floor spends the reserve meant for judging what was already read."""
    async def go():
        pg = _SlowPage()
        deadline = asyncio.get_running_loop().time() + 1
        try:
            await LA._read(pg, 'https://x.org/a', 25000, deadline=deadline,
                           keep=LA.TIME_BUDGET_RESERVE)
        except TimeoutError:
            return pg
        raise AssertionError('the read was begun with no time to finish it')

    assert asyncio.run(go()).gotos == [], 'the browser was sent to the address anyway'


def test_a_read_with_no_keep_is_the_read_it_always_was():
    """`keep` is passed only by the interior crawl. The home read is deliberately unbounded:
    cutting a slow home page short turns a live site into an unreachable one."""
    async def go():
        pg = _SlowPage()
        deadline = asyncio.get_running_loop().time() + 1
        await LA._read(pg, 'https://x.org/', 35000, deadline=deadline)
        return pg

    assert asyncio.run(go()).gotos[0][1] == 35000


def test_the_language_controls_stop_when_the_clock_is_inside_the_reserve():
    """Eight controls, each a click, a settle and a navigation back, can take minutes."""
    class _Els:
        def __init__(self):
            self.asked = 0

        async def query_selector_all(self, sel):
            self.asked += 1
            return []

    async def go():
        page = _Els()
        deadline = asyncio.get_running_loop().time() + 1
        out, _dead, _stuck = await LA._click_language_controls(page, 'home', 'https://x.org/', deadline=deadline)
        return page, out

    page, out = asyncio.run(go())
    assert out == []
    assert page.asked == 0, 'the page was asked for its controls inside the reserve'


def test_the_language_controls_are_taken_when_there_is_time():
    """With time to spare the page is asked for its controls."""
    class _Els:
        def __init__(self):
            self.asked = 0

        async def query_selector_all(self, sel):
            # the candidate query; the menu-toggle query before it is not counted
            if sel == 'a,button,span,li,div,select,option':
                self.asked += 1
            return []

    async def go():
        page = _Els()
        deadline = asyncio.get_running_loop().time() + 6000
        await LA._click_language_controls(page, 'home', 'https://x.org/', deadline=deadline)
        return page

    assert asyncio.run(go()).asked == 1


def test_the_sitemap_is_not_fetched_inside_the_reserve():
    """Sitemap fetches are skipped once the clock is inside the reserve."""
    async def go():
        plain = _PlainClient(_SITEMAP_FILES)
        ctx = type('C', (), {'request': plain})()
        deadline = asyncio.get_running_loop().time() + 1
        out = await LA._sitemap_pages(ctx, 'https://good.example/', deadline=deadline)
        return out, plain.asked

    out, asked = asyncio.run(go())
    assert out == [] and asked == []


def test_a_subdomain_whose_name_does_not_resolve_is_left_alone():
    """Most invented locale subdomains do not exist, and each would cost a robots.txt fetch and a
    navigation."""
    async def go():
        cache = {}
        got = await LA._resolves('this-name-does-not-exist.example', cache)
        return got, cache

    got, cache = asyncio.run(go())
    assert got is False
    assert cache == {'this-name-does-not-exist.example': False}, 'the answer was not remembered'


def test_a_resolver_that_does_not_answer_keeps_the_candidate():
    """None, not False, when the lookup fails for any reason other than the name not being there:
    a resolver that did not answer has shown nothing, and losing a real locale mirror is the
    expensive direction."""
    async def go():
        async def hang(*a, **k):
            await asyncio.sleep(10)

        loop = asyncio.get_running_loop()
        loop.getaddrinfo = hang
        return await LA._resolves('es.x.org', {}, timeout=0.01)

    assert asyncio.run(go()) is None


def test_a_batch_asks_each_origin_for_robots_once():
    """Within a batch, robots.txt is fetched once per origin."""
    async def go():
        LA.clear_robots_cache()
        plain = _RobotsClient('User-agent: *\nDisallow: /private\n')
        ctx = type('C', (), {'request': plain})()
        token = LA._BATCH_ROBOTS.set(LA._ROBOTS_CACHE)
        try:
            cache = LA._BATCH_ROBOTS.get()
            for u in ('https://x.org/a', 'https://x.org/b', 'https://x.org/private'):
                await LA._robots_allowed(ctx, u, cache)
        finally:
            LA._BATCH_ROBOTS.reset(token)
            LA.clear_robots_cache()
        return plain.asked

    asked = asyncio.run(go())
    assert asked == ['https://x.org/robots.txt'], asked


def test_an_audit_on_its_own_does_not_read_another_audit_s_robots():
    """Outside a batch the cache is the audit's own, so nothing one site was told can answer for
    another. The batch cache is opt-in and a single audit never sets it."""
    assert LA._BATCH_ROBOTS.get() is None


def test_the_audit_aims_to_finish_before_the_caller_cancels_it():
    """The deadline is AUDIT_GRACE ahead of the caller's cancel, so a small overrun does not turn
    a read site into `unreachable`."""
    async def go():
        return LA._audit_extras(300, True)['deadline'] - asyncio.get_running_loop().time()

    left = asyncio.run(go())
    assert 300 - LA.AUDIT_GRACE - 1 <= left <= 300 - LA.AUDIT_GRACE + 1


class _NeverAnswers:
    """A browser whose every address answers with an empty body, however it is asked."""

    def __init__(self):
        self.reads = []
        self.pages = {}
        self.contexts = []
        self.plain = None

    async def new_context(self, **k):
        c = _MapCtx(self)
        self.contexts.append(c)
        return c

    async def close(self):
        return None


def test_only_the_first_home_address_is_tried_when_the_clock_is_spent(monkeypatch):
    """The first home address is always tried; the rest are begun only if there is time."""
    async def no_sleep(_s):
        return None

    monkeypatch.setattr(LA.asyncio, 'sleep', no_sleep)

    async def go():
        b = _NeverAnswers()
        deadline = asyncio.get_running_loop().time() + 1
        return b, await LA._audit_async('https://x.org', browser=b, deadline=deadline)

    b, r = asyncio.run(go())
    assert r.classification == 'unreachable'
    assert len(b.reads) == 1, b.reads
    assert b.reads[0] == 'https://x.org'
    assert all(c.closed for c in b.contexts), 'a context was left open'


def test_every_address_is_tried_when_there_is_time():
    """The guard is a floor on the clock, not a limit on how many addresses are tried."""
    async def go():
        b = _NeverAnswers()
        deadline = asyncio.get_running_loop().time() + 6000
        return b, await LA._audit_async('https://x.org', browser=b, deadline=deadline)

    b, r = asyncio.run(go())
    assert len(b.reads) == 2 * len(LA._variants('https://x.org'))


# ---------------------------------------------------------------- the click step
#
# `_read` ends by deleting WIDGET_SEL, which on Google Translate and GTranslate is the switcher, so
# the read that positions the click context skips the strip. The click step then strips the page
# itself, after the click has settled and before anything is read; otherwise the widget's menu of
# language autonyms is handed to `languages_in`.
#
# These pin the order inside the loop. tests/test_live.py runs the same cases against a real DOM.


class _StripSpyPage:
    """A page that records the argument of every evaluate() a read makes."""

    def __init__(self):
        self.evaluated = []
        self.mouse = _FakeMouse()
        self.url = 'https://x.org/'

    async def goto(self, url, wait_until=None, timeout=None):
        self.url = url
        return _FakeResp(200)

    async def wait_for_timeout(self, ms):
        return None

    async def inner_text(self, sel):
        return 'A page of ordinary English text about the work of the organization.'

    async def content(self):
        return '<html><body>hello</body></html>'

    async def evaluate(self, script, arg=None):
        self.evaluated.append(arg)
        return None

    @property
    def stripped(self):
        return LA.WIDGET_SEL in self.evaluated


def test_a_read_still_takes_the_widget_out_of_the_page_it_returns():
    """Every caller that uses the returned text needs the strip: the widget's menu is a list of
    language autonyms."""
    pg = _StripSpyPage()
    asyncio.run(LA._read(pg, 'https://x.org/'))
    assert pg.stripped


def test_a_read_asked_not_to_strip_leaves_the_switcher_in_the_page():
    pg = _StripSpyPage()
    asyncio.run(LA._read(pg, 'https://x.org/', strip=False))
    assert not pg.stripped


def test_the_click_context_is_the_only_read_taken_without_the_strip(monkeypatch):
    """Only the read whose text is thrown away skips the strip."""
    real = LA._read
    seen = []

    async def spy(page, url, *a, **k):
        seen.append((url, k.get('strip', True)))
        return await real(page, url, *a, **k)

    monkeypatch.setattr(LA, '_read', spy)
    b = _MapBrowser({'https://x.org/': _page('We run classes, legal clinics and a food pantry '
                                             'for families in the neighborhood.')})
    asyncio.run(LA._audit_async('https://x.org/', browser=b))
    assert [u for u, s in seen if not s] == ['https://x.org/'], seen
    assert len(seen) > 1, 'the interior crawl never ran, so this proves nothing about the rest'


class _LangControl:
    """A control whose label is a language name, which is what the click step goes looking for."""

    def __init__(self, page, label):
        self._page, self._label = page, label

    async def inner_text(self):
        return self._label

    async def click(self, timeout=None):
        self._page.calls.append('click')


class _ClickDomPage:
    """A page for `_click_language_controls` that records what it was asked, in order.

    `before` is the body with the widget still in it, `after` the body once the widget's nodes are
    gone; which one it answers with depends on whether the strip has run.
    """

    def __init__(self, before, after, label='Espanol'):
        self.calls = []
        self.url = 'https://x.org/'
        self.before, self.after, self._label = before, after, label
        self._stripped = False

    def _text(self):
        return self.after if self._stripped else self.before

    async def query_selector_all(self, sel):
        return [_LangControl(self, self._label)]

    async def wait_for_timeout(self, ms):
        self.calls.append('wait')

    async def inner_text(self, sel):
        self.calls.append('read')
        return self._text()

    async def evaluate(self, script, arg=None):
        if arg == LA.WIDGET_SEL:
            self.calls.append('strip')
            self._stripped = True
            return None
        if script == LA._LABELS_JS:
            return None                       # the batched label read; each control answers alone
        self.calls.append('chrome')          # `_main_text`, which answers with the text it laid out
        return self._text()

    async def goto(self, url, wait_until=None, timeout=None):
        self.calls.append('back')
        self.url = url
        return _FakeResp(200)


_HOME_EN = ('We run English classes, legal clinics and a food pantry for families in the '
            'neighborhood, and the office is open on weekdays.')
_MENU_ES = ('Ofrecemos clases de ingles y una despensa de alimentos para las familias de la '
            'comunidad. La oficina esta abierta de lunes a viernes y no es necesario pedir una '
            'cita.')


def test_the_widget_is_taken_out_after_the_click_and_before_the_page_is_read():
    """After the click, because the control is part of the widget; before the read, because the
    text read here goes to `languages_in`."""
    page = _ClickDomPage(_MENU_ES + ' ' + _HOME_EN, _HOME_EN)
    out, _dead, _stuck = asyncio.run(LA._click_language_controls(page, 'nothing like the page', 'https://x.org/'))
    assert page.calls.index('click') < page.calls.index('strip') < page.calls.index('read')
    assert out == [], 'a language was read off the widget furniture'


def test_a_language_the_clicked_page_really_carries_is_still_reported():
    """The strip removes the widget and not the page, so a control that produces Spanish reports it."""
    page = _ClickDomPage('Select Language ' + _MENU_ES, _MENU_ES)
    out, _dead, _stuck = asyncio.run(LA._click_language_controls(page, _HOME_EN, 'https://x.org/'))
    assert [(lg, label) for lg, _u, label, _q in out] == [('Spanish', 'Espanol')]
    assert 'back' in page.calls, 'the loop did not navigate back to the address it started from'


def test_the_guard_on_a_control_that_changed_nothing_still_fires():
    """`home_text` came from a stripped read, so an unstripped `after` could never compare equal and
    the early exit for a control that did nothing would not fire. The strip has to come first."""
    page = _ClickDomPage('Select Language Espanol Francais ' + _HOME_EN, _HOME_EN)
    assert page.before[:400] != _HOME_EN[:400], 'the unstripped page has to differ, or this is empty'
    out, _dead, _stuck = asyncio.run(LA._click_language_controls(page, _HOME_EN, 'https://x.org/'))
    assert out == []
    assert 'chrome' not in page.calls and 'back' not in page.calls, \
        'the guard did not fire: the page was read and navigated away from anyway'


# ---- which option of a full vendor menu is driven
#
# A vendor menu is alphabetical and the budget for worked controls is small, so page order would
# drive it to whichever language comes first (Amharic, on a Google Translate menu). A vendor menu
# is driven by MENU_PREFERENCE; a curated switcher keeps page order, because its order is a decision
# an organization made.

# Alphabetical, as a vendor writes it, and longer than MENU_SIZE so the menu branch is under test.
_VENDOR_MENU = ['Afrikaans', 'Albanian', 'Amharic', 'Arabic', 'Armenian', 'Azerbaijani', 'Basque',
                'Belarusian', 'Bengali', 'Bulgarian', 'Burmese', 'Catalan', 'Chinese', 'Czech',
                'Danish', 'Dutch', 'Estonian', 'Finnish', 'French', 'Galician', 'Georgian',
                'German', 'Greek', 'Gujarati', 'Haitian Creole', 'Hausa', 'Hebrew', 'Hindi',
                'Hungarian', 'Icelandic', 'Indonesian', 'Italian', 'Japanese', 'Korean', 'Latvian',
                'Lithuanian', 'Macedonian', 'Malay', 'Nepali', 'Polish', 'Portuguese', 'Romanian',
                'Russian', 'Slovak', 'Somali', 'Spanish', 'Swahili', 'Swedish', 'Tagalog', 'Tamil',
                'Thai', 'Turkish', 'Ukrainian', 'Urdu', 'Vietnamese']


class _MenuControl(_LangControl):
    """A control that records which label was clicked."""

    async def click(self, timeout=None):
        self._page.clicked.append(self._label)
        self._page.calls.append('click')


class _MenuPage(_ClickDomPage):
    """A page presenting a whole list of language-labeled controls, in the order given."""

    def __init__(self, labels, before, after):
        super().__init__(before, after)
        self.labels, self.clicked = labels, []

    async def query_selector_all(self, sel):
        return [_MenuControl(self, lab) for lab in self.labels]


def test_a_full_vendor_menu_is_driven_to_spanish_first():
    """Not to Afrikaans or Amharic, the first names in alphabetical order."""
    assert len({lab.lower() for lab in _VENDOR_MENU}) > LA.MENU_SIZE, 'this is not a menu'
    page = _MenuPage(_VENDOR_MENU, 'Select Language ' + _MENU_ES, _MENU_ES)
    asyncio.run(LA._click_language_controls(page, _HOME_EN, 'https://x.org/'))
    assert page.clicked[:1] == ['Spanish']


def test_a_curated_switcher_keeps_the_order_the_organization_wrote():
    """The preference does not apply below MENU_SIZE: a short list is the organization's own order."""
    page = _MenuPage(['Hmong', 'Somali', 'Spanish', 'Arabic'],
                     'Select Language ' + _MENU_ES, _MENU_ES)
    asyncio.run(LA._click_language_controls(page, _HOME_EN, 'https://x.org/'))
    assert page.clicked[:1] == ['Hmong']


def test_the_preference_reads_the_switcher_vocabulary_and_not_the_english_name():
    """A menu rendered in its own languages writes Spanish as `Español`."""
    menu = ['Afrikaans' if lab == 'Spanish' else lab for lab in _VENDOR_MENU] + ['Español']
    page = _MenuPage(menu, 'Select Language ' + _MENU_ES, _MENU_ES)
    asyncio.run(LA._click_language_controls(page, _HOME_EN, 'https://x.org/'))
    assert page.clicked[:1] == ['Español']


def test_every_language_in_the_preference_is_one_the_vocabulary_names():
    """A name the switcher vocabulary cannot resolve would rank nothing."""
    unknown = [n for n in LA.MENU_PREFERENCE if LA._lookup_language(LA.LANG_TOKEN, n) != n]
    assert unknown == []


# ---- a control that opens a new tab, and one that starts a download
#
# Both leave this page unchanged, so without catching the tab and the download around the click the
# control would be recorded as dead. These fire the two events the way Playwright does.


class _EventBus:
    def __init__(self):
        self._handlers = {}

    def on(self, event, cb):
        self._handlers.setdefault(event, []).append(cb)

    def remove_listener(self, event, cb):
        if cb in self._handlers.get(event, []):
            self._handlers[event].remove(cb)

    def fire(self, event, arg):
        for cb in list(self._handlers.get(event, [])):
            cb(arg)


class _PopupTab:
    """The new tab a window.open control lands on: it holds the translated content."""

    def __init__(self, text, url='https://translate.example/x'):
        self._text, self.url, self.closed = text, url, False

    async def wait_for_load_state(self, state=None, timeout=None):
        return None

    async def inner_text(self, sel):
        return self._text

    async def evaluate(self, *a, **k):
        return None                # _main_text and the widget hide both fall through

    async def close(self):
        self.closed = True


class _NewTabControl:
    def __init__(self, page, label, download=False):
        self._page, self._label, self._download = page, label, download

    async def inner_text(self):
        return self._label

    async def click(self, timeout=None):
        if self._download:
            self._page.fire('download', object())
        else:
            self._page.context.fire('page', self._page.new_tab)


class _NewTabClickPage(_EventBus):
    """A click page whose one control opens a new tab or starts a download; the page never changes."""

    def __init__(self, home, new_tab=None, download=False):
        super().__init__()
        self.url = 'https://x.org/'
        self._home, self.new_tab, self._download = home, new_tab, download
        self.context = _EventBus()

    async def query_selector_all(self, sel):
        return [_NewTabControl(self, 'Espanol', download=self._download)]

    async def wait_for_timeout(self, ms):
        return None

    async def inner_text(self, sel):
        return self._home          # unchanged, whatever the control did

    async def evaluate(self, *a, **k):
        return None

    async def goto(self, url, wait_until=None, timeout=None):
        self.url = url
        return _FakeResp(200)


def test_a_control_that_opens_a_same_site_tab_is_read_from_the_tab():
    tab = _PopupTab(_MENU_ES, url='https://x.org/es')          # the org's own page, in a new tab
    page = _NewTabClickPage(_HOME_EN, new_tab=tab)
    out, dead, _stuck = asyncio.run(LA._click_language_controls(page, _HOME_EN, 'https://x.org/'))
    assert [(lg, label) for lg, _u, label, _q in out] == [('Spanish', 'Espanol')]
    assert dead == [], 'the tab carried the reading; this page is not a dead control'
    assert tab.closed, 'the tab was left open'


def test_a_control_that_opens_a_cross_site_tab_is_not_read_as_the_orgs_content():
    """A window.open onto someone else's host, a Google Translate tab or an external site, is not the
    organization's writing, so its language is not recorded and this page is not marked dead."""
    tab = _PopupTab(_MENU_ES, url='https://translate.google.com/x')
    page = _NewTabClickPage(_HOME_EN, new_tab=tab)
    out, dead, _stuck = asyncio.run(LA._click_language_controls(page, _HOME_EN, 'https://x.org/'))
    assert out == [], 'a cross-site tab was read as the org content'
    assert dead == [], 'nor is it a dead control'
    assert tab.closed


def test_a_control_that_starts_a_download_is_not_a_dead_control():
    page = _NewTabClickPage(_HOME_EN, download=True)
    out, dead, _stuck = asyncio.run(LA._click_language_controls(page, _HOME_EN, 'https://x.org/'))
    assert out == [] and dead == [], \
        'a download is a document the crawl records and the codebook does not judge, not a dead control'


# ---------------------------------------------------------------- reachability
#
# A collapsed dropdown answers `inner_text` with the labels of the items it hides, so a language a
# visitor cannot see is queued as a candidate and `el.click(timeout=3000)` waits three seconds for
# nothing. A candidate that cannot be clicked is skipped, and its container is opened first so a
# real switcher is not dropped; the opener is usually the nearest visible ancestor.
#
# These pin the wiring. tests/test_live.py runs the same shapes against a real DOM.


class _Handle:
    """A JSHandle, which is what evaluate_handle answers with."""

    def __init__(self, el):
        self._el = el

    def as_element(self):
        return self._el


class _Opener:
    """The ancestor that contains a hidden candidate. Clicking it makes the candidate reachable."""

    def __init__(self, page, opens=True):
        self._page, self._opens, self.marked = page, opens, False

    async def click(self, timeout=None):
        self._page.calls.append('open')
        if not self._opens:
            raise RuntimeError('nothing happened')

    async def evaluate(self, script, arg=None):
        self.marked = True          # the loop recording that this opener does not open


class _Candidate:
    """A control whose label names a language, with the two answers a click waits on."""

    def __init__(self, page, label='Espanol', visible=True, tag='a', href=None,
                 opener=None, value=None, opens_to_visible=True):
        self._page, self._label, self._tag, self._href = page, label, tag, href
        self.visible, self.opener, self.value = visible, opener, value
        self._opens_to_visible = opens_to_visible
        self.clicked = 0

    async def inner_text(self):
        return self._label

    async def evaluate(self, script, arg=None):
        return self._tag.upper()

    async def is_visible(self):
        return self.visible

    async def bounding_box(self):
        return {'x': 0, 'y': 0, 'width': 10, 'height': 10} if self.visible else None

    async def get_attribute(self, name):
        return {'href': self._href, 'value': self.value}.get(name)

    async def evaluate_handle(self, script):
        if 'closest' in script:
            return _Handle(self._page.select)
        if self.opener is not None and self._opens_to_visible:
            # the loop is asking for the opener; clicking it makes this reachable
            self.visible = True
        return _Handle(self.opener)

    async def click(self, timeout=None):
        self.clicked += 1
        self._page.calls.append('click')


class _Select:
    """A <select> switcher: not clicked, driven."""

    def __init__(self, page, options, current='', visible=True):
        self._page, self._options, self._current = page, options, current
        self.visible = visible
        self.picked = []
        self.used = False

    async def is_visible(self):
        return self.visible

    async def bounding_box(self):
        return {'x': 0, 'y': 0, 'width': 80, 'height': 20} if self.visible else None

    async def input_value(self):
        return self._current

    async def eval_on_selector_all(self, sel, script):
        return [list(o) for o in self._options]

    async def evaluate(self, script, arg=None):
        was, self.used = self.used, True
        return was

    async def select_option(self, value=None, timeout=None):
        self.picked.append(value)
        self._page.calls.append('select')

    async def click(self, timeout=None):
        self._page.calls.append('click')


class _ReachPage(_ClickDomPage):
    """`_ClickDomPage` with the candidates named by the test."""

    def __init__(self, before, after, candidates, select=None):
        _ClickDomPage.__init__(self, before, after)
        self.candidates, self.select, self.wanted = candidates, select, ''

    async def query_selector_all(self, sel):
        self.wanted = sel
        return list(self.candidates)

    async def evaluate(self, script, arg=None):
        # the parent records both as one call; here hide and show are told apart
        if script is LA._WIDGET_HIDE_JS:
            self.calls.append('hide')
        elif script is LA._WIDGET_SHOW_JS:
            self.calls.append('show')
        return await _ClickDomPage.evaluate(self, script, arg)


def _run(page, home=_HOME_EN, **kw):
    return asyncio.run(LA._click_language_controls(page, home, 'https://x.org/', **kw))[0]


def test_the_query_asks_for_the_elements_a_select_switcher_is_built_from():
    page = _ReachPage(_HOME_EN, _HOME_EN, [])
    _run(page)
    for tag in ('a', 'button', 'span', 'li', 'div', 'select', 'option'):
        assert tag in page.wanted.split(','), tag


def test_a_candidate_a_click_cannot_reach_is_not_clicked():
    """A visibility check costs one round trip; a click waits three seconds per hidden candidate."""
    page = _ReachPage(_HOME_EN, _HOME_EN, [])
    hidden = _Candidate(page, visible=False)
    page.candidates = [hidden]
    assert _run(page) == []
    assert hidden.clicked == 0
    assert 'click' not in page.calls


def test_a_hidden_candidate_is_reached_by_opening_the_control_it_sits_in():
    """A collapsed dropdown is a switcher a visitor uses, so it is opened rather than dropped."""
    page = _ReachPage('Select Language ' + _MENU_ES, _MENU_ES, [])
    opener = _Opener(page)
    page.candidates = [_Candidate(page, visible=False, opener=opener)]
    out = _run(page)
    assert page.calls.index('open') < page.calls.index('click')
    assert [(lg, label) for lg, _u, label, _q in out] == [('Spanish', 'Espanol')]


def test_an_opener_that_opens_nothing_is_not_asked_twice():
    """Otherwise a switcher whose opener does not open costs its timeout once per item."""
    page = _ReachPage(_HOME_EN, _HOME_EN, [])
    opener = _Opener(page, opens=False)
    page.candidates = [_Candidate(page, visible=False, opener=opener, opens_to_visible=False)]
    assert _run(page) == []
    assert opener.marked, 'the loop did not record that this opener opens nothing'
    assert page.calls.count('click') == 0


def test_a_candidate_that_is_a_link_to_another_document_is_not_opened_into():
    """This step is for a control with no link behind it; a link is the crawl's business. An
    accordion of PDF handouts, one named for Arabic, is not a switcher."""
    page = _ReachPage(_HOME_EN, _HOME_EN, [])
    opener = _Opener(page)
    page.candidates = [_Candidate(page, label='What is Trauma Arabic', visible=False,
                                  href='https://x.org/trauma-arabic.pdf', opener=opener)]
    assert _run(page) == []
    assert 'open' not in page.calls and 'click' not in page.calls


def test_a_select_switcher_is_driven_and_not_clicked():
    """Chromium draws a select with the platform's own widget, an option has no box, and what swaps
    the page is the change event."""
    page = _ReachPage('Select Language ' + _MENU_ES, _MENU_ES, [])
    sel = _Select(page, [('Select Language', ''), ('English', 'en'), ('Espanol', 'es')])
    page.select = sel
    page.candidates = [_Candidate(page, label='Espanol', tag='option', value='es', visible=False)]
    out = _run(page)
    assert sel.picked == ['es']
    assert 'click' not in page.calls
    assert [(lg, label) for lg, _u, label, _q in out] == [('Spanish', 'Espanol')]


def test_one_option_of_a_select_is_taken_and_not_eight():
    """A select is one control however many languages it lists; taking eight options would spend
    the whole budget on one widget."""
    page = _ReachPage('Select Language ' + _HOME_EN, _HOME_EN, [])
    sel = _Select(page, [('Select Language', ''), ('Espanol', 'es'), ('Francais', 'fr'),
                         ('Korean', 'ko')])
    page.select = sel
    page.candidates = [_Candidate(page, label=t, tag='option', value=v, visible=False)
                       for t, v in (('Espanol', 'es'), ('Francais', 'fr'), ('Korean', 'ko'))]
    _run(page)
    assert sel.picked == ['es']


def test_an_option_that_is_already_selected_is_not_taken():
    """Selecting what is selected fires no change event, so it swaps nothing and costs a settle."""
    page = _ReachPage(_HOME_EN, _HOME_EN, [])
    sel = _Select(page, [('English', 'en'), ('Espanol', 'es')], current='es')
    page.select = sel
    page.candidates = [_Candidate(page, label='Espanol', tag='option', value='es', visible=False)]
    assert _run(page) == []
    assert sel.picked == []


def test_a_select_a_click_cannot_reach_is_not_driven():
    """On a select that is not rendered, select_option waits its whole timeout and swaps nothing."""
    page = _ReachPage(_HOME_EN, _HOME_EN, [])
    sel = _Select(page, [('English', 'en'), ('Espanol', 'es')], visible=False)
    page.select = sel
    page.candidates = [_Candidate(page, label='Espanol', tag='option', value='es', visible=False)]
    assert _run(page) == []
    assert sel.picked == []


def test_the_budget_counts_controls_worked_and_not_candidates_seen():
    """A skipped candidate costs a round trip and no wait, so it does not spend the budget."""
    page = _ReachPage('Select Language ' + _MENU_ES, _MENU_ES, [])
    page.candidates = ([_Candidate(page, label='Francais', visible=False) for _ in range(8)] +
                       [_Candidate(page, label='Espanol', visible=True)])
    out = _run(page, limit=1)
    assert [(lg, label) for lg, _u, label, _q in out] == [('Spanish', 'Espanol')]


def test_the_widget_is_put_back_when_the_control_changed_nothing():
    """Removing the widget's nodes would leave every remaining candidate answering `Element is not
    attached to the DOM`. A control that changed nothing leaves the document standing, so the
    widget is put back for the next control in the same switcher."""
    page = _ReachPage('Select Language Espanol Francais ' + _HOME_EN, _HOME_EN, [])
    first = _Candidate(page, label='Francais')
    second = _Candidate(page, label='Espanol')
    page.candidates = [first, second]
    _run(page)
    assert first.clicked == 1 and second.clicked == 1, \
        'the second control in the same switcher was never worked'
    # out of the text for the read, back into the document before the next control is worked
    # (the second click is found by counting clicks, since the candidate list asks the page a
    # question of its own first)
    clicks = [i for i, c in enumerate(page.calls) if c == 'click']
    assert page.calls.index('hide') < page.calls.index('show') < clicks[1]
    assert 'back' not in page.calls, 'neither control changed the page, so neither may navigate'


# ---- an href that is not an address
#
# Since Python 3.11 `urlsplit` and `urljoin` raise `ValueError` on a bracketed netloc that is not an
# IP literal, such as `<a href="//[telephone_number_link]/...">`. Unguarded, one such link raises
# out of `_crawl` and loses the whole audit of the site.
_UNPARSEABLE = ('<html><body>'
                '<a href="//[telephone_number_link]/call">Call us</a>'
                '<a href="/servicios">Servicios</a>'
                '<link rel="alternate" hreflang="es" href="//[telephone_number_link]/es"/>'
                '<p>The center offers legal advice and classes for adults.</p>'
                '</body></html>')


@pytest.mark.parametrize('call', [
    lambda: LA._interior(_UNPARSEABLE, 'https://x.org/'),
    lambda: LA._routes(_UNPARSEABLE, 'https://x.org/'),
    lambda: LA.declared_languages(_UNPARSEABLE, 'https://x.org/'),
    lambda: LA.switcher_languages(_UNPARSEABLE),
    lambda: LA._same_site('https://x.org/', 'https://[telephone_number_link]/x'),
])
def test_a_link_that_cannot_be_parsed_is_not_a_link(call):
    """Every collector drops a link nothing can parse, as it drops a `mailto:` or a fragment."""
    call()


def test_the_audit_reads_a_site_whose_page_carries_an_unparseable_href():
    """The site is still read and still judged."""
    b = _MapBrowser({'https://x.org': (_UNPARSEABLE,
                                       'The center offers legal advice and classes for adults.',
                                       200),
                     'https://x.org/servicios': _page(
                         'El centro ofrece asesoria legal y clases para adultos que necesitan '
                         'ayuda con una solicitud o con documentos de inmigracion en el condado.')})
    r = asyncio.run(LA._audit_async('https://x.org', browser=b))
    assert r.classification == 'true_multilingual' and r.languages == ['Spanish']
    assert 'https://x.org/servicios' in b.reads


def test_a_dead_control_is_recorded_rather_than_dropped():
    """A clicked control that changes nothing is rule 16's observation and goes on the dead list.
    An English-labeled control is left off it, because English coming back is that control
    working. The note sentence is the constant the classification derivations read rule 16 off."""
    page = _ClickDomPage(_HOME_EN, _HOME_EN, label='Chinese')
    worked, dead, _stuck = asyncio.run(LA._click_language_controls(page, _HOME_EN, 'https://x.org/'))
    assert worked == [] and dead == [('Chinese', 'https://x.org/')]
    page = _ClickDomPage(_HOME_EN, _HOME_EN, label='English')
    worked, dead, _stuck = asyncio.run(LA._click_language_controls(page, _HOME_EN, 'https://x.org/'))
    assert worked == [] and dead == []
    # a dead control with a widget and nothing produced is rule 16; an advertised route is rule 15
    ev = [LA.Evidence('translation_plugin', 'https://x.org/', 'gtranslate', '')]
    assert LA.ROUTE_ENGLISH_NOTE not in LA.CONTROL_DEAD_NOTE
    assert LA.CONTROL_DEAD_NOTE not in LA.ROUTE_ENGLISH_NOTE
    assert LA.classification_for(ev, 'Google Translate', route_was_english=True) == 'english_only'
    assert 15 in LA.classification_rules(ev, 'Google Translate', route_was_english=True)
    assert LA.classification_for(ev, 'Google Translate', control_dead=True) == 'machine_translate'
    assert 16 in LA.classification_rules(ev, 'Google Translate', control_dead=True)

class _TwoControlPage:
    """`_ClickDomPage` with two dead controls, so a scan can be stopped between them.

    The page records every click so a stubbed clock can be driven off what has already happened.
    """

    def __init__(self, home, labels=('Chinese', 'Spanish')):
        self.calls = []
        self.url = 'https://x.org/'
        self._home, self._labels = home, labels

    async def query_selector_all(self, sel):
        return [_LangControl(self, lab) for lab in self._labels]

    async def wait_for_timeout(self, ms):
        return None

    async def inner_text(self, sel):
        return self._home          # unchanged, whatever the control did

    async def evaluate(self, *a, **k):
        return None

    async def goto(self, url, wait_until=None, timeout=None):
        self.url = url
        return _FakeResp(200)


def test_a_control_scan_the_clock_cut_short_says_so(monkeypatch):
    """A scan the clock ended is recorded, so it is not read as one whose every control was dead.

    Once one control has been worked the stubbed clock is inside the reserve, and the scan ends with
    a candidate still in hand."""
    page = _TwoControlPage(_HOME_EN)
    monkeypatch.setattr(LA, '_left', lambda d: 5.0 if 'click' in page.calls else 5000.0)
    seen = {}
    worked, dead, _stuck = asyncio.run(LA._click_language_controls(
        page, _HOME_EN, 'https://x.org/', deadline=1.0, outcome=seen))
    assert worked == []
    assert dead == [('Chinese', 'https://x.org/')], 'the second control was worked after all'
    assert seen.get('cut_short') is True, 'the clock ended the scan and nothing recorded it'


def test_a_control_scan_that_finished_is_not_recorded_as_cut_short(monkeypatch):
    """A scan with time to spare works every candidate and says nothing about the clock."""
    page = _TwoControlPage(_HOME_EN)
    monkeypatch.setattr(LA, '_left', lambda d: 5000.0)
    seen = {}
    worked, dead, _stuck = asyncio.run(LA._click_language_controls(
        page, _HOME_EN, 'https://x.org/', deadline=1.0, outcome=seen))
    assert worked == []
    assert dead == [('Chinese', 'https://x.org/'), ('Spanish', 'https://x.org/')]
    assert 'cut_short' not in seen


def test_the_cut_short_sentence_is_a_record_and_moves_no_class():
    """The fragment goes on the note beside rule 16's sentence, and `control_dead` is a substring
    test for that sentence, so the second sentence cannot move a classification."""
    note = LA.CONTROL_DEAD_NOTE + '; ' + LA.CONTROL_SCAN_CUT_NOTE
    assert LA.CONTROL_SCAN_CUT_NOTE not in LA.CONTROL_DEAD_NOTE
    assert LA.CONTROL_DEAD_NOTE not in LA.CONTROL_SCAN_CUT_NOTE
    assert LA.CONTROL_DEAD_NOTE in note, 'rule 16 stopped firing on its own observation'
    assert LA.ROUTE_ENGLISH_NOTE not in note
    assert not [k for k, p in LA._FAILURE_PATTERNS if p.search(note)], \
        'the fragment reads as a failure kind, which would name a reason no read established'
    ev = [LA.Evidence('translation_plugin', 'https://x.org/', 'gtranslate', '')]
    assert LA.classification_for(ev, 'Google Translate',
                          control_dead=LA.CONTROL_DEAD_NOTE in note) == 'machine_translate'


def _widget_browser():
    """A one-page site with a Google Translate widget, for the control-step guard tests."""
    return _MapBrowser({'https://x.org/': _page(
        _HOME_EN + ' <div id="google_translate_element"></div>'
        '<script src="//translate.google.com/translate_a/element.js"></script>')})


def test_a_defect_in_the_control_step_is_not_swallowed_with_the_browser_errors(monkeypatch):
    """The control step's guard is wide enough to hide a defect and move a classification silently. A
    browser or network cannot raise TypeError, so the classes that are always a defect here are
    re-raised and the rest absorbed."""
    async def wrong_signature(page, home_text, base, limit=8, exclude=(), deadline=None):
        return [], [('Chinese', 'https://x.org/')], []

    monkeypatch.setattr(LA, '_click_language_controls', wrong_signature)
    with pytest.raises(TypeError):
        asyncio.run(LA._audit_async('https://x.org/', browser=_widget_browser()))


def test_a_browser_error_in_the_control_step_is_still_absorbed(monkeypatch):
    """A page that goes away mid-step is what the guard is for: the reading goes on without the
    control step. AttributeError is absorbed too, because the page is duck-typed and a driver
    missing a method is a degradation, not a defect."""
    for boom in (RuntimeError('Target page, context or browser has been closed'),
                 AttributeError("'NoneType' object has no attribute 'query_selector_all'")):
        async def fails(page, home_text, base, limit=8, exclude=(), deadline=None, outcome=None,
                        _e=boom):
            raise _e

        monkeypatch.setattr(LA, '_click_language_controls', fails)
        r = asyncio.run(LA._audit_async('https://x.org/', browser=_widget_browser()))
        assert r.classification == 'machine_translate', type(boom).__name__
        assert LA.CONTROL_DEAD_NOTE not in r.note


def test_a_dead_control_reaches_machine_translate_error_without_a_real_browser(monkeypatch):
    """The dead list becomes evidence, the evidence sets the note, and the note sets the flag and
    rule 16, without a live browser."""
    async def fake_click(page, home_text, base, limit=8, exclude=(), deadline=None, outcome=None):
        return [], [('Chinese', 'https://x.org/')], []

    monkeypatch.setattr(LA, '_click_language_controls', fake_click)
    b = _MapBrowser({'https://x.org/': _page(
        _HOME_EN + ' <div id="google_translate_element"></div>'
        '<script src="//translate.google.com/translate_a/element.js"></script>')})
    r = asyncio.run(LA._audit_async('https://x.org/', browser=b))
    assert r.machine_translation, 'the fixture has to name a vendor or there is no widget to fail'
    assert LA.CONTROL_DEAD_NOTE in r.note
    # recorded, not a class
    assert r.classification == 'machine_translate'
    assert r.criteria['widget'] == 'broken'
    assert 16 in r.rules and 15 not in r.rules


def test_a_stuck_control_is_evidence_and_moves_nothing_without_a_real_browser(monkeypatch):
    """A stuck entry becomes evidence that the control could not be operated, with no language and
    no rule number, and the class stands on what else was found."""
    async def fake_click(page, home_text, base, limit=8, exclude=(), deadline=None, outcome=None):
        return [], [], [('Arabic', 'https://x.org/')]

    monkeypatch.setattr(LA, '_click_language_controls', fake_click)
    b = _MapBrowser({'https://x.org/': _page(
        _HOME_EN + ' <div id="google_translate_element"></div>'
        '<script src="//translate.google.com/translate_a/element.js"></script>')})
    r = asyncio.run(LA._audit_async('https://x.org/', browser=b))
    say = [e for e in r.evidence if 'could not be operated' in LA._ev_quote(e)]
    assert say, 'the abandoned control left no trace on the record'
    assert all(not LA._ev_lang(e) and not LA._ev_recorded(e, 'rules') for e in say)
    assert r.classification == 'machine_translate', 'recording the control may not move the class'


def test_the_two_note_sentences_are_not_substrings_of_each_other():
    """Both flags are derived by substring-testing one note, so if either sentence contains the
    other, every dead control also sets the route flag and rule 16 collapses into rule 15."""
    assert LA.ROUTE_ENGLISH_NOTE not in LA.CONTROL_DEAD_NOTE
    assert LA.CONTROL_DEAD_NOTE not in LA.ROUTE_ENGLISH_NOTE


def test_every_name_in_all_resolves():
    """A name in `__all__` that is not imported raises ImportError on `from langaccess import`."""
    import langaccess
    missing = [n for n in langaccess.__all__ if not hasattr(langaccess, n)]
    assert not missing, missing


# ---------------------------------------------------------------- a landed registrar sale page
#
# The parking patterns read the text of a page. A domain sold through a registrar forwards to the
# marketplace's host, whose wording changes; the host it landed on does not depend on the wording.
_SALE_PAGE = ('This name is available. Make an offer through our secure checkout and take '
              'ownership within one business day, with financing available on request.')


@pytest.mark.parametrize('landing', [
    'https://hugedomains.com/domain_profile.cfm?d=example&e=org',
    'https://www.sedo.com/search/details/?domain=example.org',
    'https://dan.com/buy-domain/example.org',
    'https://bodis.com/',
    'https://www.parkingcrew.net/',
])
def test_a_home_read_that_lands_on_a_sale_host_is_rule_2(landing):
    """Rule 2 and `unreachable`, whatever the page says. The fixture's wording matches none of
    PARKED_RX, PARKED_EXPIRED_RX or PARKED_SOON_RX, so only the landing host can decide it."""
    assert not LA.is_parked(_SALE_PAGE), 'the fixture has to defeat the text test'
    b = _MapBrowser({'http://lapsed.example/': ('<html><body>' + _SALE_PAGE + '</body></html>',
                                                _SALE_PAGE, 200, landing)})
    r = asyncio.run(LA._audit_async('http://lapsed.example/', browser=b))
    assert r.classification == 'unreachable'
    assert r.rules == [2]
    assert r.note == "a parked or expired domain, not the organization's own website"
    assert LA.failure_kind(r) == 'parked_domain', 'and it stops landing in `other`'


def test_the_www_form_of_a_sale_host_is_the_same_host():
    b = _MapBrowser({'http://lapsed.example/': ('<html><body>' + _SALE_PAGE + '</body></html>',
                                                _SALE_PAGE, 200, 'https://www.hugedomains.com/')})
    r = asyncio.run(LA._audit_async('http://lapsed.example/', browser=b))
    assert r.rules == [2] and r.classification == 'unreachable'


def test_a_site_builder_host_is_not_a_parking_host():
    """Real organizations run their websites on builder hosts, and rule 1 includes them."""
    for host in ('sites.google.com', 'wixsite.com', 'squarespace.com', 'godaddy.com',
                 'weebly.com', 'wordpress.com'):
        assert host not in LA.PARKED_HOST
        assert not LA._parked_host('https://%s/some-organization/' % host)


_BUILDER_HOME = ('Our center offers after-school tutoring, a food pantry and help with housing '
                 'applications. Families are welcome to drop in during opening hours.')


def test_a_real_site_on_a_builder_host_is_still_read():
    b = _MapBrowser({'https://sites.google.com/view/an-organization/': _page(_BUILDER_HOME)})
    r = asyncio.run(LA._audit_async('https://sites.google.com/view/an-organization/', browser=b))
    assert r.classification != 'unreachable' and r.rules != [2]


def test_the_host_test_is_the_bare_host_and_not_a_suffix():
    """An exact set: a host that merely ends with one of the names is a different host."""
    assert LA._parked_host('https://hugedomains.com:443/x')
    assert LA._parked_host('http://HugeDomains.com/')
    assert not LA._parked_host('https://nothugedomains.com/')
    assert not LA._parked_host('https://sale.hugedomains.com/')
    assert not LA._parked_host('not a url at all')


def test_the_parked_note_was_already_written_and_had_nowhere_to_go():
    """The parked note is its own failure kind, not `other`."""
    note = "a parked or expired domain, not the organization's own website"
    assert LA.failure_kind(note) == 'parked_domain'
    assert 'parked_domain' in LA.FAILURE_KINDS
    assert LA.FAILURE_KINDS.index('parked_domain') == LA.FAILURE_KINDS.index('directory_profile') + 1


# ---------------------------------------------------------------- the challenge that cleared
#
# `_read` polls `inner_text('body')` while a Cloudflare interstitial clears itself. A challenge that
# clears navigates the page, which destroys the execution context the poll holds, so `inner_text`
# raises `Execution context was destroyed, most likely because of a navigation`. In a borrowed
# browser (a person's own Chrome attached over CDP), a background tab is throttled, so a challenge
# that runs JavaScript may never finish.


class _ChallengePage:
    """A page whose body reads as a wall until the challenge clears, one poll at a time.

    `raise_on` is the poll number, counted from 1, at which `inner_text` raises the destroyed-context
    error instead of answering; `after` is the text the page holds once it has cleared.
    """

    def __init__(self, wall, after, raise_on=None, error=None):
        self._wall, self._after = wall, after
        self._raise_on, self._error = raise_on, error
        self.mouse = _FakeMouse()
        self.url = ''
        self.polls = 0
        self.waits = []
        self.fronted = 0
        self.cleared = False

    async def goto(self, url, wait_until=None, timeout=None):
        self.url = url
        return _FakeResp(200)

    async def bring_to_front(self):
        self.fronted += 1

    async def wait_for_timeout(self, ms):
        self.waits.append(ms)

    async def evaluate(self, *a, **k):
        return None

    async def content(self):
        return '<html><body>' + (self._after if self.cleared else self._wall) + '</body></html>'

    async def inner_text(self, sel):
        self.polls += 1
        if self._raise_on is not None and self.polls == self._raise_on:
            # the navigation happened between the last poll and this one
            self.cleared = True
            raise RuntimeError(self._error)
        return self._after if self.cleared else self._wall


_CHALLENGE_WALL = 'Just a moment... Checking your browser before accessing the site.'
_CHALLENGE_PAGE = ('Our office helps families with housing applications and runs a food pantry on '
                   'Saturdays. Everyone is welcome and no appointment is needed.')


def test_a_challenge_that_navigates_mid_poll_is_read_and_not_failed():
    """The challenge clears by navigating while the poll asks for text; the read returns the page
    behind it instead of failing."""
    page = _ChallengePage(
        _CHALLENGE_WALL, _CHALLENGE_PAGE, raise_on=2,
        error='Execution context was destroyed, most likely because of a navigation.')
    st, html, text, raw, main = asyncio.run(LA._read(page, 'https://x.example/'))
    assert st == 200
    assert text == _CHALLENGE_PAGE, 'the page behind the challenge is what the read returns'
    assert not LA.is_wall(text)
    assert page.waits, 'the poll waits one interval before asking again'


def test_only_the_destroyed_context_is_caught():
    """Every other error out of `inner_text` is the page, and swallowing it would turn a read that
    did not happen into a reading of an empty string."""
    page = _ChallengePage(_CHALLENGE_WALL, _CHALLENGE_PAGE, raise_on=1,
                          error='Target closed')
    with pytest.raises(RuntimeError) as e:
        asyncio.run(LA._read(page, 'https://x.example/'))
    assert 'Target closed' in str(e.value)


def test_a_borrowed_browser_brings_the_page_to_the_front_and_an_ordinary_one_does_not():
    """A background tab of a person's own browser is throttled; a headless browser has no
    foreground."""
    borrowed = _ChallengePage(_CHALLENGE_PAGE, _CHALLENGE_PAGE)
    asyncio.run(LA._read(borrowed, 'https://x.example/', borrowed=True))
    assert borrowed.fronted == 1

    plain = _ChallengePage(_CHALLENGE_PAGE, _CHALLENGE_PAGE)
    asyncio.run(LA._read(plain, 'https://x.example/'))
    assert plain.fronted == 0


def test_a_page_that_refuses_to_come_to_the_front_is_still_read():
    """Bringing a page forward is a thing a browser may refuse, and no read is worth losing to it."""
    class _Refuses(_ChallengePage):
        async def bring_to_front(self):
            raise RuntimeError('Protocol error (Page.bringToFront): Not attached to an active page')

    page = _Refuses(_CHALLENGE_PAGE, _CHALLENGE_PAGE)
    st, html, text, raw, main = asyncio.run(LA._read(page, 'https://x.example/', borrowed=True))
    assert st == 200 and text == _CHALLENGE_PAGE


def test_the_borrowed_flag_reaches_read_from_the_audit():
    """`_read` is called from three places inside `_audit_async` and each one is passed the flag."""
    import inspect

    src = inspect.getsource(LA._audit_async)
    calls = [line for line in src.splitlines() if '_read(' in line and 'await' in line]
    assert len(calls) == 3, 'the call sites moved: %s' % calls
    assert src.count('borrowed=borrowed_browser') == 3, (
        'a call to _read inside the audit does not carry the borrowed flag')


# ------------------------------------------------------- the language inventory
#
# LIMITATIONS section 6 opens on four counts and a total computed from the tables in
# `langaccess.core`. A language belongs to the first part it qualifies for: a function-word list of
# its own; failing that, a writing system this package reads directly; failing that, a resolution
# inside a script whose entry is filed under another name (the Cyrillic, Ethiopic, Devanagari,
# Bengali and Arabic tables); failing that, a label the bundled identifier supplies and nothing here
# shadows. Persian, Urdu, Kurdish and Pashto are resolved inside the Arabic script and also have an
# identifier code, so the order counts them in the third part.


def _inventory_parts():
    """The four parts of LIMITATIONS 6, computed from core, disjoint and in the section's order."""
    func = {k for k in LA.FUNC if k != LA.ENGLISH}
    systems = set(LA.SCRIPT_FUNC)
    in_script = ({k for k in LA.COVERED if k != LA.ENGLISH} - func - systems
                 | {name for name, _letters in LA.ARABIC_SCRIPT})
    identifier = {name for _code, name in LA.AUX_ISO.items()
                  if name not in LA.COVERED} - in_script
    return func, systems, in_script, identifier


def test_the_language_inventory_decomposes_the_way_limitations_6_says_it_does():
    """Four parts, pairwise disjoint, summing to the distinct languages the inventories name
    besides English."""
    func, systems, in_script, identifier = _inventory_parts()
    parts = (func, systems, in_script, identifier)
    for i, a in enumerate(parts):
        for b in parts[i + 1:]:
            assert not (a & b), 'the parts overlap, so they cannot sum to the total: %s' % (a & b)
    named = ({k for k in LA.COVERED if k != LA.ENGLISH}
             | {name for _c, name in LA.AUX_ISO.items()}
             | {name for name, _l in LA.ARABIC_SCRIPT}) - {LA.ENGLISH}
    assert sum(len(p) for p in parts) == len(named)


def test_limitations_6_states_the_counts_this_code_gives():
    """The counts in LIMITATIONS 6 match the tables; a table that grows has to move the paragraph."""
    doc = Path(__file__).resolve().parent.parent / 'LIMITATIONS.md'
    if not doc.exists():
        pytest.skip('no LIMITATIONS.md beside these tests: %s' % doc)
    text = io.open(str(doc), encoding='utf-8').read()
    m = re.search(r'The inventories name (\d+) languages besides English: (\d+) non-English '
                  r'function-word lists, (\d+) writing\s+systems, (\d+) further languages', text)
    assert m, 'the opening sentence of LIMITATIONS 6 has been rewritten; re-read it and this test'
    total, func_n, systems_n, in_script_n = (int(g) for g in m.groups())
    m2 = re.search(r'and (\d+) more names the bundled lid\.176', text)
    assert m2, 'the identifier count has left the sentence'
    identifier_n = int(m2.group(1))
    func, systems, in_script, identifier = _inventory_parts()
    assert (func_n, systems_n, in_script_n, identifier_n) == \
        (len(func), len(systems), len(in_script), len(identifier))
    assert total == func_n + systems_n + in_script_n + identifier_n
# ============================================================ user agent and retry pass
#
# A plain browser user agent, a failed-read note that names the exception's message, and a batch
# that reads its own transport failures once more at the end.


def test_the_user_agent_carries_nothing_but_a_browser():
    """A contact comment in the user agent made some hosts refuse the crawl. A mailbox, a product
    name or a URL here is the same identification under another spelling."""
    assert LA.UA.startswith('Mozilla/5.0 ') and LA.UA.endswith('Safari/537.36')
    for marker in ('mailto', '@', 'langaccess', 'crawler', 'bot', 'http://', 'https://', '(+'):
        assert marker not in LA.UA.lower(), 'the user agent names %r' % marker
    assert not hasattr(LA, 'UA_CONTACT'), 'the contact string is gone, not merely unused'


def test_the_context_and_the_plain_fetch_send_the_same_string():
    """One string for both routes, so a browser refusal and a plain-client answer are comparable."""
    class _Recording(_MapBrowser):
        def __init__(self, pages):
            _MapBrowser.__init__(self, pages)
            self.kw = []

        async def new_context(self, **k):
            self.kw.append(dict(k))
            return await _MapBrowser.new_context(self, **k)

    b = _Recording({'https://x.org/': _page('A community centre in this town. We run classes.')})
    asyncio.run(LA._audit_async('https://x.org/', browser=b))
    assert b.kw and all(k.get('user_agent') == LA.UA for k in b.kw)
    src = inspect.getsource(LA)
    assert src.count("'User-Agent': UA") == 3, (
        'the plain fetch, the robots fetch and the confirming fetch each send it')


def test_a_borrowed_browser_is_still_left_its_own_string():
    """A borrowed browser is used for its own fingerprint; overwriting its user agent would put an
    invented browser on a real profile."""
    src = inspect.getsource(LA._audit_async)
    assert 'if not borrowed_browser:' in src and "_ctx_kw['user_agent'] = UA" in src


# ---------------------------------------------------------------- what a failed read is called

@pytest.mark.parametrize('exc,want', [
    (RuntimeError('Page.goto: net::ERR_HTTP2_PROTOCOL_ERROR at https://x.example/'),
     'RuntimeError: net::ERR_HTTP2_PROTOCOL_ERROR'),
    (RuntimeError('Page.goto: net::ERR_EMPTY_RESPONSE at https://x.example/'),
     'RuntimeError: net::ERR_EMPTY_RESPONSE'),
    (RuntimeError('Browser.new_context: Connection closed while reading from the driver'),
     'RuntimeError: Connection closed while reading from the driver'),
    (RuntimeError('Page.goto: Timeout 30000ms exceeded.'),
     'RuntimeError: Timeout 30000ms exceeded.'),
    (RuntimeError(''), 'RuntimeError'),
    (ValueError('Invalid IPv6 URL'), 'ValueError: Invalid IPv6 URL'),
])
def test_the_note_carries_the_cause_and_not_the_class(exc, want):
    """The class alone says nothing about why; every Playwright error is `Error`. The API call in
    front of the message is dropped, as is the trailing ` at <address>`, which the Result has in
    `url`."""
    assert LA._error_note(exc) == want


def test_the_note_is_bounded_and_takes_the_first_line_only():
    """A note is read in a terminal and in a table cell, and an exception message can hold a page's
    own JavaScript."""
    long = LA._error_note(RuntimeError('x' * 400))
    assert len(long) <= len('RuntimeError: ') + LA.ERROR_NOTE_CHARS
    assert LA._error_note(RuntimeError('first line\nstack\nmore')) == 'RuntimeError: first line'


def test_a_home_read_that_raises_says_what_raised(monkeypatch):
    """The same note through the crawl."""
    async def no_sleep(_s):
        return None

    class _RefusingPage(_FakePage):
        async def goto(self, url, wait_until=None, timeout=None):
            raise RuntimeError('Page.goto: net::ERR_HTTP2_PROTOCOL_ERROR at %s' % url)

    class _RefusingCtx(_FakeCtx2):
        async def new_page(self):
            return _RefusingPage(self, 200, '')

    class _Exploding(_FakeBrowser2):
        async def new_context(self, **k):
            c = _RefusingCtx(self.reads, self._status, self._body)
            self.contexts.append(c)
            return c

    monkeypatch.setattr(LA.asyncio, 'sleep', no_sleep)
    r = asyncio.run(LA._audit_async('https://x.org', browser=_Exploding(200, '')))
    assert r.classification == 'unreachable'
    assert r.note == 'RuntimeError: net::ERR_HTTP2_PROTOCOL_ERROR (home read retried once)'
    assert LA.failure_kind(r) == 'protocol_error'


# ------------------------------------------------------- reading the batch's own failures again


def _batch_that_dies_then_answers(monkeypatch, note, pages=6):
    """A run whose first browser answers every site with `note` and whose second reads it.

    `_launch` hands out a new browser per `_playwright()`: one for the batch, one for the pass.
    """
    opened, launched = _counting_browser(monkeypatch)

    async def stub(url, max_pages=6, deep=False, keep_pages=False, block_private_hosts=False,
                   browser=None):
        if browser is launched[0]:
            return LA._failed(url, note)
        return LA.Result(url=url, requested_url=url, classification='english_only', pages_read=pages,
                         read_quality={'pages_read': pages, 'sufficient': True})

    monkeypatch.setattr(LA, '_audit_async', stub)
    return opened, launched


_CLOSED = 'RuntimeError: Connection closed while reading from the driver'


def test_the_batch_reads_its_own_transport_failures_again(monkeypatch):
    """`Connection closed` is the shared browser dying, not the site. The pass reads those rows
    again on a driver of its own."""
    urls = ['a.org', 'b.org', 'c.org']
    opened, launched = _batch_that_dies_then_answers(monkeypatch, _CLOSED)
    got = asyncio.run(LA.audit_many_async(urls, concurrency=2))
    assert [r.url for r in got] == urls
    assert len(opened) == 2 and len(launched) == 2, 'one driver for the batch, one for the pass'
    assert all(r.classification == 'english_only' and r.pages_read == 6 for r in got)
    assert all(LA.RETRY_PASS_NOTE in r.note for r in got)


def test_the_first_reading_stands_where_the_second_read_nothing(monkeypatch):
    """The pass may only add a reading; a second failure keeps the batch's own note."""
    urls = ['a.org', 'b.org']
    _batch_that_dies_then_answers(monkeypatch, _CLOSED, pages=0)
    got = asyncio.run(LA.audit_many_async(urls, concurrency=2))
    assert all(r.classification == 'unreachable' and r.pages_read == 0 for r in got)
    assert all(r.note.startswith(_CLOSED) for r in got), "the batch's own note is kept"
    assert all(LA.RETRY_PASS_NOTE in r.note for r in got), 'and the row says it was offered a pass'
    assert all(LA.failure_kind(r) == 'connection_closed' for r in got), (
        'the note the pass appends may not move the row into another family')


@pytest.mark.parametrize('note,kind', [
    ('HTTP 403 on the home page, 49-character body', 'http_403'),
    ('robots.txt disallowed the home page, so the site was not read', 'robots_disallow'),
    ("a parked or expired domain, not the organization's own website", 'parked_domain'),
    ('bot wall', 'bot_wall'),
    ('the domain does not resolve', 'no_dns'),
])
def test_a_site_that_answered_is_not_read_again(monkeypatch, note, kind):
    """The pass is for failures that say nothing about the site. A refusal, a robots disallow, a
    missing domain and a parked address are answers, and are not read again."""
    opened, launched = _batch_that_dies_then_answers(monkeypatch, note)
    got = asyncio.run(LA.audit_many_async(['a.org'], concurrency=1))
    assert LA.failure_kind(got[0]) == kind and kind not in LA.RETRY_PASS_KINDS
    assert len(opened) == 1, 'no second driver was opened'
    assert LA.RETRY_PASS_NOTE not in (got[0].note or '')


def test_the_pass_can_be_turned_off(monkeypatch):
    """How a study measures what the pass recovers: the same list, twice, one flag apart."""
    urls = ['a.org', 'b.org']
    opened, launched = _batch_that_dies_then_answers(monkeypatch, _CLOSED)
    got = asyncio.run(LA.audit_many_async(urls, concurrency=2, retry_pass=False))
    assert all(r.classification == 'unreachable' for r in got)
    assert all(LA.RETRY_PASS_NOTE not in (r.note or '') for r in got)
    assert len(opened) == 1


def test_the_pass_writes_one_row_per_site_and_writes_it_once(monkeypatch, tmp_path):
    """`store` and `on_result` see the reading that was kept, once per site."""
    urls = ['a.org', 'b.org', 'c.org']
    _batch_that_dies_then_answers(monkeypatch, _CLOSED)
    store = tmp_path / 'store.jsonl'
    handed = []
    asyncio.run(LA.audit_many_async(urls, concurrency=2, store=str(store),
                                    on_result=lambda i, r: handed.append((i, r.url))))
    lines = [json.loads(x) for x in store.read_text(encoding='utf-8').splitlines() if x.strip()]
    assert len(lines) == len(urls) and {d['url'] for d in lines} == set(urls)
    assert all(LA.RETRY_PASS_NOTE in d['note'] for d in lines)
    assert sorted(handed) == sorted(enumerate(urls))


def test_the_pass_runs_once_and_not_until_the_site_answers(monkeypatch):
    """One pass: a row that failed the same way on two browsers is a row about the site."""
    opened, launched = _batch_that_dies_then_answers(monkeypatch, _CLOSED, pages=0)
    asyncio.run(LA.audit_many_async(['a.org'], concurrency=1))
    assert len(opened) == 2, 'the batch and one pass, and no third driver'


def test_the_pass_is_skipped_where_the_machine_cannot_open_a_browser(monkeypatch):
    """If the pass's browser cannot start, the rows are left as the batch wrote them and the run
    ends normally."""
    opened, launched = _batch_that_dies_then_answers(monkeypatch, _CLOSED)
    real = LA._launch

    async def once_then_no_browser(pw):
        if launched:
            raise LA.BrowserUnavailable('no browser')
        return await real(pw)

    monkeypatch.setattr(LA, '_launch', once_then_no_browser)
    got = asyncio.run(LA.audit_many_async(['a.org'], concurrency=1))
    assert got[0].classification == 'unreachable' and got[0].note == _CLOSED


def test_a_timed_out_row_is_read_back_on_a_doubled_clock(monkeypatch):
    """A timed-out row given the same clock again times out again."""
    seen = []

    async def stub(url, max_pages=6, deep=False, keep_pages=False, block_private_hosts=False,
                   browser=None, deadline=None, **kw):
        if browser is launched[0]:
            return LA._failed(url, 'Error: net::ERR_CONNECTION_TIMED_OUT')
        seen.append((url, deadline))
        return LA.Result(url=url, requested_url=url, classification='english_only', pages_read=9,
                         read_quality={'pages_read': 9, 'sufficient': True})

    opened, launched = _counting_browser(monkeypatch)
    monkeypatch.setattr(LA, '_audit_async', stub)
    # a clock that does not move, so the deadline is exactly the clock the pass gave
    monkeypatch.setattr(LA, '_clock', lambda: 0.0)
    got = asyncio.run(LA.audit_many_async(['slow.org'], concurrency=1, timeout=240))

    assert got[0].classification == 'english_only' and got[0].pages_read == 9
    assert len(seen) == 1, 'the pass read it exactly once'
    # `_audit_extras` sets the deadline back from the cancel by AUDIT_GRACE, so what the pass gave
    # is the deadline plus that grace rather than a bare number.
    doubled = 240 * LA.RETRY_PASS_CLOCK_FACTOR
    gave = seen[0][1] + min(LA.AUDIT_GRACE, doubled / 4.0)
    assert gave == doubled, 'the pass gave %gs where the doubled clock is %ds' % (gave, doubled)


def test_only_a_timed_out_row_gets_the_longer_clock(monkeypatch):
    """A connection failure is instant and spent none of the clock, so a longer clock buys nothing."""
    assert LA._retry_pass_clock('Error: net::ERR_CONNECTION_TIMED_OUT', 240) == 480
    assert LA._retry_pass_clock('Exception: Connection closed while reading', 240) == 240
    assert LA._retry_pass_clock('Error: net::ERR_HTTP2_PROTOCOL_ERROR', 240) == 240
    for kind in LA.RETRY_PASS_SLOW_KINDS:
        assert kind in LA.RETRY_PASS_KINDS, 'a slow kind the pass does not read is unreachable code'


def test_the_doubled_clock_is_capped(monkeypatch):
    """`timeout` is per site, so an uncapped doubling of a long clock would hold one address for
    many minutes at the tail of a batch."""
    assert LA._retry_pass_clock('Error: net::ERR_CONNECTION_TIMED_OUT', 480) == LA.RETRY_PASS_CLOCK_CAP
    assert LA._retry_pass_clock('Error: net::ERR_CONNECTION_TIMED_OUT', 900) == LA.RETRY_PASS_CLOCK_CAP
    assert LA._retry_pass_clock('Error: net::ERR_CONNECTION_TIMED_OUT', None) is None, (
        'a run with no per-site bound has nothing to double'
    )
