# -*- coding: utf-8 -*-
"""The readings this package cannot settle, handed out as a work queue and read back in.

    langaccess review run.jsonl -o review.csv           # one row per site a person has to decide
    langaccess ingest review.csv run.jsonl              # the filled sheet, back into the run

    from langaccess import review_queue, needs_human, ingest_review
    q = review_queue('run.jsonl')
    q['rows']                       # the queue, as data
    needs_human(record)             # whether one reading needs a person

A site behind a bot wall was not read at all, and an absence claim made on two pages is worth less
than the same claim on fifteen; `classification` and `read_quality` record both on every reading. This
module turns those limits into work: a list of addresses with a blank column beside each.

NOTHING HERE JUDGES A SITE. The predicate reads `classification` and `read_quality` and computes no new
opinion of a page, and every filled cell of the sheet was written by the audit. `ingest` writes down
what a person decided and derives nothing from it.

A HAND CLASSIFICATION IS RECORDED AS A HAND CLASSIFICATION. It wins over the machine's and arrives with its own
evidence entry, mechanism `hand_coding`, holding the machine's classification, the coder's name
and the date where the sheet supplies them, and the coder's note as the deciding words. So any
figure can be split into machine and hand readings; `hand_coding(record)` is that lookup. The
mechanism is not one the crawl produces, so `counted_evidence` never counts it and no hand coding
can move a machine judgment.

THE EMPTY STAGE IS AN ERROR AND NOT A RESULT. A `review` over a run with no records stops and says
so; a `review` that finds nothing to review says that, and exits non-zero when asked to; an `ingest`
that applies nothing says so instead of reporting a completed merge. Otherwise "no sites need a
person" and "the predicate never fired" would print the same way.

WHAT A RUN FILE IS. One JSON object per line, as `--json --output` and `--store` both write, read
through `read_store`, so a capture and a plain result file are the same input. A site written twice
in one file is the store appending; a hand coding is applied to the LAST row, the one
`_stored_record` and `diff_runs` read.
"""
import collections
import csv
import gzip
import os
import json

from .core import (_OLD_FIELD_NAMES, _current_keys, AUTHOR_UNKNOWN_WIDGET, CONTROL_DEAD_NOTE,
                   MT_ERROR, READ_ENOUGH_PAGES,
                   SWITCHER_ENGLISH, _snip, _ev_lang, _ev_quote, _ev_url, _utc_now, read_store)
# One definition of each: `_key` is the form two stored addresses are compared on everywhere, and
# `_field` reads a Result and a stored dict alike.
from .diff import _key
from .explain import _field


# The classes this package defines. A classification outside them is a reading that never settled, and it
# goes in the queue for that reason.
CLASSIFICATIONS = ('english_only', 'machine_translate', 'machine_translate_error',
            'true_multilingual', 'unreachable')
UNREACHABLE = 'unreachable'
ENGLISH_ONLY = 'english_only'

# The mechanism a hand coding is recorded under. Not one of OWN_MECHANISMS, so `counted_evidence`,
# which tests membership of that tuple, can never count it in a machine classification.
HAND_CODING = 'hand_coding'

# Why a reading is in the queue. The sheet shows the sentence instead of the code, because the
# coder acts on it.
UNREAD = 'unread'
THIN_ABSENCE = 'thin_absence'
NO_CLASS = 'no_class'
UNNAMED_CONTROL = 'unnamed_control'
OFF_SITE_DECLARATION = 'off_site_declaration'
DEAD_CONTROL = 'dead_control'
# DEAD_CONTROL on a site where no vendor pattern matched. Rule 16 needs a control of a NAMED WIDGET,
# so with nothing named the class cannot be machine_translate_error and the reading falls through to
# `english_only`: an ABSENCE claim standing over a visible control that was clicked and did nothing.
# Restricted to `english_only`; see `unsettled_kind`.
DEAD_CONTROL_NO_VENDOR = 'dead_control_no_vendor'
KIND_TITLE = {
    UNREAD: 'the site was not read',
    THIN_ABSENCE: 'english_only on a search too thin to rest it on',
    NO_CLASS: 'no class this package defines',
    UNNAMED_CONTROL: 'a translation control this package cannot name',
    DEAD_CONTROL: 'a translation control that was worked and changed nothing',
    DEAD_CONTROL_NO_VENDOR: 'english_only, and a language control was worked and did nothing',
    OFF_SITE_DECLARATION: 'the only non-English language is declared at another site',
}
# The order the summary prints the kinds in, and the roll `review_text` iterates, kept as one name
# so a new kind cannot appear in the sheet without appearing in the printed summary.
# `test_every_queue_kind_is_printed` holds the two together.
KIND_ORDER = (UNREAD, DEAD_CONTROL, DEAD_CONTROL_NO_VENDOR, THIN_ABSENCE, NO_CLASS,
              UNNAMED_CONTROL, OFF_SITE_DECLARATION)

