# -*- coding: utf-8 -*-
"""langaccess audits the language accessibility of a website. Given a URL, the tool renders the
site in a headless browser and classifies, per language, the access provided: English only,
machine translation, or the site's own text.

    from langaccess import audit
    r = audit('https://example.org')
    r.classification      # english_only | machine_translate
                   #  | true_multilingual | unreachable
    r.languages    # ['Chinese', 'English', 'Spanish']
    r.evidence     # [Evidence(mechanism=..., url=..., quote=...), ...]
    r.authorship   # authored | server_plugin | client_widget | unknown_widget | none
    r.sufficiency  # 0 none, 1 token, 2 notice, 3 page, 4 section: what a reader can do with it
    r.by_language  # {'Spanish': {'authorship': 'authored', 'sufficiency': 3}, ...}
    r.read_quality # how much reading the classification uses, and whether that is enough for an
                   # ABSENCE claim: english_only is the only classification that asserts one

The classification is derived from those two axes alone, by `class_for`, so a boundary argument about a
site is an argument about a threshold on a recorded scale. A site with a translation widget and a
site whose own staff wrote a Spanish page are reported separately, and a site that could not be
read is recorded as a read outcome. Every mechanism is returned with the URL where it was observed
and the words that decided it, so any classification can be checked without repeating the crawl.

See docs/USAGE.md for the result fields and LIMITATIONS.md for the measured accuracy and limits.
Importing this package does not launch a browser; one opens only when audit() or audit_async()
runs.

A list of addresses is audited with one browser instead of one per site:

    from langaccess import audit_many
    results = audit_many(urls, concurrency=4, timeout=120)

A reading taken with `store=` can be judged again later without network access, so a rule change
can be checked over a whole run and a validation sample coded twice against the same capture:

    from langaccess import rejudge
    r = rejudge('run.jsonl', 'https://example.org/')
    r.classification          # judged over the stored pages, with no network access
    r.unreproducible   # the steps of a live audit a stored capture cannot reproduce

Every Result has `read_quality`, and a crawl about to return `english_only` on too small a search
keeps reading on the routes a first pass skips and judges again. `capture_acceptance` is the
run-level form, applied by `audit_many` to its own output, so a run degraded by machine load reports the degradation.

Every decision names the numbered rule that made it. `RULES` is the registry, keyed by number, each
record holding the rule's title and the objects in `langaccess.core` that apply it;
`Result.rules` and `Evidence.rules` record what decided a site and a finding, and
`rule_titles(r.rules)` turns the numbers into titles. `explain` arranges all of that for one site
and judges nothing itself:

    from langaccess import explain_text
    print(explain_text(r))     # the rules that fired, their evidence, the axes, the read quality

`diff_runs` compares two runs over one set of addresses. Movement toward `unreachable` is reported
separately and never netted, and an address in one run and not the other is counted and named:

    from langaccess import diff_runs
    d = diff_runs('before.jsonl', 'after.jsonl')
    d['unreachable']['toward']    # the sites that stopped being readable, first and on their own
    d['sites']['only_in_a']       # never silently dropped
    d['moved']                    # every site that changed, as data

Readings this package cannot settle go to a work queue. `needs_human` says whether one reading
needs a person; `review_queue` collects them with everything a coder needs in the row; and
`ingest_review` reads the filled sheet back, where a hand classification wins over the machine's and is
recorded as evidence naming hand coding:

    from langaccess import needs_human, review_queue, ingest_review, hand_coding
    q = review_queue('run.jsonl')
    q['unsettled']                # how many of the run need a person, beside q['records']
    q['contested']                # settled readings with a shape coders often disagree on
    records, report = ingest_review('review.csv', 'run.jsonl')
    hand_coding(records[0])       # the coding a person did, or None

`contested` flags a settled classification whose shape is one on which coders often disagree. No
figure is attached to the flag, and it moves no result.

`report` arranges one reading as a document about one site for a reader outside this project, and
`report_text` and `report_html` render it: the class and what it means, the languages, every
quotation with its address, the deciding rules, what the search reached, the date and the version,
and the statement that this package makes no determination of compliance with any law, regulation
or professional guidance and sets no threshold at which a site becomes adequate:

    from langaccess import report_html, write_report
    write_report(r, 'example.html')      # one HTML file, fetching nothing from anywhere
    write_report(r, 'example.txt')       # the same document as plain text
"""
from .core import (MT_ERROR, audit, audit_async, audit_many, audit_many_async, Result, Evidence,
                   BrowserUnavailable,
                   languages_in, class_for, authorship_of, sufficiency_of,
                   AUTHOR_AUTHORED, AUTHOR_SERVER_PLUGIN, AUTHOR_CLIENT_WIDGET,
                   AUTHOR_UNKNOWN_WIDGET, AUTHOR_NONE,
                   widget_name, unnamed_control,
                   SUFF_NONE, SUFF_TOKEN, SUFF_NOTICE, SUFF_PAGE, SUFF_SECTION,
                   SUFFICIENCY_NAMES, MECH_TESTIMONIAL,
                   RULES, Rule, rule_titles, classification_rules,
                   rejudge, rejudge_store, read_store, REJUDGE_LIMITS,
                   read_quality_of, capture_acceptance, READ_ENOUGH_PAGES,
                   set_page_delay, set_acceptance,
                   sector_caveat, GOVERNMENT_TM_CAVEAT,
                   failure_kind, FAILURE_KINDS, RETRY_PASS_KINDS, build_id,
                   page_language, undeclared_languages)
