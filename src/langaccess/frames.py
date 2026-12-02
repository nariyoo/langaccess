# -*- coding: utf-8 -*-
"""A roster CSV in, a tidy table out.

`read_roster` turns a roster CSV into the `urls` and `sectors` that `audit_many` takes, and
`to_frame` turns the results into a pandas DataFrame.

Join back to the roster on `requested_url`, the address as given, never on `url`, where the browser
ended up: a redirect moves `url` away from the roster. `to_frame` puts `requested_url` first and falls
back to `url` only for a record written before that field existed.

pandas is optional and imported inside `to_frame`. Install it with `pip install "langaccess[frame]"`.
"""
import csv

from .core import sector_caveat

# The columns `to_frame` emits, in order. List fields are joined into one string each so the frame
# is flat; `to_dict()` on the Result keeps the structured form.
FRAME_COLUMNS = ('requested_url', 'url', 'sector', 'classification', 'languages', 'machine_translation',
                 'authorship', 'sufficiency', 'pages_read', 'switcher_languages',
                 'audited_at', 'tool_version', 'note', 'sector_caveat')


def read_roster(path, url_col='url', sector_col='sector'):
    """Return `(urls, sectors)` from a roster CSV, ready to hand to `audit_many`.

    Addresses come from `url_col`; sector labels come from `sector_col` when it exists, otherwise
    every sector is empty, which `audit_many` treats as no label. Rows with a blank address are
    skipped.
    """
    urls, sectors = [], []
    with open(path, newline='', encoding='utf-8-sig') as fh:
        reader = csv.DictReader(fh)
        cols = reader.fieldnames or []
        if url_col not in cols:
            raise ValueError('the roster has no %r column; its columns are %r' % (url_col, cols))
        has_sector = sector_col in cols
        for row in reader:
            u = (row.get(url_col) or '').strip()
            if not u:
                continue
            urls.append(u)
            sectors.append((row.get(sector_col) or '').strip() if has_sector else '')
    return urls, sectors


def to_frame(results):
    """A pandas DataFrame of the results, one row each, to join back to the roster on `requested_url`.

    Requires pandas. List-valued fields (`languages`, `switcher_languages`) are joined with '; ';
    `sector_caveat` is computed per row from the result's sector. Accepts Results or the dicts
    `to_dict` returns.
    """
    try:
        import pandas as pd
    except ImportError as e:  # pragma: no cover - exercised only where pandas is absent
        raise ImportError('to_frame needs pandas; install it with pip install "langaccess[frame]"') \
            from e
    rows = []
    for r in results:
        d = r.to_dict() if hasattr(r, 'to_dict') else dict(r)
        rows.append({
            'requested_url': d.get('requested_url') or d.get('url', ''),
            'url': d.get('url', ''),
            'sector': d.get('sector', ''),
            'classification': d.get('classification', ''),
            'languages': '; '.join(d.get('languages') or []),
            'machine_translation': d.get('machine_translation', ''),
            'authorship': d.get('authorship', ''),
            'sufficiency': d.get('sufficiency', 0),
            'pages_read': d.get('pages_read', 0),
            'switcher_languages': '; '.join(d.get('switcher_languages') or []),
            'audited_at': d.get('audited_at', ''),
            'tool_version': d.get('tool_version', ''),
            'note': d.get('note', ''),
            'sector_caveat': sector_caveat(d),
        })
    return pd.DataFrame(rows, columns=list(FRAME_COLUMNS))