# Why a SETTLED reading is still worth a second look. A different question from the kinds above, so
# a separate vocabulary and a bucket never mixed into `unsettled`: these readings are based on
# something found, and have a shape coders often disagree on.
CONTESTED_FRAGMENT = 'fragment_beside_widget'
CONTESTED_ONE_LANGUAGE = 'one_language_notice'
CONTESTED_LOCALE_MIRRORS = 'locale_mirrors_over_a_reading'
CONTESTED_KINDS = (CONTESTED_FRAGMENT, CONTESTED_ONE_LANGUAGE, CONTESTED_LOCALE_MIRRORS)
CONTESTED_TITLE = {
    CONTESTED_FRAGMENT: 'authored text at notice level beside a named widget',
    CONTESTED_ONE_LANGUAGE: 'one language, at notice level, deciding the class alone',
    CONTESTED_LOCALE_MIRRORS: "rule 17 overrode the site's own text at the page or section rung",
}

# What the audit wrote, then what the coder writes. The machine columns hold everything a coder needs
# to decide the site without looking for context: the address, the class, why it is here, when it was
# read, what the search was worth, what was found, what the menu offered, and the words behind the
# findings.
MACHINE_COLUMNS = ('url', 'classification', 'reason', 'audited_at', 'pages_read', 'crawl_stopped_by',
                   'languages', 'widget', 'switcher', 'declared_off_site', 'evidence')
HUMAN_COLUMNS = ('human_classification', 'human_languages', 'note', 'coder', 'coded_at')
COLUMNS = MACHINE_COLUMNS + HUMAN_COLUMNS

# Written with a BOM and read tolerant of one: Excel reads UTF-8 without a BOM as the system code
# page, which turns quoted Khmer, Arabic or Amharic in the evidence column into mojibake.
WRITE_ENCODING = 'utf-8-sig'
READ_ENCODING = 'utf-8-sig'

# How many pieces of evidence one row prints, and how much of a quotation. The row is a cell read at
# a glance; the rest remain in the run file.
EVIDENCE_SHOWN = 3
QUOTE_CHARS = 200

# What a coder writes in `human_languages` to mean the list is empty. A blank cell means they said
# nothing about it; without a word for "none" a coder cannot state an english_only finding.
EMPTY_WORDS = ('none', 'no', '-', 'n/a', 'na')


class SheetRejected(ValueError):
    """A filled sheet that cannot be applied to this run, and every reason it cannot.

    Raised, not returned, because the fault is hand coding applied to the wrong site or to no site.
    `problems` holds one sentence per fault, each naming the sheet row and the address.
    """

    def __init__(self, problems):
        self.problems = list(problems)
        super().__init__('\n'.join(self.problems))


def _records(source):
    """A run as a list of records, plus the path it came from.

    `source` is a path to a JSON-lines file, or an iterable of records already in hand, as
    `diff_runs` takes them. A `Result` is converted with `to_dict()`.
    """
    if isinstance(source, (str, bytes)) or hasattr(source, '__fspath__'):
        path, rows = str(source), read_store(source)
    else:
        path, rows = '', source
    return path, [r if isinstance(r, dict) else r.to_dict() for r in rows]


def _count(q, name):
    return int(q.get(name) or 0)


def _stopped_by(q, pages_stated=False):
    """What ended the crawl, in words, out of what `read_quality_of` recorded.

    Every clause is a field of that record and none is inferred. `unread_locale_links` is said
    separately from `unread`, because it tells a coder where to look: a locale tree advertised and
    left unread can hold the only non-English text on a site.

    `pages_stated` drops the shallow clause for a caller that has just printed the page count.
    """
    if not q:
        return 'the run recorded nothing about the search'
    parts = []
    if not _count(q, 'pages_read'):
        parts.append('no page answered')
    elif q.get('shallow') and not pages_stated:
        parts.append('fewer than %d pages were read' % READ_ENOUGH_PAGES)
    if q.get('clock_exhausted'):
        parts.append('the time budget ran out')
    if q.get('budget_exhausted'):
        parts.append('the page budget ran out')
    if _count(q, 'reads_timed_out'):
        parts.append('%d reads timed out' % _count(q, 'reads_timed_out'))
    if _count(q, 'reads_failed'):
        parts.append('%d reads failed' % _count(q, 'reads_failed'))
    if _count(q, 'unread'):
        parts.append('%d addresses were found and not read' % _count(q, 'unread'))
    if _count(q, 'unread_locale_links'):
        parts.append('%d %s in the locale tree the site advertises'
                     % (_count(q, 'unread_locale_links'),
                        'of them' if _count(q, 'unread') else 'were found and not read'))
    if q.get('escalated'):
        parts.append('the crawl escalated and kept reading')
    return ', '.join(parts) or 'nothing: the crawl ran out of addresses to look at'


