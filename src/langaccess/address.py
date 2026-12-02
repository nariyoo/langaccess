# -*- coding: utf-8 -*-
"""Whether a string is an address this package can read, decided before a browser is started.

Everything downstream answers with a Result carrying a classification, so a string that was never an
address, such as the typo `htp://example.org`, would come back as a site that could not be reached.

A string is auditable when, after normalization, it parses to an http or https URL whose host
has at least one dot or is `localhost`, holds no whitespace, names no user and no password
before the host, and does not open with a scheme of any other kind. Everything else is a REJECTED
INPUT, which is not a reading: it produces no classification, no JSON line and no stored row, and it is
named on stderr with the reason. A scheme token followed by a colon and something that is not a
port number (`mailto:`, `tel:`, `sms:`, `javascript:`, `data:`, `file:`, `ftp:`, `about:`) is
refused, and so is userinfo.

The rule is syntactic: nothing here resolves a name or opens a socket. Whether a host exists, and
whether it is public, are checked later by `--block-private-hosts` in the audit and by
`public_http_url` in the web front end, which layers its DNS test on top of this function.
"""
import re
from urllib.parse import urlsplit

# Anything of the form scheme:// at the front, whatever the scheme. Only a string with no scheme at
# all is given https://, so a typo such as `htp://` still goes to the scheme test below.
_SCHEME = re.compile(r'^[a-zA-Z][a-zA-Z0-9+.-]*://')

# A scheme token, a colon, and something that is neither `//` nor a port number. Without this,
# `mailto:a@b.c` would become `https://mailto:a@b.c`, with userinfo `mailto:a` and host `b.c`.
#
# `localhost:8000` and `example.org:8080/x` share the shape, so the group after the colon is read
# up to the first `/`, `?` or `#` and the address is kept when that group is all digits. A host
# starting with a digit (`93.184.216.34:8080`) never matches here, because a scheme cannot.
_SCHEMELESS_COLON = re.compile(r'^([a-zA-Z][a-zA-Z0-9+.-]*):(?!//)([^/?#]*)')
_PORT = re.compile(r'^[0-9]+$')

# Named so the message can say which scheme was typed; the general rule above covers the rest.
_NON_WEB_SCHEME = frozenset((
    'mailto', 'tel', 'sms', 'javascript', 'data', 'file', 'ftp', 'about',
))

# The one dotless host accepted. Any other bare word is a search term, a local machine name or a
# typo.
_DOTLESS_HOST = 'localhost'


class AddressRejected(ValueError):
    """A string that is not an address, holding the string (to find in the input file) and why."""

    def __init__(self, raw, reason):
        self.raw = raw
        self.reason = reason
        super().__init__('%r is not a web address: %s' % (raw, reason))


def auditable_url(raw, ports=None):
    """Return the normalized address, or raise `AddressRejected` naming what is wrong with it.

    `ports` limits which port numbers are allowed, as the web front end does with (80, 443). The
    default of None allows any, because the command line accepts `localhost` and a site served on a
    development machine is rarely on port 80.

    The returned string is the normalized form, which the web endpoint fetches. The command line
    passes the string as typed to the audit, so the `url` field stays the address the run was given.
    """
    u = (raw or '')
    if not u.strip():
        raise AddressRejected(raw, 'it is empty')
    u = u.strip()
    # Checked first, so a search phrase gets a message about the space, not about schemes or hosts.
    if any(ch.isspace() for ch in u):
        raise AddressRejected(raw, 'it holds a space, and no web address does')
    if not _SCHEME.match(u):
        m = _SCHEMELESS_COLON.match(u)
        if m and not _PORT.match(m.group(2)):
            token = m.group(1).lower()
            if token in _NON_WEB_SCHEME:
                raise AddressRejected(
                    raw, 'its scheme is %r, and only http and https can be read. That is an '
                         'address of another kind, not a website' % token)
            raise AddressRejected(
                raw, 'it opens with %r and a colon, which is a scheme and not a host, and what '
                     'follows the colon is not a port number' % m.group(1))
        u = 'https://' + u
    try:
        p = urlsplit(u)
        host, port = p.hostname, p.port
    except ValueError as e:
        # An unclosed IPv6 bracket, or a port that is not a number.
        raise AddressRejected(raw, 'it cannot be read as a URL (%s)' % e)
    if p.scheme not in ('http', 'https'):
        raise AddressRejected(
            raw, 'its scheme is %r, and only http and https can be read. A scheme a letter out of '
                 'true is the usual cause' % p.scheme)
    if not host:
        raise AddressRejected(raw, 'there is no host in it')
    # No public website address contains credentials. This also catches `https://mailto:a@b.c`,
    # whose userinfo is `mailto:a`.
    if p.username is not None or p.password is not None:
        raise AddressRejected(
            raw, 'it carries a user name or a password before the host, and no public website '
                 'address does')
    if '.' not in host and host != _DOTLESS_HOST:
        raise AddressRejected(
            raw, 'its host %r holds no dot, so it names no site on the internet' % host)
    if ports is not None and port is not None and port not in ports:
        raise AddressRejected(
            raw, 'it names port %d, and only %s can be read'
                 % (port, ' and '.join(str(n) for n in ports)))
    return u
