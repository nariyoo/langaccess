"""Stores and review sheets written before 0.3.0 read under the current field names."""
import csv
import json

import langaccess as LA
from langaccess.review import read_review


def test_an_older_store_row_reads_as_a_classification(tmp_path):
    p = tmp_path / 'old.jsonl'
    p.write_text(json.dumps({'url': 'https://a.org/', 'verdict': 'english_only'}) + '\n',
                 encoding='utf-8')
    (rec,) = list(LA.read_store(str(p)))
    assert rec['classification'] == 'english_only'
    assert 'verdict' not in rec


def test_a_row_with_both_names_keeps_the_current_one(tmp_path):
    p = tmp_path / 'both.jsonl'
    p.write_text(json.dumps({'url': 'https://a.org/', 'verdict': 'english_only',
                             'classification': 'machine_translate'}) + '\n', encoding='utf-8')
    (rec,) = list(LA.read_store(str(p)))
    assert rec['classification'] == 'machine_translate'


def test_an_older_review_sheet_is_still_a_review_sheet(tmp_path):
    p = tmp_path / 'sheet.csv'
    with open(p, 'w', newline='', encoding='utf-8') as fh:
        w = csv.writer(fh)
        w.writerow(['url', 'human_verdict'])
        w.writerow(['https://a.org/', 'true_multilingual'])
    (row,) = read_review(str(p))
    assert row['human_classification'] == 'true_multilingual'