def unsettled_kind(r):
    """Which of the seven the reading is, or '' when a person is not needed.

    `r` is a Result from `audit` or `rejudge`, or the dict a stored run holds. Only `classification`,
    `read_quality`, `authorship`, `declared_off_site`, `note` and `machine_translation` are read;
    see `needs_human` for the seven. The last two are read for `dead_control_no_vendor` alone, off
    the same note sentence the classification derivations read rule 16 off, so the queue and the class
    cannot disagree about whether a control was worked.
    """
    classification = str(_field(r, 'classification', '') or '')
    if classification == UNREACHABLE:
        return UNREAD
    if classification not in CLASSIFICATIONS:
        return NO_CLASS
    # Before UNNAMED_CONTROL, which a site can also be in: a control that was named, worked and did
    # nothing is the narrower observation and the one a coder settles in a single look.
    if classification == MT_ERROR:
        return DEAD_CONTROL
    # The same observation where nothing named a vendor. Restricted to `english_only`:
    # `true_multilingual` and `machine_translate` are based on something FOUND, so a dead control beside
    # them settles nothing, as with their thin searches. Restricted to no vendor because where a
    # vendor IS named and the classification is still `english_only`, rule 15 put it there on the server's
    # own answer to an advertised locale route, which is a settled reading. Before UNNAMED_CONTROL
    # for the same reason as DEAD_CONTROL.
    if (classification == ENGLISH_ONLY
            and not str(_field(r, 'machine_translation', '') or '')
            and CONTROL_DEAD_NOTE in str(_field(r, 'note', '') or '')):
        return DEAD_CONTROL_NO_VENDOR
    if str(_field(r, 'authorship', '') or '') == AUTHOR_UNKNOWN_WIDGET:
        return UNNAMED_CONTROL
    # Before the thin-search kind, as `UNNAMED_CONTROL` is: such a site usually ALSO bases an
    # absence on too little, and this is the sentence a coder can act on in one look. The
    # thin-search clause is included in the reason.
    if _only_off_site(r):
        return OFF_SITE_DECLARATION
    if classification == ENGLISH_ONLY and not (_field(r, 'read_quality', {}) or {}).get('sufficient'):
        return THIN_ABSENCE
    return ''


def _off_site(r):
    """The reading's `declared_off_site`, in the shape this module expects, whatever it holds.

    A record written before the field existed holds nothing, and a record from a run that never
    passed a base holds zeros; both mean nothing was observed.
    """
    got = _field(r, 'declared_off_site', {}) or {}
    if not isinstance(got, dict):
        return 0, []
    return int(got.get('alternates') or 0), [str(x) for x in (got.get('languages') or [])]


def _only_off_site(r):
    """Did every non-English language on this record ARRIVE from an address at another site?

    The record names a non-English language only on the word of an alternate pointing to another
    site. Either the organization publishes that language on a second domain of its own, which is
    ordinary, or this address is not the organization's any more; a person settles which, with the
    alternate's address in the row.

    BOTH HALVES ARE REQUIRED. There has to be a language that no alternate on this site named, AND
    the reading's own findings have to name no non-English language at all. A language the crawl
    read off this site's own pages did not arrive from elsewhere, whatever the declaration says.
    English is left out of the comparison.
    """
    _alternates, off = _off_site(r)
    if not off:
        return False
    found = {str(x) for x in (_field(r, 'languages', []) or [])} - {SWITCHER_ENGLISH}
    return not found


