# -*- coding: utf-8 -*-
"""Re-read the sites a clean browser could not reach, through the browser the user already trusts.

`unreachable` is mostly caused by a bot wall in front of the site, and a wall that challenges a
fresh headless Chromium seldom challenges the browser a person uses, with its own profile and
network.
Playwright attaches to that browser over the DevTools protocol, so the retry borrows it.

    # start a SEPARATE Chrome profile once, with debugging on:
    #   Windows  chrome.exe --user-data-dir=%TEMP%\\la-retry --remote-debugging-port=9222
    #   macOS    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \\
    #                --user-data-dir=/tmp/la-retry --remote-debugging-port=9222
    #   Linux    google-chrome --user-data-dir=/tmp/la-retry --remote-debugging-port=9222
    langaccess retry run.jsonl --your-browser -o retried.jsonl

A SEPARATE PROFILE. A debugging port on your everyday profile lets any local process, and any page
able to reach 127.0.0.1, read the cookies and sessions of every site you are signed in to, for as
long as the window is open. `--user-data-dir` gives the retry a profile with a real browser's
fingerprint and none of your logins. Nothing here can check which profile the browser uses.

Only the records `review.needs_human` already queues as unread are retried. Everything else is
copied through byte-identical. Every retried record has `read_with_user_browser` set true, since a
reading taken with a person's own fingerprint is a different observation from the clean-room one,
and keeps the clean reading it replaces under `clean_room_classification`.

ADDRESS GUARD. The addresses come from a file, and pointed at the user's own browser on the user's
own network an address is an instruction: `http://169.254.169.254/…` is a cloud metadata service,
`http://192.168.1.1/admin` is a router, and `--keep-pages` would write whatever came back into the
output. So the retry admits `http` and `https` on the default ports only, refuses private and
loopback hosts by handing `block_private_hosts` to every read, and counts what it refused in its
report. The clean-room audit makes that guard optional for intranet studies; borrowing somebody's
browser is not that case.
"""
import asyncio
import ipaddress
import json
import gzip
import os
from urllib.parse import urlsplit

from .address import AddressRejected, auditable_url
from .core import _audit_async, read_store
from .files import replace_atomically
from .review import unsettled_kind, UNREAD

DEFAULT_CDP = 'http://localhost:9222'
DEFAULT_TIMEOUT = 120
ALLOWED_SCHEMES = ('http', 'https')
ALLOWED_PORTS = (None, 80, 443)
# The same ports in the form `auditable_url` takes. None ("no port in the address") is left out,
# since that function tests for it itself and would otherwise print it back as a port.
_AUDITABLE_PORTS = tuple(p for p in ALLOWED_PORTS if p is not None)

START_CHROME = (
    'Start a separate Chrome profile with debugging on and leave it open:\n'
    '    Windows  chrome.exe --user-data-dir=%TEMP%\\la-retry --remote-debugging-port=9222\n'
    '    macOS    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" '
    '--user-data-dir=/tmp/la-retry --remote-debugging-port=9222\n'
    '    Linux    google-chrome --user-data-dir=/tmp/la-retry --remote-debugging-port=9222\n'
    'A separate profile carries a real browser\'s fingerprint and none of your logins.')


class BrowserNotAttached(RuntimeError):
    """No browser is listening where the retry was told to attach.

    Its own class so the command line can answer with the exit code reserved for a machine that
    cannot run a browser, not a crash.
    """


def refused(url):
    """Why this address is not one the retry will point a person's browser at, or ''.

    Read before anything is opened. Loopback and private addresses are refused by literal too, so
    a run file naming `http://127.0.0.1:9222/json/new` is stopped here and not only by the host
    guard inside the audit. The scheme, port and shape of the string are delegated to
    `auditable_url`, so the two front doors agree on what an address is (`mailto:` included).
    """
    if not url:
        return 'no address on the record'
    try:
        url = auditable_url(url, ports=_AUDITABLE_PORTS)
    except AddressRejected as e:
        return e.reason
    p = urlsplit(url)
    host = (p.hostname or '').strip('[]')
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return ''            # a name, resolved and guarded inside the audit
    # `not ip.is_global` is the test `public_http_url` uses, so the two agree on "private"; it also
    # catches shared and reserved ranges such as carrier NAT (100.64.0.0/10). The explicit flags
    # are kept for readability.
    if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
            or not ip.is_global):
        return 'the address is a private or loopback host'
    return ''


async def _attach(pw, cdp):
    """The user's running browser, or the sentence that says how to start one."""
    try:
        return await pw.chromium.connect_over_cdp(cdp)
    except Exception as e:
        raise BrowserNotAttached(
            'no browser is listening at %s.\n%s\n(%s: %s)'
            % (cdp, START_CHROME, type(e).__name__, str(e)[:120])) from e


