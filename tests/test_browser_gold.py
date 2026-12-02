"""Weglot drawing, parked domains, other hosts, bot walls, index routes and the bilingual page bar."""
from langaccess import core as C


def test_a_page_weglot_served_in_another_language_counts_as_drawn():
    served = ('<html lang="es"><head><script src="https://cdn.weglot.com/weglot.min.js"></script>'
              '</head><body><p>Ofrecemos atención de calidad.</p></body></html>')
    assert C._weglot_drawn(served)


def test_an_english_page_with_only_the_weglot_script_is_not_drawn():
    english = ('<html lang="en-US"><head><script src="https://cdn.weglot.com/weglot.min.js">'
               '</script></head><body><p>We offer care.</p></body></html>')
    assert not C._weglot_drawn(english)


def test_a_language_page_without_weglot_is_not_read_as_weglot():
    assert not C._weglot_drawn('<html lang="es"><body><p>Hola</p></body></html>')


def test_godaddy_parked_free_with_a_comma_is_parked():
    assert C.is_parked('buckinghamva.gov is parked free, courtesy of GoDaddy.com. Get This Domain')
    assert C.is_parked('example.org is parked free courtesy of GoDaddy.com.')


def test_a_widget_on_another_agency_subdomain_is_not_this_sites():
    assert C._other_unit_host('https://www.ri.gov/', 'https://dhs.ri.gov/programs-and-services')
    assert C._other_unit_host('https://www.ri.gov/', 'https://www.sos.ri.gov/divisions')


def test_the_site_itself_and_language_siblings_are_not_other_hosts():
    assert not C._other_unit_host('https://www.ri.gov/', 'https://ri.gov/about/')
    assert not C._other_unit_host('https://example.org/', 'https://es.example.org/inicio')


def test_a_firewall_block_page_is_a_bot_wall_not_a_dead_host():
    body = ('Sorry, you have been blocked\nYou are unable to access kenosha.org\nWhy have I been '
            'blocked?\n\nThis website is using a security service to protect itself from online attacks.')
    assert C.SECURITY_BLOCK_RX.search(body)
    assert C.failure_kind('bot wall: security-service block page (HTTP 403)') == 'bot_wall'


def test_a_plain_forbidden_page_is_not_a_firewall_block():
    assert not C.SECURITY_BLOCK_RX.search('403 Forbidden\nnginx')
    assert C.failure_kind('HTTP 403 on the home page, 32-character body') == 'http_403'


def test_index_pages_are_not_a_route_a_visitor_takes():
    assert not C.READ_SITEMAP
    for u in ('https://x.gov/sitemap', 'https://x.gov/Site-Map', 'https://x.gov/sitemap.aspx',
              'https://x.gov/a-z', 'https://x.gov/search?q=espanol', 'https://x.org/?s=spanish'):
        assert C.INDEX_PAGE_RX.search(u), u
    for u in ('https://x.gov/services', 'https://x.gov/spanish', 'https://x.org/es/inicio',
              'https://x.gov/research', 'https://x.org/azure-program'):
        assert not C.INDEX_PAGE_RX.search(u), u


def test_a_side_by_side_bilingual_page_is_a_page_in_both_languages():
    # rule 3: the language's part stands on its own
    body = 'x' * 4000
    assert C._is_page(body, 0.4)              # 1,600 characters of the language, 40% of the page
    assert C._is_page(body, None) and C._is_page(body, 0.6)
    assert not C._is_page(body, 0.1)          # a notice in an English page
    assert not C._is_page('x' * 1000, 0.4)    # 400 characters: a passage, however large its share


def test_the_bilingual_bar_scales_with_the_script():
    # rule 3: the length a passage needs differs between scripts, so the side-by-side bar does too
    assert C._bilingual_min_chars('Chinese') < C._bilingual_min_chars('Spanish')
    body = 'x' * 1000
    assert C._is_page(body, 0.35, 'Chinese')       # 350 characters of Chinese
    assert not C._is_page(body, 0.35, 'Spanish')   # 350 characters of Spanish is a passage


def test_a_cjk_share_is_weighted_before_it_is_compared():
    body = 'x' * 2000
    assert C._is_page(body, 0.2, 'Chinese')        # 400 characters, a fifth of the page: half by content
    assert not C._is_page(body, 0.2, 'Spanish')


def test_an_address_under_a_site_falls_back_to_its_front_door():
    out = C._variants('https://www.example.org/old/contact-us')
    assert out[-1] == 'https://www.example.org/'
    assert C._variants('https://www.example.org/')[-1] != 'https://www.example.org/' or len(C._variants('https://www.example.org/')) <= 6