def unsettled_reason(r):
    """Why this reading needs a person, in a sentence, or '' when it does not.

    The sentence goes in the sheet in place of the kind, because the coder acts on it. It includes
    the note where the reading left one, since 'bot wall' and 'HTTP 403 on the home page' separate
    an address worth opening by hand from one that is gone.
    """
    kind = unsettled_kind(r)
    if not kind:
        return ''
    if kind == UNREAD:
        note = str(_field(r, 'note', '') or '')
        return ('the site was not read%s, so nothing is established about its languages in either '
                'direction. Open the address and record what a visitor finds.'
                % (' (%s)' % note if note else ''))
    if kind == NO_CLASS:
        classification = str(_field(r, 'classification', '') or '')
        return ('the run recorded %s for this address, so no reading of it has been settled. Open '
                'the address and record what a visitor finds.'
                % ('no classification' if not classification else 'the classification %r, which is not one of the '
                                                    'classes this package defines' % classification))
    if kind == DEAD_CONTROL:
        note = str(_field(r, 'note', '') or '')
        return ('a translation widget is on this site, a control on it was operated, and the '
                'page did not change%s. That is what an automated browser could obtain and not '
                'a finding about the site: a widget can work in one browser and not another, '
                'and one government site in this state translates for a visitor on a phone. '
                'Open the address, operate the control, and record whether a visitor gets '
                'another language.' % (' (%s)' % note if note else ''))
    if kind == DEAD_CONTROL_NO_VENDOR:
        # The thin-search clause travels with this kind, as it does for UNNAMED_CONTROL below: a
        # coder told only one of the two facts has been told the wrong half.
        q = dict(_field(r, 'read_quality', {}) or {})
        note = str(_field(r, 'note', '') or '')
        thin = ('' if q.get('sufficient') else
                ' The search behind the absence is also too thin to rest it on: %d pages read, %s.'
                % (_count(q, 'pages_read') or int(_field(r, 'pages_read', 0) or 0),
                   _stopped_by(q, pages_stated=True)))
        return ('a control naming a language was clicked on this site and the page did not '
                'change%s, and no vendor pattern here named a translation widget. Because nothing '
                'named a widget the reading falls to english_only, which is the one class that '
                'asserts an absence, and it is asserting it over a control a visitor can see. '
                'Open the address, operate the control, and record whether a visitor gets another '
                'language and who wrote it.%s'
                % (' (%s)' % note if note else '', thin))
    if kind == UNNAMED_CONTROL:
        # A site can be in this state AND base its absence claim on too small a search; the control
        # is reported first because one click settles it, and the thin-search clause is included.
        q = dict(_field(r, 'read_quality', {}) or {})
        thin = ('' if q.get('sufficient') else
                ' The search behind the absence is also too thin to rest it on: %d pages read, %s.'
                % (_count(q, 'pages_read') or int(_field(r, 'pages_read', 0) or 0),
                   _stopped_by(q, pages_stated=True)))
        return ('a control labelled Translate is on this site, no pattern here can name what runs '
                'it, and no non-English text was found. The reading stands at %r and that is the '
                'absence claim, not a finding about the control: it may be a working machine '
                'translator, a link to an English page about translating, or a menu into the '
                "organization's own languages. Click it and record which.%s"
                % (str(_field(r, 'classification', '') or ''), thin))
    if kind == OFF_SITE_DECLARATION:
        alternates, off = _off_site(r)
        q = dict(_field(r, 'read_quality', {}) or {})
        thin = ('' if q.get('sufficient') else
                ' The search behind the absence is also too thin to rest it on: %d pages read, %s.'
                % (_count(q, 'pages_read') or int(_field(r, 'pages_read', 0) or 0),
                   _stopped_by(q, pages_stated=True)))
        return ('every non-English language on this record (%s) was named only by an alternate '
                'whose address is on another site, and %d alternate%s here leave%s it. The '
                'declaration is a true statement about the document; whose site it points at is a '
                'different question and this package cannot answer it. Open the address: either '
                'the organization publishes that language on a second domain of its own, which is '
                'ordinary, or this address has lapsed and now serves somebody else, in which case '
                'nothing here describes the organization at all.%s'
                % (', '.join(off), alternates, '' if alternates == 1 else 's',
                   's' if alternates == 1 else '', thin))
    q = dict(_field(r, 'read_quality', {}) or {})
    return ('no non-English text was found and the search behind that absence is too thin to rest '
            'it on: %d pages read, %s. Look for a language the crawl did not reach.'
            % (_count(q, 'pages_read') or int(_field(r, 'pages_read', 0) or 0),
               _stopped_by(q, pages_stated=True)))


def needs_human(r):
    """Does this reading need a person to settle it.

    Seven states, read off the classification, `read_quality`, `authorship`, `declared_off_site`, `note`
    and `machine_translation` and off nothing else:

      unreachable       always. The site was not read at all, so there is no reading to disagree
                        with until a person opens the address.
      english_only      where `read_quality['sufficient']` is false, the field's own statement that
                        the search cannot support an ABSENCE claim. A record with no `read_quality`
                        is in this state too: nothing says how much reading the absence is based on.
      machine_translate_error
                        always. A widget was there, a control on it was worked, and the page did
                        not change, which is what THIS client could obtain and not a finding about
                        the site. A person operating the control settles it.
      dead control,     the same observation on a site where no vendor pattern matched. Rule 16
      no vendor         needs a control of a NAMED WIDGET, so the reading falls to `english_only`,
                        an absence claim standing over the clearest reason to doubt it. Restricted
                        to `english_only`, because a dead control beside `true_multilingual` or
                        `machine_translate` settles nothing about a class based on something
                        found.
      no class          a classification outside those this package defines, the empty string included.
                        The run did not settle on a class.

      off-site          every non-English language on the record was named only by an alternate
      declaration       whose address is on another site, and the reading's own findings name
                        nothing else. `declared_languages` reports the language, since the
                        document does declare it; whether the address it points at belongs to
                        this organization is a fact no document settles, and one look does.

      unnamed control   `authorship` is `unknown_widget`: a control labeled Translate was drawn,
                        no vendor pattern could name it, and no non-English text was found. The
                        absence claim stands on its own terms; the control is what is unsettled,
                        and one click settles it.

    NOT FLAGGED. A thin search behind `machine_translate` or `true_multilingual`: those classifications
    are based on something FOUND. An `english_only` classification on a search the record calls sufficient: the
    claim is bounded by the routes read, and the bound is on the record. A language menu with
    entries this package cannot name: the menu is not the classification, though the sheet prints the
    count. A classification a person would disagree with: the record does not know that, and the agreement
    figure in LIMITATIONS.md reports the disagreement rate.
    """
    return bool(unsettled_kind(r))