async def retry_unreachable_async(run, cdp=DEFAULT_CDP, browser=None, timeout=DEFAULT_TIMEOUT,
                                  keep_pages=False, output=''):
    """Retry every unread record of `run` through the attached browser.

    Returns (records, report): the full run with retried records replaced in place, and the
    counts. `browser` is injectable so a test can hand in a fake; when it is None the DevTools
    attach happens here and is DETACHED at the end. The attached browser is never closed, because
    it is the user's own: `pw.stop()` disconnects, and `_audit_async` closes every context it
    opened in its own `finally`.

    `timeout` bounds each site; without it every clock guard inside the audit is inert, and one page
    with a long switcher can hold a borrowed browser for most of an hour. A site that exceeds it
    keeps its unreachable reading, with the timeout in its note.

    `output`, when given, is appended to as each retried record is read, so an interrupted run keeps
    what it read. The caller still writes the whole file at the end; the appended file is the crash
    copy, `<output>.part`.
    """
    records = list(read_store(run)) if isinstance(run, (str, bytes)) else [
        dict(r) for r in run]
    targets = [i for i, r in enumerate(records) if unsettled_kind(r) == UNREAD]
    report = {'records': len(records), 'unread': len(targets), 'retried': 0,
              'now_read': 0, 'still_unreachable': 0, 'timed_out': 0,
              'refused': [], 'moved': []}
    if not targets:
        return records, report

    part = (output + '.part') if output else ''
    # the crash copy starts EMPTY on every retry; one surviving a kill would otherwise hold two rows
    # for one record
    if part and os.path.exists(part):
        os.remove(part)
    own_attach = browser is None
    pw = None
    if own_attach:
        from playwright.async_api import async_playwright
        pw = await async_playwright().start()
        browser = await _attach(pw, cdp)
    try:
        for i in targets:
            old = records[i]
            url = old.get('url') or old.get('requested_url') or ''
            why = refused(url)
            if why:
                report['refused'].append((url, why))
                continue
            try:
                r = await asyncio.wait_for(
                    _audit_async(url, browser=browser, keep_pages=keep_pages,
                                 block_private_hosts=True, borrowed_browser=True), timeout)
            except asyncio.TimeoutError:
                report['timed_out'] += 1
                report['retried'] += 1
                report['still_unreachable'] += 1
                continue
            d = r.to_dict(with_pages=keep_pages)
            d['read_with_user_browser'] = True
            d['clean_room_classification'] = old.get('classification', '')
            for k in ('site_id',):
                if old.get(k):
                    d[k] = old[k]
            records[i] = d
            report['retried'] += 1
            if d['classification'] != 'unreachable':
                report['now_read'] += 1
                report['moved'].append((url, d['classification']))
            else:
                report['still_unreachable'] += 1
            if part:
                with open(part, 'a', encoding='utf-8') as fh:
                    fh.write(json.dumps(d, ensure_ascii=False) + '\n')
                    fh.flush()
    finally:
        if own_attach:
            await pw.stop()
    return records, report


def retry_text(report, output=''):
    """The retry as lines a person reads."""
    out = ['langaccess retry']
    add = out.append
    add('  %d records read; %d were unreachable in a clean browser' %
        (report['records'], report['unread']))
    add('  retried through your browser   %d' % report['retried'])
    add('    now read                     %d' % report['now_read'])
    add('    still unreachable            %d' % report['still_unreachable'])
    if report.get('timed_out'):
        add('      of those, timed out         %d' % report['timed_out'])
    for url, classification in report['moved']:
        add('      %s -> %s' % (url, classification))
    if report.get('refused'):
        add('  refused, never opened   %d' % len(report['refused']))
        for url, why in report['refused']:
            add('      %s   (%s)' % (url or '(no address)', why))
    if report['now_read']:
        add('  each retried record carries read_with_user_browser and keeps the clean-room '
            'classification beside the new one')
    if output:
        add('  written to %s' % output)
    return '\n'.join(out)


def write_retry(records, path):
    """The run with the retried records in place, written whole and moved into place.

    Written to a temporary beside the destination and moved into place with
    `files.replace_atomically`, which raises `ReplaceBlocked` naming the finished file when the
    move cannot be made.
    """
    tmp = path + '.tmp'
    opener = (lambda: gzip.open(tmp, 'wt', encoding='utf-8')) if str(path).endswith('.gz') \
        else (lambda: open(tmp, 'w', encoding='utf-8'))
    with opener() as fh:
        for r in records:
            fh.write(json.dumps(r, ensure_ascii=False) + '\n')
        fh.flush()
        os.fsync(fh.fileno())
    replace_atomically(tmp, path)
    part = path + '.part'
    if os.path.exists(part):
        os.remove(part)      # the crash copy did its job and is not left to confuse a later read
    return len(records)
