# -*- coding: utf-8 -*-
"""How much of a site a language covers, measured over a stored capture's own pages.

The classes say whether a language is provided; this says how far the provision goes. A site whose
Spanish is one page of fifteen and a site whose Spanish mirrors the tree both read
`true_multilingual`.

    from langaccess import depth_of, depth_run
    d = depth_of(record)             # one stored capture, from read_store or a Result with pages
    d['pages_read']                  # the denominator, the pages this capture holds
    d['pages_by_language']           # {'English': 15, 'Spanish': 3, ...}, a page counted for each
                                     # language found in its text
    d['share']                       # {'Spanish': 0.2, ...}, against pages_read
    d['against_english']             # {'Spanish': 0.2, ...}, against the English page count,
                                     # absent when no page reads as English

The measure is over the pages the capture holds, so it inherits the crawl's bounds: a 15-page
budget, the routes taken, and locale links never fetched (`read_quality['unread_locale_links']`).
A share of the read pages is not a share of the site.

A page counts for a language when `languages_in` finds that language in its text, the same reading
the classes use. A bilingual page counts for both languages.

Depth has no validation measurement, since no coder assigned one. It writes no field and changes no
reading.
"""
import collections

from .core import languages_in, read_store

ENGLISH = 'English'


def _pages(r):
    """The stored pages of one record, as {url: text}. Empty where the record kept none."""
    pages = r.get('pages') if isinstance(r, dict) else getattr(r, 'pages', None)
    if not isinstance(pages, dict):
        return {}
    out = {}
    for url, page in pages.items():
        if isinstance(page, str):
            out[url] = page
        elif isinstance(page, dict):
            text = page.get('text') or page.get('rendered') or ''
            if text:
                out[url] = text
    return out


def depth_of(record):
    """One capture's language depth, or None where the record holds no pages to measure.

    None rather than zeros, because a record without pages says nothing about depth.

    Where the record has a `languages` field, counting is restricted to those languages. The
    audit reads each page with the site's own name excluded (rule 8), which a raw re-read of the
    stored pages cannot do; without the restriction a name written in a community language would
    count on every page. A record with no `languages` field is counted unrestricted.
    """
    pages = _pages(record)
    if not pages:
        return None
    counted = record.get('languages') if isinstance(record, dict) else \
        getattr(record, 'languages', None)
    allowed = set(counted) | {ENGLISH} if counted else None
    by_lang = collections.Counter()
    for url, text in pages.items():
        for lang in languages_in(text, script_words=True):
            if allowed is None or lang in allowed:
                by_lang[lang] += 1
    n = len(pages)
    out = {
        'pages_read': n,
        'pages_by_language': dict(by_lang),
        'share': {lang: k / n for lang, k in by_lang.items()},
    }
    if allowed is None:
        out['languages_unrestricted'] = True
    english = by_lang.get(ENGLISH, 0)
    if english:
        out['against_english'] = {lang: k / english for lang, k in by_lang.items()
                                  if lang != ENGLISH}
    return out


def depth_run(run):
    """Depth for every record of a run that holds pages, keyed by url, with the skipped counted.

    `run` is a path to a JSON-lines store or an iterable of records. Records without pages are
    counted and named, never dropped silently.
    """
    records = list(read_store(run)) if isinstance(run, (str, bytes)) else list(run)
    out, skipped = {}, []
    for r in records:
        url = (r.get('url') if isinstance(r, dict) else getattr(r, 'url', '')) or ''
        d = depth_of(r)
        if d is None:
            skipped.append(url)
        else:
            out[url] = d
    return {'records': len(records), 'measured': out, 'no_pages': skipped}