def contested(r):
    """The shapes on which coders most often disagree, when this reading has one. A tuple, often
    empty.

    `needs_human` flags a reading the package cannot decide; this flags a decided reading whose
    shape is one on which independent coders disagreed. The two never overlap.

      fragment_beside_widget   a named widget on the site, classification `true_multilingual`, and the
                               authored evidence at the notice rung only. The organization
                               wrote SOMETHING in the language and a widget offers the rest, so the
                               classification turns on whether one authored passage outweighs the widget.
      one_language_notice      one non-English language on the record, at notice level, deciding
                               the class by itself. No second language corroborates, and one
                               misread passage is the whole classification.
      locale_mirrors_over_a_reading  rule 17 classed the site machine_translate although its own
                               text was at the page or section rung.

    No figure is attached to this function, and it writes no field and moves no reading.
    """
    if unsettled_kind(r):
        return ()
    classification = str(_field(r, 'classification', '') or '')
    widget = str(_field(r, 'machine_translation', '') or '')
    # A record with no sufficiency field holds no observation of the rung, and every shape is
    # about the rung, so it is flagged with neither. Reading the absence as zero would flag every row of a
    # run written before the axis existed.
    suff = _field(r, 'sufficiency', None)
    if suff is None:
        return ()
    suff = int(suff or 0)
    langs = [str(x) for x in (_field(r, 'languages', []) or []) if str(x) != 'English']
    out = []
    if widget and classification == 'true_multilingual' and suff <= 2:
        out.append(CONTESTED_FRAGMENT)
    if classification in ('true_multilingual', 'machine_translate') and len(langs) == 1 and suff <= 2:
        out.append(CONTESTED_ONE_LANGUAGE)
    # RULE 17 OVERRIDES THE TWO AXES. It returns from `classification_for` before
    # `class_for` is asked, so a site whose own authored text reached the page or section rung can
    # still be classed machine_translate on the shape of its addresses. Read off `rules` and not
    # re-derived, so this says only that the rule fired; the reading is untouched.
    try:
        fired = {int(x) for x in (_field(r, 'rules', []) or [])}
    except (TypeError, ValueError):
        fired = set()
    if 17 in fired and classification == 'machine_translate' and suff >= 3:
        out.append(CONTESTED_LOCALE_MIRRORS)
    return tuple(out)


def contested_reason(r):
    """Why this settled reading is worth a second look, in a sentence, or '' when it is not."""
    kinds = contested(r)
    if not kinds:
        return ''
    parts = [CONTESTED_TITLE[k] for k in kinds]
    return ('decided, with a shape on which coders often disagree: %s. The reading stands; '
            'it is listed for a second look.'
            % '; '.join(parts))


def _evidence_cell(r):
    """The words behind the findings, each with the address it was read at, for one cell."""
    evidence = list(_field(r, 'evidence', []) or [])
    out = []
    for e in evidence[:EVIDENCE_SHOWN]:
        quote = ' '.join(_ev_quote(e).split())
        # `_snip`, not a bare slice, and the ellipsis says the cell was cut
        shown = _snip(quote, 0, QUOTE_CHARS) if quote else ''
        if shown and len(quote) > len(shown):
            shown += '...'
        out.append(('%s %s %s' % (_ev_lang(e) or '-', _ev_url(e),
                                  '"%s"' % shown if shown else '')).strip())
    if len(evidence) > EVIDENCE_SHOWN:
        out.append('and %d more, all of them in the run file' % (len(evidence) - EVIDENCE_SHOWN))
    return ' | '.join(out)


