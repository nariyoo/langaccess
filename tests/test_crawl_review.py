# -*- coding: utf-8 -*-
"""Crawl and batch defects.

Each test names the shape that went wrong: the English tree ranked as a locale route, a sibling
language subdomain refused as another site, a malformed sitemap address raising out of the audit,
the English route of a route widget read as proof that the widget translates nothing, a failed
site with no read quality, one address read twice, and per-call settings left set for the next
call.
"""
import asyncio

from langaccess import core as LA


def test_the_english_tree_is_not_ranked_as_a_locale_route():
    en = LA._link_score('https://x.org/en/page-0', 'Page 0', '/en/page-0')
    es = LA._link_score('https://x.org/es/', '', '/es/')
    assert es == LA.LINK_SCORE_LOCALE
    assert en < LA.LINK_SCORE_LOCALE


def test_a_sibling_language_subdomain_is_the_same_site():
    assert LA._same_site('https://en.example.org/', 'https://es.example.org/servicios')
    assert not LA._same_site('https://en.example.org/', 'https://es.other.org/')
    # a parent many organizations share is somebody else's
    shared = next(iter(LA.SUFFIX_HOST))
    assert not LA._language_sibling('en.' + shared, 'es.' + shared)


def test_one_address_is_read_once():
    v = LA._variants('https://x.org')
    keys = [u.rstrip('/').lower() for u in v]
    assert len(keys) == len(set(keys))


def test_a_failed_site_has_a_read_quality():
    r = LA._failed('https://x.org/', 'timed out after 240s')
    assert r.read_quality and r.read_quality['clock_exhausted'] is True
    assert r.read_quality['sufficient'] is False
    long_note = 'x' * 180 + ' ' + LA.NO_DNS_NOTE if hasattr(LA, 'NO_DNS_NOTE') else 'x' * 300
    assert LA._failed('https://x.org/', long_note).note == long_note[:600]


def test_entry_only_does_not_outlive_its_call(monkeypatch):
    seen = []

    async def stub(url, *a, **k):
        seen.append(LA._ENTRY_ONLY.get())
        return LA.Result(url=url, classification='english_only')

    monkeypatch.setattr(LA, '_audit_async', stub)

    async def two():
        await LA.audit_async('https://a.org/', entry_only=True)
        await LA.audit_async('https://b.org/')

    asyncio.run(two())
    assert seen == [True, False]


def test_a_site_fault_does_not_replace_the_shared_browser():
    assert LA._BROWSER_GONE_RX.search('TargetClosedError: Target page, context or browser has been closed')
    assert LA._BROWSER_GONE_RX.search('RuntimeError: the browser went away')
    assert not LA._BROWSER_GONE_RX.search("ValueError: Invalid IPv6 URL")