# The authorship axis's former names, deprecated and re-exported for one release (see the foot of
# core.py). A stored capture's `provenance` key is read permanently.
from .core import (provenance_of, provenance_summary,
                   PROV_AUTHORED, PROV_SERVER_PLUGIN, PROV_CLIENT_WIDGET, PROV_NONE)
# Layers over what a reading already recorded. None judges a site and none is imported by `core`,
# so nothing here can move a classification. `review` records a hand classification as a hand classification.
# `auditable_url` is exported so a library caller can tell a string that was never an address
# from a site that is down.
from .address import auditable_url, AddressRejected
from .explain import explain, explain_text
from .diff import diff_runs, diff_text
from .review import (needs_human, unsettled_kind, unsettled_reason, review_queue, review_row,
                     review_text, write_review, read_review, ingest_review, ingest_text,
                     write_records, hand_coding, SheetRejected, HAND_CODING,
                     contested, contested_reason, CONTESTED_KINDS, CONTESTED_TITLE,
                     COLUMNS as REVIEW_COLUMNS)
# The one layer addressed to readers outside this project: one document about one site. `LIMITS` is
# what that document says about itself, rendered in full in both forms.
from .report import (report, report_text, report_html, render, write_report, form_for,
                     NothingToReport, LIMITS as REPORT_LIMITS, CLASS_MEANING)
# A roster CSV in, a tidy table out. pandas is optional and imported only inside `to_frame`.
from .frames import read_roster, to_frame, FRAME_COLUMNS
# How far each language reaches into the pages a capture holds. No validated figure is claimed.
from .depth import depth_of, depth_run
# Unreachable rows re-read through the user's own browser over the DevTools protocol. Every retried
# record says so and keeps the clean-room classification beside it.
from .retry import (retry_unreachable_async, retry_text, write_retry,
                    DEFAULT_CDP as RETRY_DEFAULT_CDP)

# Agreement figures are in LIMITATIONS.md and README.md only.
__version__ = "0.3.0"

__all__ = ['audit', 'audit_async', 'audit_many', 'audit_many_async', 'Result', 'Evidence',
           'BrowserUnavailable',
           'languages_in', 'class_for', 'MT_ERROR', 'authorship_of', 'sufficiency_of',
           'AUTHOR_AUTHORED', 'AUTHOR_SERVER_PLUGIN', 'AUTHOR_CLIENT_WIDGET',
           'AUTHOR_UNKNOWN_WIDGET', 'AUTHOR_NONE',
           'widget_name', 'unnamed_control',
           'SUFF_NONE', 'SUFF_TOKEN', 'SUFF_NOTICE', 'SUFF_PAGE', 'SUFF_SECTION',
           'SUFFICIENCY_NAMES', 'MECH_TESTIMONIAL',
           'RULES', 'Rule', 'rule_titles', 'classification_rules',
           'rejudge', 'rejudge_store', 'read_store', 'REJUDGE_LIMITS',
           'read_quality_of', 'capture_acceptance', 'READ_ENOUGH_PAGES',
           'set_page_delay', 'set_acceptance',
           'sector_caveat', 'GOVERNMENT_TM_CAVEAT',
           'failure_kind', 'FAILURE_KINDS', 'RETRY_PASS_KINDS',
           'page_language', 'undeclared_languages',
           'build_id',
           'auditable_url', 'AddressRejected',
           'explain', 'explain_text', 'diff_runs', 'diff_text',
           'needs_human', 'unsettled_kind', 'unsettled_reason', 'review_queue', 'review_row',
           'review_text', 'write_review', 'read_review', 'ingest_review', 'ingest_text',
           'write_records', 'hand_coding', 'SheetRejected', 'HAND_CODING', 'REVIEW_COLUMNS',
           'contested', 'contested_reason', 'CONTESTED_KINDS', 'CONTESTED_TITLE',
           'report', 'report_text', 'report_html', 'render', 'write_report', 'form_for',
           'NothingToReport', 'REPORT_LIMITS', 'CLASS_MEANING',
           'depth_of', 'depth_run',
           'read_roster', 'to_frame', 'FRAME_COLUMNS',
           'retry_unreachable_async', 'retry_text', 'write_retry', 'RETRY_DEFAULT_CDP',
           # deprecated, one release only
           'provenance_of', 'provenance_summary',
           'PROV_AUTHORED', 'PROV_SERVER_PLUGIN', 'PROV_CLIENT_WIDGET', 'PROV_NONE']