def _switcher_cell(r):
    """What the site's language MENU offered, a different question from what it is written in,
    and how many of its entries this package has no name for."""
    names = [str(x) for x in (_field(r, 'switcher_languages', []) or [])]
    unresolved = int(_field(r, 'switcher_unresolved', 0) or 0)
    if not unresolved:
        return ', '.join(names)
    return ((', '.join(names) + '  ') if names else '') + \
        '(+%d this tool cannot name)' % unresolved


def _off_site_cell(r):
    """Where the declaration pointed, for one cell, and nothing about whose site that is."""
    alternates, off = _off_site(r)
    if not alternates:
        return ''
    return ('%d alternate%s on another site%s'
            % (alternates, '' if alternates == 1 else 's',
               (': %s named there and nowhere on this one' % ', '.join(off)) if off else ''))


def review_row(r):
    """One reading as the row a coder fills in. Every filled cell was written by the audit."""
    q = dict(_field(r, 'read_quality', {}) or {})
    return {
        'url': str(_field(r, 'url', '') or ''),
        'classification': str(_field(r, 'classification', '') or ''),
        'reason': unsettled_reason(r),
        'audited_at': str(_field(r, 'audited_at', '') or ''),
        'pages_read': _count(q, 'pages_read') or int(_field(r, 'pages_read', 0) or 0),
        'crawl_stopped_by': _stopped_by(q),
        'languages': ', '.join(str(x) for x in (_field(r, 'languages', []) or [])),
        'widget': str(_field(r, 'machine_translation', '') or ''),
        'switcher': _switcher_cell(r),
        'declared_off_site': _off_site_cell(r),
        'evidence': _evidence_cell(r),
        'human_classification': '',
        'human_languages': '',
        'note': '',
        'coder': '',
        'coded_at': '',
    }


def review_queue(run):
    """Every reading in a run that needs a person, with what a coder needs in order to decide it.

    `run` is a path to a JSON-lines run file, or an iterable of records already in hand. The dict
    returned is the machine-readable form; `review_text` renders it for a person and `write_review`
    writes the sheet. `records` is the count scanned and is always reported, since a queue of
    nothing and a run of nothing would otherwise print the same sentence.
    """
    path, records = _records(run)
    rows, kinds = [], collections.Counter()
    contested_rows, contested_kinds = [], collections.Counter()
    for rec in records:
        kind = unsettled_kind(rec)
        if kind:
            kinds[kind] += 1
            rows.append(review_row(rec))
            continue
        shapes = contested(rec)
        if shapes:
            for s in shapes:
                contested_kinds[s] += 1
            row = review_row(rec)
            row['reason'] = contested_reason(rec)
            contested_rows.append(row)
    # The contested rows go at the END of the sheet, after the unsettled, and are counted apart
    # everywhere: summing them would hide how much of a run a person MUST do.
    return {'path': path, 'records': len(records), 'unsettled': len(rows),
            'settled': len(records) - len(rows), 'kinds': dict(kinds),
            'contested': len(contested_rows), 'contested_kinds': dict(contested_kinds),
            'rows': rows + contested_rows, 'columns': list(COLUMNS)}


def write_review(q, path):
    """Write the queue as a sheet a person fills in, and return how many rows were written.

    `q` is a queue from `review_queue` or a run to build one from. A queue with no rows raises
    instead of writing a header and reporting success, since an empty sheet on disk looks finished.
    """
    if not (isinstance(q, dict) and 'rows' in q):
        q = review_queue(q)
    if not q['rows']:
        raise ValueError('nothing to review: none of the %d records in this run needs a person, so '
                         'no sheet was written' % q['records'])
    def _safe(v):
        # a cell a spreadsheet would read as a formula (=, +, -, @, tab, CR lead) is prefixed
        # with an apostrophe, so a site's own text cannot execute when the sheet is opened
        s = '' if v is None else str(v)
        lead = s[0] if s else ''
        return (chr(39) + s) if lead in (chr(61), chr(43), chr(45), chr(64), chr(9), chr(13)) else s
    with open(path, 'w', encoding=WRITE_ENCODING, newline='') as fh:
        w = csv.DictWriter(fh, fieldnames=list(COLUMNS))
        w.writeheader()
        w.writerows({k: _safe(v) for k, v in row.items()} for row in q['rows'])
    return len(q['rows'])


def _sites(n):
    """`1 site`, `4 sites`."""
    return '%d site%s' % (n, '' if n == 1 else 's')


def review_text(q, output=''):
    """The queue as lines a person reads, the count drawn from beside the count found."""
    contested_n = int(q.get('contested', 0) or 0)
    contested_kinds = q.get('contested_kinds', {}) or {}
    out = ['langaccess review']
    add = out.append
    # the column is as wide as its own longest title
    width = max(len(v) for v in list(KIND_TITLE.values()) + list(CONTESTED_TITLE.values()))
    add('  %s   %d records read' % (q['path'] or '(records)', q['records']))
    add('  need a person   %s of %d' % (_sites(q['unsettled']), q['records']))
    for kind in KIND_ORDER:
        if q['kinds'].get(kind):
            add('    %-*s %d' % (width, KIND_TITLE[kind], q['kinds'][kind]))
    add('  settled by the package   %d' % q['settled'])
    if contested_n:
        # settled and counted as settled; this block is the second look, never the queue
        add('  settled, in a shape coders often disagree on   %s' % _sites(contested_n))
        for kind in CONTESTED_KINDS:
            if contested_kinds.get(kind):
                add('    %-52s %d' % (CONTESTED_TITLE[kind], contested_kinds[kind]))
    if not q['rows']:
        add('  nothing to review, so no sheet was written')
        return '\n'.join(out)
    if output:
        add('')
        add('  written to %s, %s' % (output, _sites(len(q['rows']))))
        add('  fill human_classification, human_languages and note, then:')
        add('    langaccess ingest %s %s' % (output, q['path'] or 'run.jsonl'))
    return '\n'.join(out)


def read_review(sheet):
    """The filled sheet as a list of rows, in the order the file holds them.

    `sheet` is a path to the CSV `write_review` wrote, or an iterable of row dicts. A file whose
    header holds neither `url` nor `human_classification` is rejected as not this sheet.
    """
    if not (isinstance(sheet, (str, bytes)) or hasattr(sheet, '__fspath__')):
        return [_current_keys(dict(row)) for row in sheet]
    with open(sheet, 'r', encoding=READ_ENCODING, newline='') as fh:
        reader = csv.DictReader(fh)
        header = [_OLD_FIELD_NAMES.get(h, h) for h in reader.fieldnames or ()]
        rows = [_current_keys(dict(row)) for row in reader]
    for want in ('url', 'human_classification'):
        if want not in header:
            raise SheetRejected(['%s has no %s column, so it is not a review sheet. The columns '
                                 'written by `langaccess review` are: %s'
                                 % (sheet, want, ', '.join(COLUMNS))])
    return rows


def _cell(row, name):
    return str(row.get(name) or '').strip()


def _languages_from(text):
    """A coder's language list, or None where they left the cell alone.

    None and the empty list are different answers: a blank cell means the coder said nothing about
    the languages, and the machine's list stands; one of EMPTY_WORDS means there are none, and it
    clears the list.
    """
    text = str(text or '').strip()
    if not text:
        return None
    if text.lower() in EMPTY_WORDS:
        return []
    return [part.strip() for part in text.replace(';', ',').split(',') if part.strip()]


def _ev_mech_of(e):
    """The mechanism of a piece of evidence, whichever shape it is in.

    `core._ev_mech` indexes a dict, which suits evidence the crawl wrote but not a record a caller
    assembled by hand; this is asked of records from anywhere.
    """
    if isinstance(e, dict):
        return str(e.get('mechanism') or '')
    return str(getattr(e, 'mechanism', '') or '')


def hand_coding(record):
    """The hand coding on one record, or None where a person never touched it.

    The last one, because a record coded twice was recoded for a reason. Counting the records this
    answers on gives the share of a figure that came from a person:

        share = sum(1 for rec in read_store('run.jsonl') if hand_coding(rec)) / n
    """
    got = None
    for e in (_field(record, 'evidence', []) or []):
        if _ev_mech_of(e) == HAND_CODING:
            got = e
    return got


def _hand_coding_entry(record, row, classification, languages, ingested_at):
    """One act of hand coding, as a piece of evidence the record holds from here on.

    Evidence and not a field, because that is where this package puts an observation with its
    source. `machine_classification` and `machine_languages` keep the reading this replaced, so hand and
    machine classifications remain distinguishable in every later count.

    `language` is empty: a hand coding is a statement about the SITE, and the languages the coder
    named are on the record and on `human_languages` here, where nothing derives a per-language
    reading from them.
    """
    entry = {
        'mechanism': HAND_CODING,
        'url': str(_field(record, 'url', '') or ''),
        'quote': _cell(row, 'note'),
        'language': '',
        'server_html': False,
        'server_plugin': False,
        'authorship': '',
        'sufficiency': 0,
        'rules': [],
        'machine_classification': str(_field(record, 'classification', '') or ''),
        'machine_languages': [str(x) for x in (_field(record, 'languages', []) or [])],
        'human_classification': classification,
        'human_languages': list(languages) if languages is not None else None,
        'reason': _cell(row, 'reason'),
        'coder': _cell(row, 'coder'),
        'coded_at': _cell(row, 'coded_at'),
        'ingested_at': ingested_at,
    }
    return entry


def ingest_review(sheet, run, ingested_at=None):
    """Read a filled sheet back into a run, and report what a person decided.

    Returns `(records, report)`. `records` is every record of the run, in the order the run holds
    them, with the hand codings applied; `report` is what was applied and what was not.
    `write_records` writes the first, `ingest_text` renders the second.

    A hand classification wins over the machine's and is recorded as one (see the module docstring). A
    blank `human_classification` is a row nobody finished; it is counted and left alone, not read as
    agreement.

    The sheet is rejected whole, by `SheetRejected`, when any row cannot be applied: an address that
    is not in this run, an address written twice, an address missing, or a `human_classification` outside
    the classes this package defines. A sheet with a wrong address was built against a different
    run, and applying the rows that match would put half a coding round into a file.
    """
    rows = read_review(sheet)
    sheet_path = str(sheet) if isinstance(sheet, (str, bytes)) or hasattr(sheet, '__fspath__') \
        else ''
    run_path, records = _records(run)

    # every address in the run, and the LAST record holding it, the current reading in a store
    at = {}
    for i, rec in enumerate(records):
        key = _key(_field(rec, 'url', ''))
        if key:
            at[key] = i

    problems, seen, wanted = [], {}, {}
    # the header is row 1, so the first data row is row 2, as the coder's spreadsheet shows it
    for n, row in enumerate(rows, start=2):
        url = _cell(row, 'url')
        key = _key(url)
        if not key:
            problems.append('row %d has no address' % n)
            continue
        if key not in at:
            problems.append('row %d: %s is not in %s' % (n, url, run_path or 'this run'))
            continue
        if key in seen:
            problems.append('row %d: %s is also on row %d' % (n, url, seen[key]))
            continue
        seen[key] = n
        classification = _cell(row, 'human_classification')
        if not classification:
            continue
        if classification not in CLASSIFICATIONS:
            problems.append('row %d: %s has human_classification %r, which is not one of %s'
                            % (n, url, classification, ', '.join(CLASSIFICATIONS)))
            continue
        wanted[key] = (n, row, classification)
    if problems:
        raise SheetRejected(problems)

    out, applied, moved = [], [], collections.Counter()
    for i, rec in enumerate(records):
        key = _key(_field(rec, 'url', ''))
        got = wanted.get(key) if at.get(key) == i else None
        if got is None:
            out.append(rec)
            continue
        _n, row, classification = got
        languages = _languages_from(row.get('human_languages'))
        entry = _hand_coding_entry(rec, row, classification, languages,
                                   ingested_at or _utc_now())
        settled = dict(rec)
        settled['classification'] = classification
        if languages is not None:
            settled['languages'] = list(languages)
        settled['evidence'] = list(rec.get('evidence') or []) + [entry]
        out.append(settled)
        applied.append(settled['url'] if settled.get('url') else _field(rec, 'url', ''))
        moved['%s -> %s' % (entry['machine_classification'] or '(none)', classification)] += 1

    report = {
        'sheet': sheet_path, 'run': run_path,
        'records': len(records), 'rows': len(rows),
        'applied': applied, 'blank': len(rows) - len(wanted),
        'classifications': dict(moved),
        'unchanged': len(records) - len(applied),
    }
    return out, report


def write_records(records, path):
    """Write a run back out, one JSON object per line, gzipped when the path says so.

    The same form `--store` and `--json --output` write, so what comes out of an ingest is a run
    file every other command in this package already reads.
    """
    opener = (lambda: gzip.open(path, 'wt', encoding='utf-8')) if str(path).endswith('.gz') \
        else (lambda: open(path, 'w', encoding='utf-8'))
    n = 0
    with opener() as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + '\n')
            n += 1
        # flushed to disk before the atomic rename at the ingest call site; the rename's
        # guarantee holds only if the bytes are on disk
        fh.flush()
        os.fsync(fh.fileno())
    return n


def ingest_text(report, written=''):
    """What a person decided, as lines a person reads."""
    out = ['langaccess ingest']
    add = out.append
    add('  %s   %d rows' % (report['sheet'] or '(rows)', report['rows']))
    add('  %s   %d records' % (report['run'] or '(records)', report['records']))
    add('  hand classifications applied   %d' % len(report['applied']))
    # as wide as the widest move actually present
    moves = sorted(report['classifications'].items(), key=lambda kv: (-kv[1], kv[0]))
    move_w = max([len(p) for p, _ in moves] or [0])
    for pair, n in moves:
        add('    %-*s %d' % (move_w, pair, n))
    add('  rows left blank   %d' % report['blank'])
    add('  records the machine reading still stands on   %d' % report['unchanged'])
    if not report['applied']:
        add('  nothing was applied: no row of this sheet carries a human_classification')
    if written:
        add('  written to %s' % written)
    return '\n'.join(out)
