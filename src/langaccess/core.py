# -*- coding: utf-8 -*-
"""Core detection and audit logic for langaccess.

With a translation widget present only evidence outside its reach counts (a plugin, or non-English
prose), since widgets forge the signs of a real translation. The unit is the website, so linked
documents are not counted; pages are fetched live.
"""
import re, bisect, html as _html, asyncio, collections, contextvars, gzip, hashlib, itertools, json, os, socket, unicodedata, warnings, ipaddress
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from urllib import robotparser
from urllib.parse import urljoin, urlsplit, urlunsplit, unquote


def _utc_now():
    """The moment a reading was taken, in UTC, to the second; live sites change."""
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _tool_version():
    """The version of the instrument that produced a reading.

    Read at call time, so core.py does not import its own package mid-import.
    """
    try:
        from . import __version__ as v
        return v
    except Exception:
        pass
    try:
        from importlib.metadata import version
        return version('langaccess')
    except Exception:
        return ''


def build_id():
    """The first twelve hex digits of the SHA-256 of this file, which is the instrument.

    A version label names a release, not a build. Only this file is hashed, since nothing else
    decides a reading. The bytes are hashed with LF line endings so the id does not depend on
    checkout. Cached on the function so the constant freeze does not move. Returns '' when the bytes
    cannot be read.
    """
    cached = getattr(build_id, '_cached', None)
    if cached is None:
        try:
            with open(os.path.abspath(__file__), 'rb') as fh:
                cached = hashlib.sha256(fh.read().replace(b'\r\n', b'\n')).hexdigest()[:12]
        except Exception:
            cached = ''
        build_id._cached = cached
    return cached


# ------------------------------------------------------------------ the numbered rules, as records

#
# The coding scheme the coders and this instrument were both held to. `RULES` is all a rule number
# on a result resolves against; the study document is not distributed. Numbers follow pipeline
# order (address, pages read, text, rung, evidence, class). `enforced_in` names module-level objects
# here and a test resolves each; it says where to read, not that the object implements the rule.
@dataclass(frozen=True)
class Rule:
    """One numbered rule of the language-access coding scheme, and where this package applies it."""
    number: int
    title: str
    # the rule's own heading, verbatim, so a renumbering or a retitling shows up as a diff here
    heading: str
    # the test the rule applies, in one sentence from the rule body
    criterion: str = ''
    # objects in this module where the rule is applied; empty only when `not_in_code` says why
    enforced_in: tuple = ()
    # why this rule cannot be in the code at all (e.g. a rule about how a disagreement is scored)
    not_in_code: str = ''


RULES = {r.number: r for r in (
    Rule(
        1, 'social media profiles',
        '1. Social media profiles',
        criterion=('a Facebook, Instagram, LinkedIn, X/Twitter, YouTube, TikTok or Threads '
                   'address is excluded; a site-builder address is not'),
        # and the other half of the rule, that a site-builder address IS included, with the
        # organization's site being the path prefix rather than the whole shared host
        enforced_in=('SOCIAL_HOST', 'SHARED_HOST', '_same_site', '_audit_async')),
    Rule(
        2, 'registrar parking pages', '2. Registrar parking pages',
        criterion=('a registrar sales page, an expired-domain notice, an under-construction '
                   'placeholder or a home page taken over by gambling or pharmacy advertising '
                   'is unreachable, as a bot wall is'),
        # read on the home text
        enforced_in=('PARKED_RX', 'PARKED_EXPIRED_RX', 'PARKED_SOON_RX', 'is_parked',
                     'PARKED_HOST', '_parked_host', '_injected', 'HIJACKED_NOTE',
                     '_audit_async')),
    Rule(
        3, 'rendered pages as the unit', '3. Rendered pages as the unit',
        criterion=('a downloadable document or an off-site form is not the site; what a '
                   'visitor reads in the browser is'),
        # both link collectors drop the document extensions before anything is queued
        enforced_in=('_interior_candidates', '_sitemap_pages')),
    Rule(
        4, 'two clicks from the home page', '4. Two clicks from the home page',
        criterion='the home page, a page linked from it, and a page linked from one of those',
        # the crawl queue records a depth and spawns a second hop only from `depth < 2`; a sitemap
        # address enters at depth 2 already, because nothing is known about how far out it is
        enforced_in=('_audit_async', '_interior')),
    Rule(
        5, 'pages still in service, whatever their date', '5. Pages still in service, whatever their date',
        criterion=('a page still served counts whatever its date; the archive shapes of rule '
                   '13 are the exception'),
        # asks for the ABSENCE of a date filter: `_sitemap_pages` moves dated posts behind undated
        # ones and keeps them all, so an old page is read last and still read
        enforced_in=('_sitemap_pages', 'DATED_POST')),
    Rule(
        6, 'a paragraph of connected prose', '6. A paragraph of connected prose',
        criterion=('four distinct function words inside one 500-character window of connected '
                   'prose, or a run of sentences the language identifier reads in one language, so '
                   'a tagline, a menu label or a list of titles does not clear it'),
        # the language-identifier half is PROSE_LID
        enforced_in=('_paragraph_spans', '_in_one_paragraph', 'PARA_WINDOW', 'PARA_WORDS',
                     'FUNC_ONLY_RX', '_prose_runs', '_prose_shape', 'PROSE_LID')),
    Rule(
        7, 'the paragraph standard in every script', '7. The paragraph standard in every script',
        criterion='rule 6 in any writing system, with the character count set per script',
        # script function words apply the Latin-language sentence test to a run
        enforced_in=('SCRIPT_RUN', 'SCRIPT_RUN_DEFAULT', '_longest_run', 'SCRIPT_FUNC_RX',
                     '_script_prose')),
    Rule(
        8, 'names of organizations, places and people', '8. Names of organizations, places and people',
        criterion=('an organization, place or personal name is evidence of no language, in '
                   'either direction'),
        # the site's own name strings come off the HOME page and are then applied two ways: a whole
        # script run is compared with them, and a Latin-script window has them taken out of it
        enforced_in=('_site_names', '_name_keys', '_is_name', '_without_names', '_longest_run',
                     'NAME_KEY_MIN')),
    Rule(
        9, 'a bilingual line with a verb',
        '9. A bilingual line with a verb',
        criterion=('a bilingual line with a verb meets the paragraph standard, and a verbless '
                   'label does not'),
        # a verb is what the function-word gates stand in for: a noun phrase beside its English
        # equivalent has none of these words, in Latin script or in any other
        enforced_in=('FUNC_RX', 'FUNC', 'SCRIPT_FUNC', 'SCRIPT_FUNC_MIN', '_paragraph_spans',
                     '_in_one_paragraph')),
    Rule(
        10, 'authored text beside a widget',
        '10. Authored text beside a widget',
        criterion=('text a widget could not have produced counts against it, at the rung the '
                   'page it sits on earns'),
        # the finding's kind is decided before any count: `language_coverage`
        # against PAGE_COVERAGE separates a page written in the language from a passage inside an
        # English one, and SUFFICIENCY_COUNTS is where the derived class changes
        enforced_in=('language_coverage', 'PAGE_COVERAGE', 'sufficiency_of', 'class_for',
                     'SUFFICIENCY_COUNTS')),
    Rule(
        11, 'a plugin marker without content', '11. A plugin marker without content',
        criterion='a plugin marker counts only beside non-English content, never alone',
        # the marker becomes evidence, and `counted_evidence` counts it only where some other piece
        # of evidence names a language; `authorship_of` is what reports the page as server_plugin
        enforced_in=('CMS_RX', 'counted_evidence', 'authorship_of')),
    Rule(
        12, 'a named language for true_multilingual',
        '12. A named language for true_multilingual',
        criterion='true_multilingual only where the language can be named',
        # `counted_evidence` drops evidence with no language, so a classification cannot depend on
        # a finding nobody can check, and `languages` reports what was counted
        enforced_in=('counted_evidence', 'classification_for')),
    Rule(
        13, 'archive and past-event pages',
        '13. Archive and past-event pages',
        criterion=('a past-event write-up, a newsletter, a gallery caption or an index of old '
                   'posts carries no reading'),
        # applied at counting time and not at crawl time, so the page is still read and the
        # evidence is still on the record with the address that disqualified it
        enforced_in=('ARCHIVE_PATH', 'counted_evidence')),
    Rule(
        14, 'an installed widget with no visible control',
        '14. An installed widget with no visible control',
        criterion=('a widget installed with no control rendering still classes the site '
                   'machine_translate'),
        # MT_NAME matches the loader too, so a widget behind a consent gate names itself;
        # `class_for` returns at least machine_translate. MT_ADDRESS_NAME names a control by its
        # vendor address. The rule does not cover AUTHOR_UNKNOWN_WIDGET: a control no pattern can
        # name is not a widget.
        enforced_in=('MT_NAME', 'MT_ADDRESS_NAME', 'widget_name', 'class_for',
                     'AUTHOR_UNKNOWN_WIDGET')),
    Rule(
        15, 'an advertised locale route in English',
        '15. An advertised locale route in English',
        criterion=('a locale route the site itself advertises that returns the English page '
                   'classes the site english_only; the server answered, whatever the browser'),
        # only for a route the SITE advertises, and only when the widget produced nothing elsewhere
        enforced_in=('classification_for', 'class_for', 'ROUTE_WIDGET', 'LOCALE_ROUTE')),
    Rule(
        16, 'a worked control without effect',
        '16. A worked control without effect',
        criterion=('a control of a named widget that was operated and changed nothing is '
                   'recorded as C4 broken; the class stays machine_translate, since a failed '
                   'click says what this client obtained and not what the site offers. With no '
                   'vendor named there is no widget to have failed'),
        # a control that does nothing in an automated browser can still work under real input,
        # so this is recorded, not classed
        enforced_in=('classification_for', 'class_for', 'CONTROL_DEAD_NOTE', 'MT_ERROR')),
    Rule(
        17, 'five locale mirrors without a vendor marker',
        '17. Five locale mirrors without a vendor marker',
        criterion=('five or more mirrored locale routes with no vendor marker read as machine '
                   'translation; four do not'),
        # counted at the front door only, and on what the site advertises rather than on what this
        # crawl happened to reach, so the answer cannot depend on crawl order
        enforced_in=('classification_for', 'LOCALE_ROOT')),
    Rule(
        18, 'published translations', '18. Published translations',
        criterion=('a page in another language at the site’s own address that the server sends, '
                   'before any script runs, is the site’s published page whatever widget sits on '
                   'the home page; a widget’s in-browser output, Google’s proxy and Google run '
                   'on the server (lang_update) are machine translation'),
        # the codebook's rule 28; decided by behavior, not by a vendor list
        enforced_in=('_published_pages', '_published_translation', 'LIVE_SERVER_URL',
                     'authorship_of')),
)}


def rule_titles(numbers):
    """`[(6, 'a paragraph of connected prose'), ...]` for a list of rule numbers, for a person
    reading. A number outside the registry is kept, titled as such, so nothing that decided a
    class is hidden."""
    return [(n, RULES[n].title if n in RULES else 'unknown, not in this registry')
            for n in sorted(set(numbers))]


def _evidence_rules(lang, mechanism, home=True):
    """The codebook rules that decided one piece of language evidence.

    Always 6, 8 and 9; 7 only for a language read off a script; 10 for the rung; 4 only off the home
    page.
    """
    out = {6, 8, 9}
    if lang in SCRIPT_LANGUAGES:
        out.add(7)
    if mechanism in ('inline_text', 'translated_page'):
        out.add(10)
    if not home:
        out.add(4)
    return sorted(out)


# ----------------------------------------------------------- identifying the language of a passage


# The one UA every route sends (browser context, plain fetch, robots.txt), so the plain fetch is a
# second attempt as the same client. Set explicitly because headless Chromium's default says
# `HeadlessChrome`. robots.txt is still obeyed; see `_robots_allowed`.
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) '
      'Chrome/121.0.0.0 Safari/537.36')

# Scripts a page could not be showing by accident; each range is its own proof of a language.
# Exception: Cyrillic serves several languages, so CYRILLIC below names it from the letters that
# differ. Limit: Shan, Mon, Karen and Kayah share the Myanmar block and read as Burmese.
# Arabic covers the whole script (Supplement, Extended-A/B, Presentation Forms-A/B).
SCRIPTS = [('Cyrillic', r'[Ѐ-ӿ]'), ('Hebrew', r'[֐-׿]'),
           # Presentation Forms-B stops at U+FEFC, before the block end U+FEFF (the BOM), so an
           # English page opening with a BOM does not read as Arabic.
           ('Arabic', '[؀-ۿݐ-ݿࡰ-ࣿﭐ-﷿ﹰ-ﻼ]'),
           ('Hindi', r'[ऀ-ॿ]'), ('Bengali', r'[ঀ-৿]'), ('Thai', r'[฀-๿]'),
           # Each written by one language here, so the range is its own proof. Limits: Shahmukhi
           # Punjabi reads under Arabic, and regional minority languages under the majority name.
           ('Punjabi', r'[਀-੿]'), ('Gujarati', r'[઀-૿]'),
           ('Tamil', r'[஀-௿]'), ('Telugu', r'[ఀ-౿]'),
           # Single-nation alphabets. Neither writes combining vowel signs, so their particle lists
           # use the plain word boundary, not SCRIPT_FUNC_EDGE.
           ('Armenian', r'[԰-֏]'), ('Georgian', r'[Ⴀ-ჿ]'),
           ('Amharic', r'[ሀ-፿]'), ('Khmer', r'[ក-៿]'), ('Burmese', r'[က-႟]'),
           # kana and kanji together, because a Japanese sentence alternates them
           ('Japanese', r'[぀-ヿ一-鿿]'), ('Chinese', r'[一-鿿]'), ('Korean', r'[가-힯]')]
KANA = re.compile(r'[぀-ヿ]')
# A run of the script with only spaces in it is a sentence; a language menu ("한국어 (Korean)
# ខ្មែរ (Khmer)") is short bursts split by Latin letters and brackets, a label list, not content.
RUN_RX_CACHE = {}
# One unbroken run of this many characters of the script: the script-side paragraph standard. CJK
# packs a sentence into about 20 characters; nav labels and org names run shorter than 18.
SCRIPT_RUN = {'Chinese': 18, 'Japanese': 18, 'Korean': 18}
SCRIPT_RUN_DEFAULT = 40
# Module-level so the freeze fingerprint (named module-level assignments only) holds them.
KANA_NOT_CHINESE = 5    # kana on a Han page before the reading turns from Chinese to Japanese
FUNC_DISTINCT_MIN = 4   # distinct function words page-wide before the window test is even asked
# What may appear inside one script run without breaking it: CJK punctuation (a middle dot would
# split one phrase into two runs) and zero-width controls U+200B..U+200F, U+FEFF (the Persian ZWNJ
# is required orthography). ASCII brackets and Latin letters are excluded: they make a MENU.
SCRIPT_SEP = r'[\s　,.;:!?，。、：；！？・（）､﹐﹑​-‏﻿]'


# A date is not a sentence: a lunar date line atop an English page is long enough to pass as a
# paragraph. Numerals, the sexagenary cycle, the zodiac and the calendar words.
CJK_CALENDAR = re.compile(r'[〇零一二三四五六七八九十百千两廿卅年月日時时分秒星期週周曜農农历曆'
                          r'甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳午未申酉戌亥'
                          r'鼠牛虎兔龍龙蛇馬马羊猴雞鸡狗豬猪]')


def _script_prose(text, start, end, lang):
    """Does the neighbourhood of this run contain the script's own grammatical particles?

    Rule 9: SCRIPT_FUNC_MIN distinct particles, not all coordinating conjunctions (`X and Y` is a
    verbless bilingual subtitle; see SCRIPT_CONNECTIVE). True for a script with no particle list.
    """
    if lang in _CYR_LANGS:
        lang = 'Cyrillic'
    elif lang in _ETH_LANGS:
        lang = 'Amharic'          # the SCRIPTS name, under which the Ethiopic union is filed
    elif lang in _DEV_LANGS:
        lang = 'Hindi'
    elif lang in _BEN_LANGS:
        lang = 'Bengali'
    rx = SCRIPT_FUNC_RX.get(lang)
    if rx is None:
        return True                  # no particle list for this script
    around = text[max(0, start - SCRIPT_FUNC_WINDOW):end + SCRIPT_FUNC_WINDOW]
    seen = {m.group(0).lower() for m in rx.finditer(around)}
    if len(seen) < SCRIPT_FUNC_MIN:
        return False
    return bool(seen - SCRIPT_CONNECTIVE_SET.get(lang, frozenset()))


def _longest_run(text, pat, names=(), lang=None):
    """The longest unbroken stretch of this script, in characters of the script.

    Runs that are the site's own name (`names`, from `_name_keys`) are skipped, rule 8. `lang`,
    when given, also requires a function word of the script.
    """
    rx = RUN_RX_CACHE.get(pat)
    if rx is None:
        rx = RUN_RX_CACHE[pat] = re.compile('(?:' + pat + '|' + SCRIPT_SEP + r'){3,}')
    best = 0
    for m in rx.finditer(text):
        chunk = m.group(0)
        n = len(re.findall(pat, chunk))
        if not n:
            continue                 # separators only; skipping them keeps long blank runs cheap
        if len(CJK_CALENDAR.findall(chunk)) / n >= 0.6:
            continue                 # a date line, not prose
        if names and _is_name(chunk, names):
            continue                 # rule 8: a name is not content
        if lang is not None and not _script_prose(text, m.start(), m.end(), lang):
            continue                 # a name, a menu or a nav column, not a sentence
        if n > best:
            best = n
    return best


# Rule 8, "a name is not content". Compared on letters and digits alone.
NAME_KEY_MIN = 4
# Share of a run the name must be to count AS the name; `n in k` is true of every sentence that
# mentions it. At 0.6 a name plus an affix (Inc, Foundation) is the name, not a name plus a
# sentence.
NAME_SHARE_MIN = 0.6


def _name_key(s):
    """A string reduced to its letters and digits, for comparing a run of text with a name."""
    return re.sub(r'[\W_]+', '', s or '', flags=re.UNICODE).lower()


def _name_keys(exclude):
    """The comparable forms of the given name strings; keys under NAME_KEY_MIN would match every
    run.
    """
    out = []
    for s in exclude or ():
        k = _name_key(str(s))
        if len(k) >= NAME_KEY_MIN and k not in out:
            out.append(k)
    return out


def _is_name(chunk, names):
    """Is this stretch of text one of the site's own name strings, and nothing more?

    `k in n` is accepted; `n in k` also holds for any sentence mentioning the name, so the name must
    be at least NAME_SHARE_MIN of the run.
    """
    k = _name_key(chunk)
    if len(k) < NAME_KEY_MIN:
        return False
    return any(k in n or (n in k and len(n) >= NAME_SHARE_MIN * len(k)) for n in names)

# Latin-script languages need words, since the alphabet proves nothing: function words (articles,
# pronouns, prepositions, conjunctions, auxiliaries) plus a few service nouns. Ordinary English
# words are left out. A language is reported only when a matched word belongs to it alone. Bosnian
# and Croatian share one label.
#
# THE SCREEN, used for every widened list: the candidate and the frequency lists of the confusable
# languages are folded as FUNC_RX folds a page; a word is kept only if its frequency in its own
# language is at least 100 times its highest elsewhere. Closed classes only.
FUNC = {
    'Albanian': 'cdo dhe eshte falas familjet gjithe ishte jane keta keto kjo komuniteti kur midis mund ndihme nga ose para pas por programet sepse sherbimet shume tjeter',
    'Bosnian/Croatian/Serbian': 'ali bila bilo biti clanovi dobro dobrodosli dosli druga drugi dzemat dzemata gdje hvala jer jesu kada koja koje koji molimo mogu moze nasa nase nasem nasih nije obavjestenje ovdje ovde pomoc porodice selam smo ste sto stranica stranicu svaki sve svi svoje takodje vase vasih vise vrlo zajednica zajednice zvanicnu',
    # ENGLISH: no classification may ever read it. It lets `languages` tell a bilingual site from a
    # Vietnamese-only one. `class_for`, `classification_for`, `classification_rules`, `counted_evidence` and both
    # summary axes never see English evidence, else every English site would be true_multilingual.
    # Words: the closed classes of sklearn's ENGLISH_STOP_WORDS, none of two letters, homographs of
    # other listed languages out. No word may be in another list
    # (`test_english_shares_no_word_with_another_language`).
    'English': 'about above across after again against all almost along although always among and another any anyone anything are around because been before behind being below beside besides between beyond both but can cannot could during each enough every everyone everything except few for from had has have here hers herself him himself his how however indeed into its itself many may might more moreover most much must myself never nobody nor not nothing often only onto other others our ours ourselves over perhaps rather she should since some someone something such than that the their them themselves then there therefore these they this those though through throughout too toward towards under until upon very well were what when where whereas which while who whom whose why with within without would yet you your yours yourself yourselves',
    # Refused as homographs of a language read here: moi, toi, soi, bien (Vietnamese), lui, celui,
    # deja (Romanian), quel, quelle, celle, ceci (Italian), apres, sous, pres, font, dit, gratuit
    # (Catalan), sera, jamais (Portuguese), cela (Latvian), tel, ici (Turkish), vers (Hungarian),
    # comment, dont (English). `les`, `par` and `services` are out: each makes Spanish prose read
    # French.
    'French': 'aide ainsi alors aucun aucune aussi autant autre aux avait avant avec avez avoir avons beaucoup cependant certaines certains ces cet cette ceux chacun chaque chez combien comme communaute contre depuis deux doit doivent donc egalement elle elles encore enfin entre est etaient etait ete etes etre eux faire fais fait familles faut ils jusqu juste lequel leur leurs loin lorsque maintenant mais malgre meme mieux moins nombreux nos notre nous ont oui parce parmi pendant personne peut peuvent peux plus plusieurs plutot pour pourquoi pourtant pouvez programmes puis quand que quelles quelques quels qui quoi ressources rien sans selon seront soit sommes sont suis sur surtout tandis telle toujours tous tout toute toutes tres trois trop une veut veux voici voila vos votre vous vraiment',
    # Both umlaut spellings are listed: `fuer`/`ueber`/`koennen` are a page's transliteration,
    # `fur`/`uber`/`konnen` what the fold makes of für/über/können.
    'German': 'aber alle alles auch auf aus bei damit dann das dass dem denn der die dienste diese dieser dieses doch durch ein eine einem einen einer eines einfach familien fuer fur ganz gegen geht gemeinschaft gibt habe haben hatte hilfe ihr ihre immer ist jetzt kann keine koennen konnen konnte kostenlos machen mehr meine mich mir muss nach nicht noch oder ohne programme schon sehr sich sind uber ueber und unsere unserem unseren unter viel von waren wenn werden wieder wir wird wurde zum zur zwischen',
    'Haitian Creole': 'anpil avèk ayisyen bay epi kap kominote konsa kote kounye lot nan nou paske pou pwogram resous sevis sila sou tou tout yon',
    # White Hmong (RPA): Latin script, no langid model, so function words are the only route.
    # Left out: `los` (Spanish), `no` and `zoo` (English/Spanish), `li` (Italian), `ua` and `ib`
    # (two letters; see NAME_KEY_MIN), `tej` (Polish).
    'Hmong': 'cov daim hais haujlwm hauv kawm kev koj kom kuv lawm lawv lossis lub muaj mus neeg nrog ntau ntawd ntawm ntxiv nws nyob pab paub peb puas qhov rau raws tau thaum thiab tias tseem tsev tsis tuaj tus twg txhawb txhua txog txoj vim xav yam yog yuav',
    # `van` is refused (Vietnamese `vẫn`, English van). Limit: an agglutinating language puts much
    # of its grammar in inflected content words, so a short Hungarian notice can fall below the bar.
    'Hungarian': 'ahol akkor alatt altal amely amelyek amikor amit azert azt csak csaladok egy egyik elott elso ezek ezen ezt gyerekeknek hanem hogy igen igy illetve ilyen ingyenes itt jelentkezes jol kell kozosseg kozott lehet lesz lett magyar majd mar meg mert miatt miert milyen minden mindig mint nagyon nekem nelkul nem nincs oktatas olyan ott pedig programok segitseg soha szamara szerint szolgaltatasok tanfolyam tobb tudom ugy utan vagy vagyok valamint vannak volna volt',
    # Oromo, for the reason Hmong is: lid.176 misreads it (as Finnish, under FT_MIN_CONF). `fi`
    # (and), `moo` and `tan` are out for shortness (see NAME_KEY_MIN).
    'Oromo': 'akka akkasumas akkuma ammoo booda dhaan dura garuu gidduu hanga hedduu hin hunda illee immoo irra irraa irratti isaan isaanii itti jira jiru kana kanaaf keenya keessa keessan kun lama malee nuti osoo qabna sababii sana tokko waliin yookaan yoo',
    'Indonesian': 'ada adalah akan aku anda atau bahwa bantuan banyak bisa bukan dalam dapat dari dengan hanya harus ini itu jadi jangan jika juga kami karena keluarga kita komunitas lagi lain layanan lebih masih membuat mereka oleh pada pernah sangat saya sebagai sebelum sekarang semua seorang seperti setelah setiap sudah tapi telah tersebut tetapi tidak untuk yang',
    # Refused for collisions: alla (Spanish), alle (German), allo, nei, sul, nel, the
    # vostra/vostri/vostre possessives, and sua, suo, sempre, cosa and others that Portuguese,
    # Spanish or Catalan write.
    'Italian': 'abbiamo abbiate agli aiuto alcune alcuni allora altra altri altro anche ancora appena aver avete aveva che chiunque cio come comunita comunque contro dagli dal dalla dallo davvero degli dei del della delle dello detto devono dobbiamo dopo dove erano essere famiglie fare fatto fino forse gli grazie hanno infatti inoltre invece loro meglio molto nella nelle nello nemmeno neppure nessuno niente nostra nostre nostri nostro oggi ogni oltre ormai perche perfino piu poi possiamo possono potete programmi puo qualche qualcosa quale quali quando quella quelli quello questa queste questi questo quindi sarebbe secondo senza servizi servizio siamo sono sopra sotto stato stesso subito sulla sullo suoi tra troppo tutta tutte tutti tutto una vogliamo vostro',
    'Latvian': 'ari bet bezmaksas bija bus cik cita citas daudz esmu gimenes jus jusu kads kadu kapec kas katrs kaut kopa kopiena kura kuras kuri labi lai latviesu lidz loti mes musu nav neka pakalpojumi palidziba pec pirms programmas savu savus tacu tagad tapec tas tev tevi tiek tiesi tika tikai tiks tomer vai vairak var varam varetu vienmer vinas vinu visas visi viss visu',
    # `kada` refused (Bosnian/Croatian/Serbian has it).
    'Lithuanian': 'ant apie arba bei bet bus buti buvo dabar dar daug daugiau gali galima galite jau jei jeigu jie jis jums juos jusu kad kai kaip kartu kiek kiekvienas kitu kur kuri kurie kurios kuris kuriu labai lietuviu musu nera nes nors nuo pagal prie pries reikia savo taciau tada taip tarp tiesiog tik tikrai todel turite visa visi visiems visos yra',
    # `ł` (U+0142) does not fold to `l` under NFKD, so `był` stays `był`; entries containing it are
    # written as the fold produces them.
    'Polish': 'aby albo bardziej bardzo bedzie bezplatne byc był była było chce chyba czy dla dlaczego dobrze dzieki gdy gdzie ich inne innych jak jako jednak jego jej jesli jest jestem jestes jeszcze juz kazdy kiedy kto ktora ktore ktory ktorzy ktos mamy masz miedzy mnie moja mozna nad nasza nasze naszej naszych nawet nic nie nigdy niz oraz podczas przed przez przy raz rodziny rowniez sobie spolecznosc takie takze tego tej teraz troche tutaj tych tylko tym uslugi wiec wiecej wiele wiem wszystkich wszystko własnie zawsze zeby został',
    # Refused: ambos, antes, nunca, podia, estamos, somos, pelo, pelos (Spanish), alguns, meu,
    # meus, haver, havia, num (Catalan), quanto, sempre, posso, sua (Italian), vai (Latvian).
    # `foram` passes the screen but is out: a Portuguese headline quoted on a Spanish page would
    # license Portuguese on it (the cross-license ORTHO_ONLY describes).
    'Portuguese': 'agora ainda ajuda alem alguem algum alguma algumas aos apos aquela aquelas aquele aqueles assim atraves bem cada comigo como comunidade cujo das dele deles demais depois desde disso dos ela elas embora enquanto entao entre essas esses esta estao estas este estes estou fazem fazendo fazer fez isso lhe lhes mais melhor mesma mesmas mesmo mesmos minha minhas muito muitos nao naquele nenhum nenhuma nesta ninguem nisso nos nossa nossas nosso nossos onde outra outras outro outros para pela pelas pode podem por porque pouco qualquer quando quase que quem sem sendo serao servicos seus sobre suas tambem tem tenho tinha toda todas todo todos tudo uma umas voce vou',
    # `daca` (if) is out though it passes the screen: on immigrant-organization pages it is the
    # acronym DACA.
    'Romanian': 'aceasta acest aceste acesti acum aici ajutor alt alta astfel atat atunci avea avut bine cand care catre cea ceea chiar comunitate deasemenea decat despre doar doua dupa este face facut familii fara fie fiecare fiind foarte fost iar intr intre lor mai multe nici noastra noastre nostri nostru pana pentru pentruca poate prin programe putea serviciile sunt toata toate toti trebuie trei unde unei unui unul',
    'Somali': 'aad adeegyada ama ayaa badan barnaamij bilaash bulshada caawimo dhan hadda haddii halka iyo kale kuwa kuwaas lakiin marka qoysaska sidoo taas waa waxa waxaa waxaad waxaan waxay',
    # `dos` is here so `_SHARED` sees it: unique to Portuguese, it would license Portuguese on
    # Spanish prose. See ORTHO_ONLY for where that costs Portuguese.
    # Screen exception: `necesita` scores 3.3 against Romanian, kept because the `si necesita
    # ayuda` help notice depends on it. If Romanian ever reads beside Spanish, look here first.
    # Refused: aquella, seran, algun, alguna, eres (Catalan); podemos (makes a Portuguese paragraph
    # read Spanish); ese, esa (acronyms); gratis; words Portuguese, Italian, French or Catalan share
    # (aqui, mas, solo, ser and others); sin, hay, son, tan (English); el, y (under three letters).
    # los and las are out: Portuguese writes enclitic -los/-las, and los matches Los Angeles. Do not
    # add them off a frequency list.
    'Spanish': 'ademas ahora alguien algunas algunos aquel aquellas aquellos asi aunque ayuda bajo cada como comunidad cual cuales cualquier cuando cuantas cuanto cuantos debe debemos deben del demas desde despues donde dos ellas ellos entonces entre esas esos esta estaba estaban estan estas este esto estos estoy fue fuera fueron haber habia hace hacemos hacen hacer hacia haciendo hasta haya hemos hizo informacion luego mientras misma mismas mismo mismos mucha muchas mucho muchos muy nadie necesita necesitan ningun ninguna nosotros nuestra nuestras nuestro nuestros otra otras otro otros para pero por porque puede pueden puedes puedo pues que quien quienes segun servicios siempre siendo sobre sus suya suyo tambien tampoco tenemos tiene tienen tienes toda todas todo todos una unas unos usted ustedes',
    'Tagalog': 'amin aming ang bawat bilang dahil din hanggang higit iba inyong ito kami kanilang kapag kayo komunidad lahat libre maaari maari mga mula napaka natin ngunit nila para programa saan serbisyo tulong',
    # The dotless ı (U+0131) does not fold to i under NFKD, so both spellings are listed. A short
    # Turkish help notice clears FUNC_DISTINCT_MIN at exactly four, the smallest margin in the file:
    # look here first if a Turkish notice reads nothing.
    'Turkish': 'aileler ama ancak arasinda arasında artık aynı ayrica ayrıca bana benim bile bir birlikte biz bizim boyle cok cunku daha degil diger diye dogru fakat fazla gibi hepsi hic hizmetler icin icinde ile ilk ise kadar kendi nasıl neden olabilir olan olarak oldu oldugu oldugunu olmak olur once onlarin onların programlar sadece sey simdi sizin sonra tarafından toplum tum ucretsiz veya yapmak yardim yardım yok',
    'Ukrainian': 'abo bezkoshtovno bilshe bude bulo dlia dopomoha duzhe hromada koly mozhna nashe nashi nemaye pislia posluhy prohramy shcho svoyi take tilky tomu tse usi vashi vid vsi vzhe yak yaka yaki yakyy',
    # Short because many Vietnamese function words are two letters (see NAME_KEY_MIN) or fold into
    # other lists. `đ` (U+0111) does not fold to `d`: `được` folds to `đuoc`, so entries are written
    # as the fold produces them, and `dau`/`dong` cannot match `đầu`/`đồng`. Refused as words of
    # other lists: them, nao, lai, con, hay, sau, tai, van, moi, hai, neu, nen, bang, qua, rat.
    'Vietnamese': 'ban boi cac cang chi cho chua chung chuong cong cua cung dau dich dong duoi giua giup hoac hon khac khi khong lam luon mien minh moi nay ngoai nhat nhieu nhu nhung phai phi tat theo thi thoi thuong toi tren trinh trong truoc tung voi đang đay đen đeu đuoc',
}


def _fold(t):
    """Drop diacritics. The word lists are written without them, and a site may drop its own."""
    return ''.join(c for c in unicodedata.normalize('NFKD', t) if not unicodedata.combining(c))


def _fold_offsets(t):
    """`_fold`'s output, plus the index in `t` that each folded character came from.

    The fold is not length-preserving (é contracts, ﬁ expands), so folded offsets cannot slice the
    original; ORTHO_ONLY searches the original for marks the fold destroys.
    """
    if t.isascii():
        return t, list(range(len(t)))
    out, idx = [], []
    norm = unicodedata.normalize
    comb = unicodedata.combining
    for i, ch in enumerate(t):
        if ord(ch) < 128:
            out.append(ch)
            idx.append(i)
        else:
            for c in norm('NFKD', ch):
                if not comb(c):
                    out.append(c)
                    idx.append(i)
    return ''.join(out), idx


# Letters that separate the Cyrillic languages. Ukrainian has і ї є ґ, which Russian does not use;
# Serbian has ј љ њ ћ ђ џ; Macedonian adds ѓ ќ ѕ; Belarusian is the only one with ў; Bulgarian uses
# ъ as an ordinary vowel where Russian uses it as a rare hard sign, so its frequency separates them.
CYRILLIC = [('Belarusian', r'ў'), ('Ukrainian', r'[іїєґ]'), ('Macedonian', r'[ѓќѕ]'),
            ('Serbian', r'[јљњћђџ]')]


# Where the letters do not decide it, the words do. Same principle as the Latin lists: a word two of
# these languages share is evidence for neither, so only the spellings that differ are kept.
# Belarusian is tested before Ukrainian in CYRILLIC, since Belarusian also writes `і` and only it
# writes `ў`.
CYR_FUNC = {
    'Russian': 'что это или есть очень когда чтобы всех может можно было будет они она ещё уже '
               'только наши нашей наша нашего для при этой этом такие',
    'Ukrainian': 'що це або дуже коли щоб усі може можна було буде вони вона ще вже тільки наші '
                 'нашої наша нашого для при цієї цьому такі',
    'Bulgarian': 'който която което които може всички също където когато бъде са се '
                 'нашата нашите нашия този тази това тези',
}


# NAMING THE ETHIOPIC SCRIPT, as `_cyrillic_language` does for Cyrillic. SCRIPTS calls the range
# `Amharic`. ቐ-ቖ (U+1250-1256) are labialized letters only Tigrinya writes, common in service words.
# Words as in CYR_FUNC: shared ones (ግን) drop.
ETHIOPIC = [('Tigrinya', r'[ቐ-ቖ]')]
ETH_FUNC = {
    'Amharic': 'እና ነው ናቸው ውስጥ ላይ ወደ ግን ወይም ይህ እኛ ጋር ሁሉ አለ ነበር እንዲሁም ስለ አይደለም ሲሆን',
    'Tigrinya': 'እዩ እያ እዮም ኣብ ናብ ካብ ንሕና ድማ ከምኡውን እንተ ኣሎ ኣለና ምስ ዘሎ ኣይኮነን እውን ግን ወይ',
}
# Every name an Ethiopic reading can come back under. `Amharic` is both script and language name,
# so an Ethiopic page with neither language's evidence reads `Amharic`.
_ETH_LANGS = set(ETH_FUNC) | {n for n, _ in ETHIOPIC}


# NAMING THE DEVANAGARI SCRIPT (Hindi, Nepali, Marathi), which SCRIPTS names `Hindi`.
#
# Words only: the three share one alphabet. Marathi's ळ is not used, because Hindi writes it in
# borrowed words and Marathi names. Bar as CYR_RX: at least two distinct words of one language and
# strictly more than any other, or the answer is Hindi.
#
# THE WORD BOUNDARY IS NOT \b; read this before editing the list. Vowel signs are combining marks,
# not \w, so `\bहै\b` matches nothing and the list would fail silently. The boundary is instead no
# Devanagari character immediately before or after the word.
DEV_EDGE = 'ऀ-ॿ'
DEV_FUNC = {
    'Hindi': 'है हैं यह वह हम हमारी हमारे आपको किसी कोई नहीं तथा यदि करते सकते रहता बाद लिए जाता थे',
    'Nepali': 'छ छन् छैन हो हुन् गर्न गर्नुहोस् तपाईं तपाईंलाई हामी हाम्रो भएको भएमा सम्म देखि पनि लागि '
              'सक्छौं हुनुहुन्छ भने',
    'Marathi': 'आहे आहेत नाही तुम्हाला तुम्ही आम्ही आमच्या त्यांना मध्ये साठी आणि असेल करतो असते कोणतेही सदैव',
}
_DEV_LANGS = set(DEV_FUNC)


# NAMING THE BENGALI SCRIPT (Bengali, Assamese), which has a letter half. ৰ (U+09F0, the consonant
# r) is in almost every Assamese sentence. ৱ is excluded: Bengali writes it in transliterated names,
# and no Assamese passage contains ৱ without ৰ. Words both languages write drop from BEN_RX by the
# shared count.
BEN_EDGE = 'ঀ-৿'
BENGALI = [('Assamese', r'ৰ')]
BEN_FUNC = {
    'Bengali': 'এবং এর থেকে জন্য আমরা আমাদের তার যে সঙ্গে সব আপনার তাদের হয়েছে অথবা এই হয় আছে কিন্তু বা',
    'Assamese': 'আৰু পৰা বাবে সৈতে নহয় আপোনাক কৰে থাকে নাই দিয়ে এই হয় আছে কিন্তু বা',
}
_BEN_LANGS = set(BEN_FUNC) | {n for n, _ in BENGALI}


# A script run needs function words too, as Latin needs four distinct ones per window, or an
# organization name, a nav column or a date line passes on length. Everyday particles and
# connectives, not service vocabulary, which matches names and menus.
# One-letter Cyrillic words are out ("у" is inside "...Центр у Бостоні"; cf. NAME_KEY_MIN). The
# Cyrillic entry is CYR_FUNC plus the shared prepositions, pronouns and conjunctions CYR_FUNC drops,
# since detecting a sentence is a different question from naming its language.
SCRIPT_FUNC = {
    'Cyrillic': (' '.join(sorted({w for v in CYR_FUNC.values() for w in v.split() if len(w) > 1}))
                 + ' про нас вас них ним нам мы ми ние вие вони они она его його її їх ім им '
                   'від из от над під под перед після после između между към като чрез '
                   'разом ще якщо если ако тому затова поэтому там тут тук'),
    # Modifier 的, aspect 了, copula and locative 是 在, conjunctions 和 与 與; traditional and
    # simplified together. Excluded: 我们 (联系我们, 关于我们 in nav bars), 于 (a surname),
    # 会 (協會, 商會 in organization names).
    'Chinese': '的 了 是 在 和 与 與 为 為 也 都 可以 这 這 那 有 被 把 并 並 或 及 就 但 因为 因為 而',
    'Japanese': 'の は を に が で と も から まで です ます ました ている ており および また',
    # Korean particles are suffixes, so these match inside words. 은 는 이 가 are out: they open
    # ordinary nouns (이민자, 가정) and would match any Korean text, a name included.
    'Korean': '입니다 습니다 합니다 있습니다 하는 에서 으로 그리고 또는 위한 위해 대한 있는 없는 통해 및 하고 부터 까지',
    'Arabic': 'في من على إلى عن مع هذا هذه التي الذي أن ما هو هي نحن كل لكن أو ثم بين عند',
    'Hebrew': 'של את על עם לא זה אנחנו הוא היא כל אבל או גם יש אין כדי אשר מה אנו לנו',
    # Union for Hindi, Nepali and Marathi: this asks whether the run is a sentence, DEV_RX names the
    # language after. DEV_FUNC plus the shared connectives it drops.
    'Hindi': ' '.join(sorted({w for v in DEV_FUNC.values() for w in v.split()}
                             | {'के', 'की', 'का', 'को', 'में', 'से', 'और', 'पर', 'हुए', 'कि', 'था',
                                'आप'})),
    # Union for Bengali and Assamese, as above, plus shared words BEN_FUNC leaves out.
    'Bengali': ' '.join(sorted({w for v in BEN_FUNC.values() for w in v.split()}
                               | {'করে', 'না'})),
    'Thai': 'และ ที่ ของ ใน เป็น ได้ จาก กับ ไม่ มี เรา ให้ จะ หรือ แต่ ก็',
    # Union for Amharic and Tigrinya (told apart later by ETHIOPIC and ETH_RX), derived from
    # ETH_FUNC so the two lists cannot drift.
    'Amharic': ' '.join(sorted({w for v in ETH_FUNC.values() for w in v.split()})),
    'Khmer': 'និង នៅ ក្នុង របស់ ដែល សម្រាប់ ជា នេះ យើង អ្នក បាន ការ ដើម្បី ទៅ មាន ខ្ញុំ តាម ពី ឬ',
    # Matched on the script's own edge, since all four write combining vowel signs (see
    # SCRIPT_FUNC_EDGE).
    'Punjabi': 'ਅਤੇ ਹੈ ਹਨ ਵਿੱਚ ਲਈ ਤੋਂ ਨਾਲ ਨੂੰ ਜਾਂ ਪਰ ਇਹ ਅਸੀਂ ਤੁਹਾਨੂੰ ਕਿਸੇ ਕੋਈ ਸਾਰੇ ਹੁੰਦਾ ਰਹਿੰਦਾ ਸਕਦੇ ਨਹੀਂ ਜੋ ਕਿ',
    'Gujarati': 'અને છે માટે સાથે અમે તમને કોઈ પણ કે જે હોય છીએ શકીએ નથી થી પર તથા',
    'Tamil': 'மற்றும் ஒரு இந்த அந்த நாங்கள் எங்கள் உங்கள் இல்லை உள்ளது உள்ளன ஆகும் மட்டும் ஆனால் '
             'அல்லது வரை போது கூட என்று என்ற அவர்கள் நமது உள்ள அது இது',
    'Telugu': 'మరియు ఒక మేము మీకు లేదు ఉంది ఉంటుంది కోసం నుండి వరకు కానీ లేదా అయితే ప్రతి వారు తో',
    # Armenian and Georgian use the ordinary \b (no combining vowel signs). Both Armenian `and`
    # spellings, և and եւ, are listed.
    'Armenian': 'և եւ է են որ այս այն մենք ձեզ ձեր մեր համար կամ բայց նաև ինչպես չի չէ ամեն հետ մեջ առանց ու',
    'Georgian': 'და არის არიან რომ ეს ჩვენ თქვენ ჩვენი თქვენი მაგრამ ან როგორც არა თუ ყველა შორის შესახებ '
                'ასევე მათი მისი',
    # Burmese: sentence-final verb markers, not case markers. Written without spaces, so matched as
    # a substring, and case markers would then hit nav nouns (များ in ဝန်ဆောင်မှုများ services).
    'Burmese': 'သည် တယ် မယ် မည် ခဲ့ ဘူး သောကြောင့် ပါတယ် ပါသည် ပါမယ် ကြသည် ကြပါတယ် လိမ့် ပါဘူး',
}
# A Cyrillic word is matched on its boundaries; Chinese, Japanese, Korean, Khmer, Thai and Burmese
# write no spaces between words, so those are matched as substrings. Arabic, Hebrew, Hindi, Bengali
# and Amharic are spaced and take the boundary form. Burmese spaces mark clauses, not words.
SCRIPT_FUNC_SPACED = {'Cyrillic', 'Arabic', 'Hebrew', 'Hindi', 'Bengali', 'Amharic',
                      'Armenian', 'Georgian'}
# WHERE \b IS THE WRONG BOUNDARY. \w excludes combining vowel signs, so `\bका\b` cannot match a
# standalone `का` but does match the start of कार्यक्रम: a fragment test, not a word test. The
# boundary used is no letter of the script's own range on either side.
SCRIPT_FUNC_EDGE = {'Hindi': DEV_EDGE, 'Bengali': BEN_EDGE,
                    'Punjabi': '਀-੿', 'Gujarati': '઀-૿',
                    'Tamil': '஀-௿', 'Telugu': 'ఀ-౿'}


def _longest_first(words):
    """The alternation order: longest first, so a prefix cannot shadow the word it is a prefix of.

    The word itself is the tie-break key: length alone leaves equal-length words in per-process
    set order, which would change the constant gate across processes.
    """
    return sorted(set(words), key=lambda w: (-len(w), w))


def _script_func_pattern(script, words):
    """The pattern one SCRIPT_FUNC entry is matched by: an edge, a word boundary or a substring."""
    alts = '|'.join(re.escape(w) for w in _longest_first(words.split()))
    edge = SCRIPT_FUNC_EDGE.get(script)
    if edge is not None:
        return '(?<![%s])(?:%s)(?![%s])' % (edge, alts, edge)
    return (r'\b(?:%s)\b' if script in SCRIPT_FUNC_SPACED else r'(?:%s)') % alts


SCRIPT_FUNC_RX = {k: re.compile(_script_func_pattern(k, v), re.I)
                  for k, v in SCRIPT_FUNC.items()}
# One distinct particle; two loses ordinary one-sentence prose.
SCRIPT_FUNC_MIN = 1

# CODEBOOK RULE 9 INSIDE A SCRIPT: A CONJUNCTION STANDS IN FOR NO VERB.
#
# In a script one particle stands in for the verb, and a coordinator does not: `X and Y`
# is a label, as bilingual subtitles are written. So at least one particle found must not be a
# coordinator; the lists keep their conjunctions as supporting evidence. The class is coordinators
# only (and, or, but, additive `also`); prepositions, copulas, case markers, complementizers and
# causal subordinators (`因为`) still qualify, since they signal a clause.
SCRIPT_CONNECTIVE = {
    'Amharic': 'እና ወይም ወይ ግን ድማ ከምኡውን እውን እንዲሁም',
    'Arabic': 'أو ثم لكن',
    'Armenian': 'և եւ ու կամ բայց նաև',
    'Bengali': 'এবং আৰু অথবা বা কিন্তু',
    'Chinese': '和 与 與 或 及 但 并 並 而',
    'Cyrillic': 'или або също',
    'Georgian': 'და ან მაგრამ ასევე',
    'Gujarati': 'અને તથા પણ',
    'Hebrew': 'או אבל גם',
    'Hindi': 'और आणि तथा पनि',
    'Japanese': 'と および また',
    'Khmer': 'និង ឬ',
    'Korean': '그리고 또는 및',
    'Punjabi': 'ਅਤੇ ਜਾਂ ਪਰ',
    'Tamil': 'மற்றும் அல்லது ஆனால் கூட',
    'Telugu': 'మరియు లేదా కానీ',
    'Thai': 'และ หรือ แต่ ก็',
}
# lowercased, because `_script_prose` compares lowercased match text; Armenian is the one script
# here with case, and `Ամեն` and `ամեն` are one word
SCRIPT_CONNECTIVE_SET = {k: frozenset(w.lower() for w in v.split())
                         for k, v in SCRIPT_CONNECTIVE.items()}
# How far either side of the qualifying run the particle may be, in characters. A Latin word
# mid-sentence (a URL, COVID-19) splits one sentence into two runs, and the particle may be in the
# other one.
SCRIPT_FUNC_WINDOW = 200


COVERED = (set(FUNC) | {n for n, _ in SCRIPTS} | set(CYR_FUNC) |
           {n for n, _ in CYRILLIC} | {'Cyrillic'} | _ETH_LANGS | _DEV_LANGS | _BEN_LANGS)

# Languages read from their SCRIPT rather than a Latin word list; `_evidence_rules` tests this set
# to decide whether codebook rule 7 decided a finding.
SCRIPT_LANGUAGES = ({n for n, _ in SCRIPTS} | set(CYR_FUNC) | {n for n, _ in CYRILLIC}
                    | {'Cyrillic'} | _ETH_LANGS | _DEV_LANGS | _BEN_LANGS)


def _cyrillic_language(text):
    """Name the Cyrillic language from the letters and words that differ."""
    # these letters do not exist in Russian at all, so one is already evidence
    for name, pat in CYRILLIC:
        if re.search(pat, text):
            return name
    scored = sorted(((len({m.group(0).lower() for m in rx.finditer(text)}), k)
                     for k, rx in CYR_RX.items()), reverse=True)
    if scored and scored[0][0] >= 2 and scored[0][0] > scored[1][0]:
        return scored[0][1]
    cyr = len(re.findall(r'[а-яА-ЯёЁ]', text))
    if cyr >= 20 and len(re.findall(r'ъ', text, re.I)) / cyr > 0.01:
        return 'Bulgarian'               # an ordinary vowel in Bulgarian, a rare sign in Russian
    if cyr >= 20 and _ft() is not None:
        # a Bulgarian sentence with none of its own listed words is asked of the identifier before
        # it is called Russian
        code, conf = _lid(' '.join(text.split())[:2000])
        if code == 'bg' and conf >= 0.5:
            return 'Bulgarian'
    # Every other Cyrillic language here has a letter Russian does not, so Cyrillic showing none
    # of them is Russian. Below that much text nothing is claimed beyond the script.
    return 'Russian' if cyr >= 20 else 'Cyrillic'


def _ethiopic_language(text):
    """Name the Ethiopic language from the letters and words that differ.

    Same steps as `_cyrillic_language`, but falls back to `Amharic`, so it can move a page to
    Tigrinya and never to nothing.
    """
    for name, pat in ETHIOPIC:
        if re.search(pat, text):
            return name
    scored = sorted(((len({m.group(0).lower() for m in rx.finditer(text)}), k)
                     for k, rx in ETH_RX.items()), reverse=True)
    if scored and scored[0][0] >= 2 and scored[0][0] > scored[1][0]:
        return scored[0][1]
    return 'Amharic'


def _devanagari_language(text):
    """Name the Devanagari language from the grammatical words that differ.

    Word scoring only, since the languages share one alphabet (see DEV_FUNC on Marathi's ळ): two
    distinct words of one language and strictly more than any other, else `Hindi`.
    """
    scored = sorted(((len({m.group(0) for m in rx.finditer(text)}), k)
                     for k, rx in DEV_RX.items()), reverse=True)
    if scored and scored[0][0] >= 2 and scored[0][0] > scored[1][0]:
        return scored[0][1]
    return 'Hindi'


def _bengali_language(text):
    """Name the Bengali-script language from the letter and the words that differ.

    Both steps of `_cyrillic_language`; falls back to `Bengali`, never to nothing.
    """
    for name, pat in BENGALI:
        if re.search(pat, text):
            return name
    scored = sorted(((len({m.group(0) for m in rx.finditer(text)}), k)
                     for k, rx in BEN_RX.items()), reverse=True)
    if scored and scored[0][0] >= 2 and scored[0][0] > scored[1][0]:
        return scored[0][1]
    return 'Bengali'


# NAMING THE ARABIC SCRIPT. Arabic, Persian, Urdu, Pashto, Sorani and Uyghur share the range, and
# the Arabic particles ما and من are ordinary Persian. Letters decide.
# ONE CANDIDATE OR NONE: where two languages' letters share a page both are present, so a
# second candidate keeps the script name rather than losing one of them.
# Uyghur writes پ چ ژ گ too, so ۈ ۋ ڭ keep it out of the Persian rule. Limit: an Arabic page with no
# distinctive letter beside a Persian passage reads Persian.
ARABIC_SCRIPT = [('Kurdish', r'[ڕڵێ]'), ('Pashto', r'[ځڅډړږښڼټۍ]'),
                 ('Urdu', r'[ٹڈڑںۓ]'), ('Persian', r'[پچژگ]')]
UYGHUR_ONLY = re.compile(r'[ۈۋڭ]')

# The second half: whether ARABIC is on the page too, so one Persian letter (a surname) in Arabic
# prose does not make it Persian. The words are SCRIPT_FUNC's Arabic list minus the seven Persian,
# Urdu and Pashto share with it, derived so the two cannot drift.
PERSIAN_SHARED_ARABIC = ('من', 'ما', 'أن', 'كل', 'هو', 'هي', 'أو')
ARABIC_ONLY = re.compile(
    r'\b(?:%s)\b' % '|'.join(w for w in SCRIPT_FUNC['Arabic'].split()
                             if w not in PERSIAN_SHARED_ARABIC))


def _arabic_language(text):
    """Name the Arabic-script language from the letters that differ, or keep the script name."""
    if UYGHUR_ONLY.search(text) or ARABIC_ONLY.search(text):
        return 'Arabic'
    seen = [name for name, pat in ARABIC_SCRIPT if re.search(pat, text)]
    return seen[0] if len(seen) == 1 else 'Arabic'


# The identifier (176 languages) is used only for languages the package's word lists cannot
# express; on covered ones it trades specificity away. A block shorter than this is not enough for
# it to be right about. Lithuanian is covered and never comes through here.
# Blocks of 60-140 characters are mostly widget output, menus and injected spam, which no
# confidence threshold stops. The cost is that one-sentence language-assistance notices are
# discarded. AUX_MIN_BLOCKS 2 -> 1 admits single notices; AUX_MIN_BLOCK 140 -> 60 admits the spam,
# so the two should not move together.
AUX_MIN_BLOCK = 140
AUX_NOISE = {'en', 'la', 'cy', 'br', 'an', 'gd', 'ga', 'fo'}   # what it returns on English boilerplate
# `ckb` reports as `Kurdish`. `ne` is not added: Nepali is in COVERED via DEV_FUNC, so the entry
# could never fire.
AUX_ISO = {'bo': 'Tibetan', 'ckb': 'Kurdish',
           'lt': 'Lithuanian', 'et': 'Estonian', 'cs': 'Czech', 'sk': 'Slovak', 'sl': 'Slovenian',
           # lid.176 answers `no`/`nn` for Norwegian more often than `nb`; all three give one name.
           'el': 'Greek', 'fi': 'Finnish', 'sv': 'Swedish',
           'nb': 'Norwegian', 'no': 'Norwegian', 'nn': 'Norwegian', 'da': 'Danish',
           'nl': 'Dutch', 'fa': 'Persian', 'ur': 'Urdu', 'sw': 'Swahili', 'ms': 'Malay',
           # Pashto: Arabic script, so only the AUX_SCRIPT letter gate makes `ps` sound.
           'ps': 'Pashto',
           'af': 'Afrikaans', 'az': 'Azerbaijani', 'ka': 'Georgian', 'hy': 'Armenian',
           'kk': 'Kazakh', 'ky': 'Kyrgyz', 'uz': 'Uzbek', 'mn': 'Mongolian', 'si': 'Sinhala',
           'ta': 'Tamil', 'te': 'Telugu', 'ml': 'Malayalam', 'kn': 'Kannada', 'gu': 'Gujarati',
           'pa': 'Punjabi', 'mr': 'Marathi', 'or': 'Odia', 'as': 'Assamese', 'lo': 'Lao',
           'jv': 'Javanese', 'yo': 'Yoruba', 'ha': 'Hausa', 'zu': 'Zulu', 'xh': 'Xhosa',
           # The Tagalog word list (shared `ang`, `mga`, `sa`, `ng`) also fires on Ilocano and
           # Cebuano, so these read `Ilocano, Tagalog` and `Cebuano, Tagalog`; the three are not
           # separated on grammatical words.
           'ilo': 'Ilocano', 'ceb': 'Cebuano',
           # 'ga' is also in AUX_NOISE, tested first, so Irish never fires (langid answers 'ga' on
           # English boilerplate). A test pins the overlap, so enabling Irish means changing it.
           'mt': 'Maltese', 'is': 'Icelandic', 'ga': 'Irish', 'eu': 'Basque', 'ca': 'Catalan',
           'gl': 'Galician'}


# One block is not a reading: on English pages with names and addresses the identifier returns
# Basque, Maltese, Javanese or Swahili. Applies only to the auxiliary reader.
AUX_MIN_BLOCKS = 2


# Block splitting, which the two-block minimum depends on: a block is a sentence. Urdu and Pashto
# end sentences with U+06D4, without which a whole page is one block. Latin marks need whitespace
# after them (`3.5`, `example.org`); U+06D4 does not. Danda, khan, Burmese and Amharic stops and
# U+061F are excluded: they add wrong readings.
# One constant, because `_aux_languages`, `language_coverage` and `_aux_quote` must split alike.
AUX_SPLIT = re.compile(r'(?<!\s)\s+\|\|\s+|(?<=[.!?。？！])\s+'
                       r'|(?<=۔)\s*')


# A language in a script the text does not contain is impossible whatever the identifier says.
# Pashto's gate is its ten own letters, since the Arabic range would admit any Arabic or Persian
# page answered `ps`.
AUX_SCRIPT = {'Urdu': 'Arabic', 'Persian': 'Arabic', 'Pashto': 'Pashto', 'Kurdish': 'Sorani',
              'Kazakh': 'Cyrillic', 'Kyrgyz': 'Cyrillic',
              'Mongolian': 'Cyrillic', 'Georgian': 'Georgian', 'Armenian': 'Armenian',
              'Greek': 'Greek', 'Sinhala': 'Sinhala', 'Tamil': 'Tamil', 'Telugu': 'Telugu',
              'Malayalam': 'Malayalam', 'Kannada': 'Kannada', 'Gujarati': 'Gujarati',
              'Punjabi': 'Gurmukhi', 'Marathi': 'Devanagari', 'Odia': 'Odia',
              'Assamese': 'Bengali', 'Lao': 'Lao',
              'Tibetan': 'Tibetan'}
AUX_SCRIPT_RX = {
    'Arabic': re.compile(r'[؀-ۿݐ-ݿ]'), 'Cyrillic': re.compile(r'[Ѐ-ӿ]'),
    'Tibetan': re.compile(r'[ༀ-࿿]'),
    # Pashto letters absent from Arabic, Persian and Urdu; the retroflexes are different codepoints
    # from Urdu's look-alikes (ټ U+067C, ٹ U+0679). ې is left out (Uyghur and Kurdish write it).
    'Pashto': re.compile(r'[ځڅډړږښڼټۍ]'),
    # Sorani: ڕ ڵ ێ, which no other language here writes. ۆ is left out because Uyghur writes it.
    'Sorani': re.compile(r'[ڕڵێ]'),
    'Georgian': re.compile(r'[Ⴀ-ჿ]'), 'Armenian': re.compile(r'[԰-֏]'),
    'Greek': re.compile(r'[ͰͲ-ϿΆ-ΊΌΎ-ΡΣ-ώ]'), 'Sinhala': re.compile(r'[඀-෿]'),
    'Tamil': re.compile(r'[஀-௿]'), 'Telugu': re.compile(r'[ఀ-౿]'),
    'Malayalam': re.compile(r'[ഀ-ൿ]'), 'Kannada': re.compile(r'[ಀ-೿]'),
    'Gujarati': re.compile(r'[઀-૿]'), 'Gurmukhi': re.compile(r'[਀-੿]'),
    'Devanagari': re.compile(r'[ऀ-ॿ]'), 'Odia': re.compile(r'[଀-୿]'),
    'Bengali': re.compile(r'[ঀ-৿]'), 'Lao': re.compile(r'[຀-໿]'),
}


# Latin-script auxiliary languages need corroborating letters too, or the identifier reports
# Javanese, Malay, Danish and others off English text (a board roster, ADA boilerplate). Each entry
# is letters the orthography needs and English prose lacks; shared diacritics are fine, since the
# gate corroborates a langid answer and does not separate neighbors.
AUX_LATIN_RX = {
    'Lithuanian': re.compile(r'[ąčęėįšųūž]', re.I),
    'Estonian': re.compile(r'[õäöü]', re.I),
    'Czech': re.compile(r'[řůě]', re.I),
    'Slovak': re.compile(r'[ľĺŕô]', re.I),
    'Slovenian': re.compile(r'[čšž]', re.I),
    'Danish': re.compile(r'[æøå]', re.I),
    'Norwegian': re.compile(r'[æøå]', re.I),
    'Swedish': re.compile(r'[åäö]', re.I),
    'Finnish': re.compile(r'[äö]', re.I),
    'Icelandic': re.compile(r'[þðæö]', re.I),
    'Maltese': re.compile(r'[ħġżċ]', re.I),
    'Afrikaans': re.compile(r'[êôûëï]', re.I),
    'Catalan': re.compile(r'[çàèò]', re.I),
    'Galician': re.compile(r'[ñáéíóú]', re.I),
    'Azerbaijani': re.compile(r'[əğışç]', re.I),
    'Hausa': re.compile(r'[ɓɗƙƴ]', re.I),
    'Yoruba': re.compile(r'[ẹọṣ]', re.I),
}
# ASCII-written auxiliary languages, where no letter can corroborate, are gated on closed-class
# words (conjunctions, adpositions, demonstratives, negators). Two DISTINCT items are required, as
# one can be a name. This corroborates an identifier answer, so short lists suffice.
AUX_LATIN_WORDS = {
    'Swahili': re.compile(r'\b(?:kwa|katika|kwamba|lakini|kama|kila|bila|sana|wakati|kwenye|'
                          r'wetu|yetu|zote|wote|hivyo|kuhusu|hadi|tangu|karibu|pia)\b', re.I),
    # Indonesian has its own FUNC list, so only Malaysian forms are here (`kerana`/`karena`,
    # `pejabat`/`kantor`), or Indonesian corroborates as Malay; `mereka`, `kepada`, `antara`,
    # `kami`, `boleh` are out because Indonesian writes them.
    'Malay': re.compile(r'\b(?:kerana|daripada|maklumat|percuma|perkhidmatan|khidmat|pejabat|'
                        r'mesyuarat|bilik|wang|cawangan)\b', re.I),
    'Javanese': re.compile(r'\b(?:sing|lan|karo|iki|iku|ora|wis|arep|saka|menyang|kanggo|uga|'
                           r'nanging|amarga|supaya|banjur|kabeh|mung|isih|kaya|luwih)\b', re.I),
    'Dutch': re.compile(r'\b(?:het|een|van|voor|met|niet|zijn|aan|ook|maar|deze|wordt|worden|'
                        r'hebben|heeft|naar|door|onder|tussen|omdat|geen|veel|meer|nog|bij)\b',
                        re.I),
    'Basque': re.compile(r'\b(?:eta|dira|dute|duen|izan|egin|ere|baina|edo|hori|hau|gabe|arte|'
                         r'artean|bezala|baino|behar|ahal|ziren|dago|daude)\b', re.I),
    'Uzbek': re.compile(r'\b(?:uchun|bilan|emas|lekin|yoki|ular|bizning|uning|qanday|qachon|'
                        r'hamma|barcha|faqat|yana|endi|keyin|oldin|orqali|haqida)\b', re.I),
    'Xhosa': re.compile(r'\b(?:kwaye|kodwa|ukuba|apho|ngaphandle|kunye|okanye|kuphela|ngoku|'
                        r'phambi|emva|ngoba)\b', re.I),
    'Zulu': re.compile(r'\b(?:futhi|kodwa|ngoba|lapho|khona|phambi|emva|ngaphandle|ngaphakathi|'
                       r'kanye|noma|kuphela|manje|namhlanje)\b', re.I),
}
AUX_LATIN_WORDS_MIN = 2


def _script_allows(name, text):
    rx = AUX_LATIN_RX.get(name)
    if rx is not None:
        return bool(rx.search(text))
    wrx = AUX_LATIN_WORDS.get(name)
    if wrx is not None:
        return len({m.group(0).lower() for m in wrx.finditer(text)}) >= AUX_LATIN_WORDS_MIN
    want = AUX_SCRIPT.get(name)
    return True if not want else bool(AUX_SCRIPT_RX[want].search(text))


# THE ONE PLACE THE IDENTIFIER'S ANSWER IS OVERRULED RATHER THAN VETOED. It often answers Persian
# or Urdu on Sorani, so a veto would read the page as nothing; this renames instead.
# `Kurdish`, not `Sorani Kurdish`, because SWITCHER_ISO gives `ku`, `ckb` and `kmr` one name.
SORANI_NAME = 'Kurdish'
# The two names returned on Sorani text, the only ones this may consume; `ug` is absent because
# Uyghur is a real answer on real pages.
SORANI_HOSTS = ('Persian', 'Urdu')
# every name the auxiliary reader can return, including one that has no identifier code of its own
AUX_NAMES = frozenset(AUX_ISO.values()) | {SORANI_NAME}


def _aux_name(code, block):
    """The language of one block, from langid's answer and the letters the block contains."""
    name = AUX_ISO.get(code)
    if name in SORANI_HOSTS and AUX_SCRIPT_RX['Sorani'].search(block):
        return SORANI_NAME
    return name


# The two names returned on Pashto the identifier misses. Unlike Sorani this ADDS rather than
# renames: the identifier reads Pashto well and the languages share pages, so renaming would take
# Persian off a mixed Persian/Pashto block. A block with a Pashto letter is Pashto by AUX_SCRIPT's
# own standard.
PASHTO_HOSTS = ('Persian', 'Urdu')


def _aux_names(code, block):
    """Every language one block is evidence for. Usually one; two where the letters add Pashto."""
    name = _aux_name(code, block)
    out = [name] if name else []
    if name in PASHTO_HOSTS and AUX_SCRIPT_RX['Pashto'].search(block):
        out.append('Pashto')
    return out


# The auxiliary identifier is fastText lid.176, bundled.
# FT_MIN_CONF IS AN UNEXERCISED GUARD: real readings go well below it and no validated reading
# changes class anywhere from 0.00 to 0.95. If the block minimums are relaxed, make it per
# corroboration class (0.50 own script, 0.90 shared script, 0.95 word list only).
# The model is CC-BY-SA 3.0 (README). Without it the measure differs, so a failed load warns once.
FT_MIN_CONF = 0.5
_FT_MODEL = None
_FT_WARNED = False


def _ft():
    """The bundled lid.176 model, loaded once. None where fasttext cannot load, with one warning."""
    global _FT_MODEL, _FT_WARNED
    if _FT_MODEL is not None:
        return _FT_MODEL
    try:
        import fasttext
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'lid.176.ftz')
        _FT_MODEL = fasttext.load_model(path)
    except Exception as e:
        if not _FT_WARNED:
            _FT_WARNED = True
            warnings.warn('the language identifier could not load (%s: %s), so auxiliary '
                          'languages will not be detected. The languages this package expresses '
                          'itself are unaffected, but readings taken in this environment are not '
                          'comparable with readings taken where it loads. Reinstall with: '
                          'pip install fasttext-predict' % (type(e).__name__, str(e)[:80]),
                          RuntimeWarning, stacklevel=2)
        return None
    return _FT_MODEL


def _lid(block):
    """One block's language code and the model's confidence in it, or ('', 0.0)."""
    model = _ft()
    if model is None:
        return '', 0.0
    labels, probs = model.predict(block.replace('\n', ' '), k=1)
    if not labels:
        return '', 0.0
    return labels[0].replace('__label__', ''), float(probs[0])


# How many distinct writing systems in one block make it a MENU (a row of autonyms), not a passage.
# Four, because Chinese with an English name is three; no prose has four.
MENU_SCRIPTS = 4

# Writing systems, matched as a word anywhere in the Unicode name (the first word is `FULLWIDTH` or
# `MODIFIER` on some Latin). Han, hiragana and katakana are one entry: separately, every Japanese
# page with one English word would be four. Korean is separate (Hangul, Han, Latin is three).
_SCRIPT_WORDS = (
    ('CJK', 'CJK'), ('IDEOGRAPH', 'CJK'), ('HIRAGANA', 'CJK'), ('KATAKANA', 'CJK'),
    ('LATIN', 'LATIN'), ('CYRILLIC', 'CYRILLIC'), ('GREEK', 'GREEK'), ('ARABIC', 'ARABIC'),
    ('HEBREW', 'HEBREW'), ('DEVANAGARI', 'DEVANAGARI'), ('BENGALI', 'BENGALI'),
    ('GURMUKHI', 'GURMUKHI'), ('GUJARATI', 'GUJARATI'), ('ORIYA', 'ORIYA'), ('TAMIL', 'TAMIL'),
    ('TELUGU', 'TELUGU'), ('KANNADA', 'KANNADA'), ('MALAYALAM', 'MALAYALAM'),
    ('SINHALA', 'SINHALA'), ('THAI', 'THAI'), ('LAO', 'LAO'), ('TIBETAN', 'TIBETAN'),
    ('MYANMAR', 'MYANMAR'), ('GEORGIAN', 'GEORGIAN'), ('HANGUL', 'HANGUL'),
    ('ETHIOPIC', 'ETHIOPIC'), ('CHEROKEE', 'CHEROKEE'), ('KHMER', 'KHMER'),
    ('MONGOLIAN', 'MONGOLIAN'), ('ARMENIAN', 'ARMENIAN'), ('SYRIAC', 'SYRIAC'),
    ('THAANA', 'THAANA'), ('NKO', 'NKO'), ('TIFINAGH', 'TIFINAGH'), ('VAI', 'VAI'),
    ('JAVANESE', 'JAVANESE'), ('BALINESE', 'BALINESE'), ('CANADIAN', 'CANADIAN'),
)


def _script_of(ch):
    """The writing system one letter belongs to, or '' where this does not know."""
    name = unicodedata.name(ch, '')
    if not name:
        return ''
    for word, script in _SCRIPT_WORDS:
        if word in name:
            return script
    return ''


def _script_count(block):
    """How many distinct writing systems make up this block; digits and punctuation count as none.

    Stops as soon as the threshold is reached.
    """
    seen = set()
    for ch in block:
        if not ch.isalpha():
            continue
        script = _script_of(ch)
        if script:
            seen.add(script)
            if len(seen) >= MENU_SCRIPTS:
                break
    return len(seen)


# When ONE block may name a language alone: an unbroken run of its own script this long. Counting
# blocks fails both ways: a long passage in one block is real, while a short title in one block
# would decide a class at a minimum of 1. Latin-script auxiliary languages have no AUX_SCRIPT entry
# and never qualify, which also keeps out injected advertising.
AUX_SOLO_RUN = AUX_MIN_BLOCK


def _aux_solo(name, block):
    """Whether this one block contains enough of this language to name it without a second."""
    pat = AUX_SCRIPT_RX.get(AUX_SCRIPT.get(name))
    if pat is None:
        return False
    return _longest_run(block, pat.pattern) >= AUX_SOLO_RUN


#
# The identifier names a language for any text, contact panels included (it answers Esperanto on
# footers of address, phone and opening hours), and `_script_allows` cannot refuse an address. The
# test is the share of tokens written like an address, price or phone number; AUX_LISTING_SHARE is
# a coarse cutoff against a shape.
# Case-sensitive: `VA` and `Rd` are address forms, `de`, `la`, `or` are words.
AUX_LISTING_STATE = frozenset((
    'AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM '
    'NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC').split())
AUX_LISTING_ABBR = frozenset('St Rd Ave Blvd Ln Dr Ct Hwy Pkwy Ste Suite Apt Fl Rm PO Box Tel Fax '
                             'USA'.split())
# A digit or a currency mark anywhere in the token: a telephone number, a post code, a price, a
# room number and an opening time in one test.
AUX_LISTING_MARK = re.compile(r'\d|[$€£¥₹]')
AUX_LISTING_SHARE = 0.29
_AUX_TOKEN = re.compile(r'\S+')
_AUX_TRIM = '.,;:()[]–—|'


def listing_share(block):
    """How much of this block is written the way an address, a price or a telephone number is."""
    tokens = _AUX_TOKEN.findall(block or '')
    if not tokens:
        return 0.0
    n = 0
    for t in tokens:
        t = t.strip(_AUX_TRIM)
        if AUX_LISTING_MARK.search(t) or t in AUX_LISTING_STATE                 or t.rstrip('.') in AUX_LISTING_ABBR:
            n += 1
    return n / len(tokens)


def _aux_asked(block):
    """May the identifier be asked about this block at all?

    One test shared by all three places the auxiliary reader splits blocks, so it never quotes a
    passage it did not count (see AUX_SPLIT). `_aux_languages` keeps its own MENU_SCRIPTS test.
    """
    return len(block) >= AUX_MIN_BLOCK and listing_share(block) <= AUX_LISTING_SHARE


def _aux_languages(text, covered):
    """Languages this package cannot express, read by the identifier a block at a time."""
    if _ft() is None:
        return []
    seen, solo = {}, set()
    for block in AUX_SPLIT.split(text)[:200]:
        if not _aux_asked(block):
            continue
        if _script_count(block) >= MENU_SCRIPTS:
            continue
        code, conf = _lid(block)
        if not code or conf < FT_MIN_CONF or code in AUX_NOISE:
            continue
        for name in _aux_names(code, block):
            if name not in covered and _script_allows(name, block):
                seen[name] = seen.get(name, 0) + 1
                if _aux_solo(name, block):
                    solo.add(name)
    return sorted(n for n, c in seen.items() if c >= AUX_MIN_BLOCKS or n in solo)


# CONNECTED PROSE THE WORD LISTS MISS. FUNC leaves out the commonest words of each language (Spanish
# `de la los en es no son` are names and English too), so a plain paragraph can clear no window. The
# identifier is asked a sentence at a time and a language is read off a RUN of consecutive sentences
# it names, never off one label: on a list of place names it answers below the threshold, on a
# roster of personal names it answers English. Only languages FUNC already covers, so nothing new
# can be named this way.
PROSE_LID = {'es': 'Spanish', 'pt': 'Portuguese', 'fr': 'French', 'it': 'Italian', 'de': 'German',
             'sq': 'Albanian', 'so': 'Somali', 'ht': 'Haitian Creole', 'tl': 'Tagalog',
             'vi': 'Vietnamese', 'pl': 'Polish', 'ro': 'Romanian', 'tr': 'Turkish',
             'hu': 'Hungarian', 'id': 'Indonesian', 'lv': 'Latvian', 'lt': 'Lithuanian',
             'om': 'Oromo', 'bs': 'Bosnian/Croatian/Serbian', 'hr': 'Bosnian/Croatian/Serbian'}
PROSE_PIECE_MIN = 20       # a shorter sentence neither joins nor breaks a run
PROSE_PIECE_CONF = 0.6     # every sentence of the run
PROSE_RUN_CONF = 0.85      # at least one sentence of the run
PROSE_RUN_MIN = 140        # characters, AUX_MIN_BLOCK's figure
PROSE_PIECES_MAX = 600
# A sentence of prose is written mostly in lower case; a calendar row or a list of titles, which
# the identifier can misname at high confidence, is not.
PROSE_LOWER_SHARE = 0.5
# Letter-spaced display type ("Y o u r  w e l l n e s s  j o u r n e y") is English the identifier
# names Spanish or French. A sentence where this share of the words are single letters is not
# asked about.
PROSE_SINGLE_LETTER_SHARE = 0.5
_PROSE_WORD = re.compile(r"[^\W\d_]+", re.U)


def _prose_shape(piece):
    """Whether one sentence is written the way running text is: most of its words in lower case."""
    words = _PROSE_WORD.findall(piece)
    if len(words) < 3:
        return False
    if sum(1 for w in words if len(w) == 1) / len(words) > PROSE_SINGLE_LETTER_SHARE:
        return False
    return sum(1 for w in words if w[0].islower()) / len(words) >= PROSE_LOWER_SHARE


def _prose_runs(text):
    """Where the identifier reads a run of connected sentences in one covered language.

    Returns {language: (start, end)} for the first qualifying run of each, offsets into `text`.
    """
    if not text or _ft() is None:
        return {}
    out = {}
    pos, pieces = 0, []
    for m in AUX_SPLIT.finditer(text):
        pieces.append((pos, m.start()))
        pos = m.end()
        if len(pieces) >= PROSE_PIECES_MAX:
            break
    else:
        pieces.append((pos, len(text)))
    lang, start, end, size, best = None, 0, 0, 0, 0.0

    def close():
        if lang and size >= PROSE_RUN_MIN and best >= PROSE_RUN_CONF and lang not in out:
            out[lang] = (start, end)

    for a, b in pieces:
        piece = text[a:b].strip()
        if len(piece) < PROSE_PIECE_MIN:
            continue
        name, conf = None, 0.0
        if listing_share(piece) <= AUX_LISTING_SHARE and _prose_shape(piece):
            code, conf = _lid(piece)
            name = PROSE_LID.get(code) if conf >= PROSE_PIECE_CONF else None
        if name and name == lang:
            end, size, best = b, size + len(piece), max(best, conf)
            continue
        close()
        lang, start, end, size, best = name, a, b, (len(piece) if name else 0), conf
    close()
    return out


def languages_in(text, min_chars=200, aux=True, exclude=(), script_words=True):
    """Which languages the words and letters in this text actually prove.

    `min_chars` is unused, kept for callers. `exclude` is the site's own name (codebook rule 8),
    found by the caller via `_site_names`; this remains a pure function of the text. `script_words`
    requires script-language runs to contain function words too (see SCRIPT_FUNC).
    """
    if not text:
        return []
    out = []
    names = _name_keys(exclude)
    # one composed form: decomposed Hangul is outside the syllable range, and a combining mark
    # splits a Cyrillic run
    text = _nfc(text)
    body = _without_names(text, exclude) if exclude else text
    for name, rx in SCRIPTS:
        # a paragraph in every script; a short run is a heading
        if _longest_run(body, rx, names,
                        lang=name if script_words else None) < SCRIPT_RUN.get(name,
                                                                              SCRIPT_RUN_DEFAULT):
            continue
        # kanji with kana around it is Japanese; kanji without is Chinese
        if name == 'Japanese' and not KANA.search(body):
            continue
        if name == 'Chinese' and len(KANA.findall(body)) >= KANA_NOT_CHINESE:
            continue
        if name == 'Cyrillic':
            name = _cyrillic_language(body)
        elif name == 'Arabic':
            name = _arabic_language(body)
        elif name == 'Amharic':
            name = _ethiopic_language(body)
        elif name == 'Hindi':
            name = _devanagari_language(body)
        elif name == 'Bengali':
            name = _bengali_language(body)
        out.append(name)
    folded, offsets = _fold_offsets(body)
    hits_by_lang = collections.defaultdict(list)
    get_langs = _FUNC_WORD_LANGS.get
    for m in _FUNC_TOK_RX.finditer(folded):
        w = m.group(0).lower()
        langs = get_langs(w)
        if langs is not None:
            pos = m.start()
            for lg in langs:
                hits_by_lang[lg].append((pos, w))
    english = hits_by_lang.get(ENGLISH, ())
    for name in FUNC_RX:
        lang_hits = hits_by_lang.get(name)
        if not lang_hits:
            continue
        spans = _func_spans(name, body, folded, offsets, english, pre_hits=lang_hits)
        if not spans:
            continue
        only = FUNC_ONLY_RX.get(name)
        if only is None or only.search(folded):
            out.append(name)
            continue
        ortho = ORTHO_ONLY.get(name)
        if ortho is not None and any(ortho.search(_nfc(_window(body, offsets, s))) for s, _e in spans):
            out.append(name)
    out += [name for name in _prose_runs(body) if name not in out]
    if aux:
        out += _aux_languages(body, COVERED)
    return sorted(set(out))


# The codebook asks for a paragraph, not a label: four distinct function words inside one window,
# not scattered across a page.
PARA_WINDOW = 500
PARA_WORDS = 4
# VIETNAMESE WITHOUT ITS MARKS IS A LIST OF NAMES. Folded, the listed words are also given and
# family names (`Trong`, `Khong`, `Dong`, `Nhu`, `Thi`, `Ban`), so a gallery of donors' names would
# read Vietnamese. Written Vietnamese puts a mark on nearly every word, so a window counts only when it has
# PARA_WORDS distinct words with a letter only Vietnamese writes: a-breve, d-bar, the horned o and u,
# i and u with tilde, and the hook, dot and stacked tone letters. The accents Spanish, French and
# Portuguese share (acute, grave, circumflex, a and o with tilde) are left out, or four Spanish
# surnames in the same list would pass the test.
MARKED_WORD_RX = {
    'Vietnamese': re.compile(
        '(?<![^\\W\\d_])[^\\W\\d_]*[\u0103\u0111\u01a1\u01b0\u0129\u0169\u1ea0-\u1ef9][^\\W\\d_]*', re.I),
}


def _in_one_paragraph(hits, window=PARA_WINDOW, need=PARA_WORDS):
    """Do enough distinct matches fall inside one window of connected text?"""
    for i, (start, _w) in enumerate(hits):
        seen = set()
        for j in range(i, len(hits)):
            pos, w = hits[j]
            if pos - start > window:
                break
            seen.add(w)
            if len(seen) >= need:
                return True
    return False


def _paragraph_spans(hits, window=PARA_WINDOW, need=PARA_WORDS):
    """Where those windows are, as (start, end) offsets in the folded text.

    Same search as `_in_one_paragraph`, reporting positions for ORTHO_ONLY. Overlapping windows
    collapse into one; non-empty exactly when `_in_one_paragraph` returns True.
    """
    out = []
    for i, (start, _w) in enumerate(hits):
        seen = set()
        for j in range(i, len(hits)):
            pos, w = hits[j]
            if pos - start > window:
                break
            seen.add(w)
            if len(seen) >= need:
                if not out or start > out[-1][1]:
                    out.append((start, pos))
                break
    return out


# THE WINDOW MUST BE PROSE IN THE LANGUAGE, NOT ENGLISH WORDS THAT SPELL ITS FUNCTION WORDS. The
# lists share spellings with English and with names: `aide est plus pour sans aux` can be an
# English sentence, and `Del De La Dos Como Para` a staff directory. Two tests on the span that
# holds the four distinct words:
#   - it holds fewer than ENGLISH_IN_SPAN distinct English function words, or the sentences its
#     words stand in are not English to the identifier. The second half is for a form printed line
#     by line in two languages ("Must be able to meet all criteria above. Debe poder cumplir todos
#     los criterios anteriores."), where English sentences stand between the Spanish ones;
#   - FUNC_LOWER_MIN of its distinct words is written some other way than as a name, with one
#     leading capital in the middle of a line. Lower case, all capitals and the first word of a
#     sentence all count, so a capitalized menu, a notice set in capitals, German (whose listed
#     nouns are capitalized) and a heading over its paragraph are still read. The test refuses
#     the span in which every listed word is a name.
# A language whose words have marks (MARKED_WORD_RX) needs MARKED_LOWER_MIN of them in lower case
# where the window has any lower-case letter, since a list of marked names has none.
ENGLISH_IN_SPAN = 2
FUNC_LOWER_MIN = 1
MARKED_LOWER_MIN = 2


def _token(body, offsets, pos, word):
    """The characters of `body` a folded match came from."""
    return body[offsets[pos]:offsets[min(pos + len(word) - 1, len(offsets) - 1)] + 1]


# what may stand between the start of a line and its first word: space, an opening quotation mark or
# bracket, a bullet or a list dash
_LINE_LEAD = (' ' + chr(9) + chr(0xa0) + '"' + "'" + chr(0x2018) + chr(0x201c) + chr(0xab) + '('
              + chr(0x2022) + chr(0xb7) + '*-' + chr(0x2013) + chr(0x2014))


def _opens_sentence(body, at):
    """Whether the word at `at` is the first of a sentence or a line, where any word is capitalized.

    A form printed line by line in two languages opens each Spanish line with `Puede`, `Debe`.
    """
    k = at - 1
    while k >= 0 and body[k] in _LINE_LEAD:
        k -= 1
    return k < 0 or bool(_SENTENCE_EDGE.match(body[k]))


def _name_cased(tok):
    """Whether a word is written with one leading capital, as a name is."""
    return tok[:1].isupper() and (len(tok) == 1 or tok[1:].islower())


_SENTENCE_EDGE = re.compile('[.!?|/:;' + chr(10) + chr(0xbf) + chr(0xa1) + chr(0x2014) + chr(0x201c) + chr(0x201d) + chr(34) + ']')
ENGLISH_SENTENCE_CONF = 0.5
_SENTENCE_REACH = 300


def _in_english_sentences(body, offsets, hits):
    """Whether most of these matched words stand in sentences the identifier reads as English.

    False without the identifier, so a reading does not depend on its being installed to refuse.
    """
    if _ft() is None or not hits:
        return False
    seen, english = {}, 0
    for pos, word in hits:
        at = offsets[pos]
        # with no edge near, a fixed cell of the page, so a page that is one long line asks the
        # identifier once per cell and not once per word
        cell = at // _SENTENCE_REACH * _SENTENCE_REACH
        a = max((m.end() for m in _SENTENCE_EDGE.finditer(body, max(0, at - _SENTENCE_REACH), at)), default=cell)
        m = _SENTENCE_EDGE.search(body, at, at + _SENTENCE_REACH)
        b = m.start() if m else min(len(body), cell + 2 * _SENTENCE_REACH)
        if (a, b) not in seen:
            code, conf = _lid(body[a:b].strip())
            seen[(a, b)] = code == 'en' and conf >= ENGLISH_SENTENCE_CONF
        english += seen[(a, b)]
    return english * 2 > len(hits)


def _func_spans(name, body, folded, offsets, english=None, pre_hits=None):
    """The spans of `folded` where `name` is read as connected prose, as (start, end) offsets.

    `english` is the sorted list of positions and words of English function words in `folded`
    (None reads without that test). One search for `languages_in` and `_quote`, so the passage
    quoted is one the reading is based on.
    """
    rx = FUNC_RX.get(name)
    if rx is None or not offsets:
        return []
    hits = pre_hits if pre_hits is not None else [
        (m.start(), m.group(0).lower()) for m in rx.finditer(folded)
    ]
    if len({w for _, w in hits}) < FUNC_DISTINCT_MIN:
        return []
    spans = _paragraph_spans(hits)
    if name == ENGLISH or not spans:
        return spans
    marked = MARKED_WORD_RX.get(name)
    starts = [p for p, _ in hits]
    eng_at = [p for p, _ in english] if english else []
    keep = []
    for s, e in spans:
        inside = hits[bisect.bisect_left(starts, s):bisect.bisect_right(starts, e)]
        if (english and len({english[k][1] for k in range(bisect.bisect_left(eng_at, s),
                                                          bisect.bisect_right(eng_at, e))}) >= ENGLISH_IN_SPAN
                and _in_english_sentences(body, offsets, inside)):
            continue
        low = {w for pos, w in inside
               if not _name_cased(_token(body, offsets, pos, w)) or _opens_sentence(body, offsets[pos])}
        if len(low) < FUNC_LOWER_MIN:
            continue
        if marked is not None:
            seg = _nfc(_window(body, offsets, s))
            words = marked.findall(seg)
            if len({w.lower() for w in words}) < PARA_WORDS:
                continue
            if (any(c.islower() for c in seg)
                    and len({w for w in words if w == w.lower()}) < MARKED_LOWER_MIN):
                continue
        keep.append((s, e))
    return keep


# A SPELLING ONE OF A PAIR WRITES AND THE OTHER CANNOT, as a second license for a reading, since
# `_SHARED` strips most everyday Spanish/Portuguese words.
# Spanish: ñ ¿ ¡. Portuguese: `-ção`/`-ções` (bare ã õ rejected: Vietnamese writes them).
# THE MARK MUST FALL INSIDE THE WINDOW THAT FIRED, not elsewhere on the page. An added license
# cannot remove a reading.
ORTHO_ONLY = {
    'Spanish': re.compile('[ñÑ¿¡]'),
    'Portuguese': re.compile('ção|ções', re.I),
}


def _window(body, offsets, start, window=PARA_WINDOW):
    """One paragraph window, taken out of the ORIGINAL text from folded offsets.

    Both ends are folded-character counts mapped back to `body`, measured from the first function
    word, where `_paragraph_spans` opened the window.
    """
    if not offsets:
        return ''
    a = offsets[start]
    b = offsets[min(start + window, len(offsets) - 1)] + 1
    return body[a:b]


# How much of a page a language must span to be a page in it, not an English page with a passage
# (rule 10); "home page or not" is a different question.
PAGE_COVERAGE = 0.5
# how far either side of a function word the language is taken to extend, in characters
COVERAGE_WINDOW = 100
# Rule 3: a page giving the language side by side with English counts as a page in it when the
# language's part stands on its own, that is a reader who has only that language gets the page.
# Measured as a share of at least BILINGUAL_COVERAGE and at least BILINGUAL_MIN_CHARS characters of
# the language: a parallel translation clears both, a notice or a paragraph in an English page
# clears neither.
BILINGUAL_COVERAGE = 0.3
BILINGUAL_MIN_CHARS = 600


def _bilingual_min_chars(lang):
    """BILINGUAL_MIN_CHARS for this language's script: a character of Chinese, Japanese or Korean
    conveys more than one of Spanish, so the bar scales as the per-script run length does (rule 3's
    "the length a passage needs differs between scripts")."""
    return BILINGUAL_MIN_CHARS * SCRIPT_RUN.get(lang, SCRIPT_RUN_DEFAULT) / SCRIPT_RUN_DEFAULT


def _is_page(body, cov, lang=''):
    """Is the language's share of this page a page in it (rule 3)? An unmeasurable share is a page.

    A character of Chinese, Japanese or Korean conveys what two of a Latin script do, so the share
    those scripts are measured in (characters) is weighted by the same per-script ratio the run
    length uses before it is compared.
    """
    if cov is None:
        return True
    share = min(1.0, cov * SCRIPT_RUN_DEFAULT / SCRIPT_RUN.get(lang, SCRIPT_RUN_DEFAULT))
    if share >= PAGE_COVERAGE:
        return True
    return share >= BILINGUAL_COVERAGE and cov * len(body or '') >= _bilingual_min_chars(lang)


def _coverage_script(lang):
    """The character range that is proof of this language, when it has one."""
    for name, pat in SCRIPTS:
        if name == lang:
            return pat
    # the Cyrillic languages are named from letters and words inside one range
    if lang in CYR_FUNC or lang in {n for n, _ in CYRILLIC}:
        return r'[Ѐ-ӿ]'
    # and the Ethiopic ones the same way, so a Tigrinya finding is measurable rather than None
    if lang in _ETH_LANGS:
        return r'[ሀ-፿]'
    if lang in _DEV_LANGS:
        return r'[ऀ-ॿ]'
    if lang in _BEN_LANGS:
        return r'[ঀ-৿]'
    return None


def language_coverage(text, lang):
    """How much of `text` this language spans, 0..1, or None when it cannot be measured.

    Script languages are measured by characters, Latin-script ones by function words spread through
    the text; a langid-only language by the blocks langid agrees with. Callers must read None as a
    page, not a fragment: a missing number must never downgrade a site.
    """
    if not text:
        return None
    best = None
    pat = _coverage_script(lang)
    if pat is not None:
        best = len(re.findall(pat, text)) / len(text)
    rx = FUNC_RX.get(lang)
    if rx is not None:
        folded = _fold(text)
        n = len(folded)
        if n:
            spans = [(max(0, m.start() - COVERAGE_WINDOW), min(n, m.end() + COVERAGE_WINDOW))
                     for m in rx.finditer(folded)]
            covered, end = 0, -1
            for s, e in spans:                      # finditer is in order, so a sweep merges them
                s = max(s, end)
                if e > s:
                    covered += e - s
                    end = e
            cov = covered / n
            best = cov if best is None else max(best, cov)
    if best is not None:
        return min(1.0, best)
    if lang not in AUX_NAMES:
        return None
    if _ft() is None:
        return None
    blocks = [b for b in AUX_SPLIT.split(text)[:200]
              if len(b) >= AUX_MIN_BLOCK]
    if not blocks:
        return None
    # Asks `_aux_name`, the reader's own decision, so Sorani (no code) is measurable. The
    # denominator is every long-enough block, the numerator only blocks `_aux_asked` allows;
    # dropping unasked blocks from the denominator would RAISE coverage on a contact-panel page.
    return (sum(1 for b in blocks if _aux_asked(b) and _aux_name(_lid(b)[0], b) == lang)
            / len(blocks))


def _lookup_language(table, tok):
    """One token against one of the two vocabularies, in the forms a switcher writes it.

    Token and tables are both NFC-composed, or decomposed pages miss every autonym. Returns '' when
    nothing matches. The split before a hyphen runs only on a BCP 47-shaped token (`zh-Hans`,
    `pt-BR`), or Somali `Af-Soomaali` reads as Afrikaans (`af`).
    """
    t = _strip_cf(_nfc((tok or '').strip().lower()))
    if not t:
        return ''
    forms = [t, SWITCHER_TRIM.sub('', t).strip()]
    if BCP47_SHAPE.match(t):
        forms += [t.split('-')[0], t.split('_')[0]]
    for form in forms:
        got = table.get(form)
        if got:
            return got
    return ''


#
# A DECLARATION is the switcher's offer written for a machine; a site can include it with no menu
# `_switcher_groups` can find (a menu rendered from JavaScript). Two sources only: `<link
# hreflang>` in any attribute order, and Wix `siteLanguages`. The gate is one named key decoded as
# JSON, since generic JSON with codes would read country lists and captions.
WIX_SITELANGUAGES = re.compile(r'"siteLanguages"\s*:\s*(\[[^\[\]]{0,20000}\])')
# what a `siteLanguages` entry has to contain before it is read as one
WIX_DECL_FIELDS = ('languageCode', 'url')
DECL_LINK = re.compile(r'<link\b[^>]*>', re.I)
DECL_HREFLANG = re.compile(r'hreflang=["\']([a-zA-Z\-]{2,7})["\']', re.I)
DECL_HREF = re.compile(r'href=["\']([^"\']+)["\']', re.I)
DECL_DEFAULT = 'x-default'


def declared_languages(html, base=''):
    """What the document DECLARES it is published in, as `(languages, unresolved, roots, off_site)`.

    `languages` is sorted, English left out; `unresolved` is the sorted declared tokens with no name
    here; `roots` are the declared addresses, absolute, and same-site when `base` is passed.
    `off_site` is `{'alternates': int, 'languages': list}`: alternates resolving off `base`, and the
    languages named only by off-site alternates; both empty without `base`.

    A declaration is not a reading: nothing here is evidence or is passed to `class_for`. Off-site
    languages are reported, not refused, since a real second domain is indistinguishable from a
    squatter in the document. Consumers filter on `off_site` (`review.needs_human` does).
    """
    names, unresolved, roots = {}, {}, {}
    # per language: was it named by an alternate that stayed on the site, and by one that left it
    on_site_names, off_site_names, off_alternates = {}, {}, [0]

    def _take(tok, href, label=''):
        got = _lookup_language(LANG_CODE, tok) or _lookup_language(LANG_TOKEN, label)
        if got == SWITCHER_ENGLISH:
            return
        if got:
            names.setdefault(got, True)
        else:
            t = (label or tok or '').strip()
            if t:
                unresolved.setdefault(t, True)
        if not href:
            return
        u = _html.unescape(href).strip()
        u = (_join(base, u) if base else u)
        # A non-http address, or any address with no `base`, counts as stayed: leaving was not seen.
        left = bool(base) and u.startswith('http') and not _same_site(base, u)
        if left:
            off_alternates[0] += 1
        if got:
            (off_site_names if left else on_site_names).setdefault(got, True)
        if u.startswith('http') and (not base or not left):
            roots.setdefault(u.rstrip('/').lower(), u)

    for m in DECL_LINK.finditer(html or ''):
        tag = m.group(0)
        hl = DECL_HREFLANG.search(tag)
        hr = DECL_HREF.search(tag)
        if not hl or not hr:
            continue
        code = hl.group(1).strip().lower()
        if code == DECL_DEFAULT or code.startswith('en'):
            continue
        _take(code, hr.group(1))

    for m in WIX_SITELANGUAGES.finditer(html or ''):
        try:
            entries = json.loads(m.group(1))
        except ValueError:
            continue                     # not the structure it named itself; nothing is read
        if not isinstance(entries, list):
            continue
        for e in entries:
            if not isinstance(e, dict) or not all(f in e for f in WIX_DECL_FIELDS):
                continue
            # A language turned off is not on offer; an absent status (older documents) reads as on.
            if str(e.get('status', 'Active')).strip().lower() != 'active':
                continue
            code = str(e.get('languageCode') or '').strip().lower()
            if not code or code == DECL_DEFAULT or code.startswith('en'):
                continue
            _take(code, str(e.get('url') or ''), str(e.get('name') or ''))
    off_site = {'alternates': off_alternates[0],
                'languages': sorted(n for n in off_site_names if n not in on_site_names)}
    return (sorted(names), sorted(unresolved), [roots[k] for k in sorted(roots)], off_site)


#
# The `lang` attribute a document declares about ITSELF, which a screen reader picks its voice from.
# Compared with the text language as in ACT rule `ucwvc8` (tag vs text language).
# An observation only: it moves no class.
LANG_ATTR = re.compile(r'<html\b[^<>]*?\slang\s*=\s*["\']([\w\-]{2,35})["\']', re.I)
# Every `lang` on any element (WCAG 3.1.2 passages). Anchored on leading whitespace so `hreflang`,
# `data-lang` and `xml:lang` are not read as it.
LANG_ATTR_ANY = re.compile(r'\slang\s*=\s*["\']([\w\-]{2,35})["\']', re.I)
# The declared script direction, which no language tag implies. Recorded, not judged.
DIR_ATTR = re.compile(r'<(?:html|body)\b[^<>]*?\sdir\s*=\s*["\'](ltr|rtl|auto)["\']', re.I)
# Readable right-to-left languages. `Kurdish` means Sorani; Kurmanji (Latin script) is not read.
RTL_LANGUAGES = frozenset({'Arabic', 'Hebrew', 'Persian', 'Urdu', 'Pashto', 'Kurdish'})


def page_language(html):
    """What this document declares about itself, as `{'html': str, 'parts': list, 'dir': str}`.

    `html` is the `<html lang>` as written ('' when absent); `parts` are the other `lang` values,
    sorted and distinct; `dir` is the direction on `<html>` or `<body>` ('' when absent). Tokens are
    kept raw, not resolved, so `en-US`, `EN` and an unknown tag remain distinguishable;
    `undeclared_languages` does the comparison.
    """
    m = LANG_ATTR.search(html or '')
    top = _html.unescape(m.group(1)).strip() if m else ''
    parts = {}
    for v in LANG_ATTR_ANY.findall(html or ''):
        v = _html.unescape(v).strip()
        if v and v.lower() != top.lower():
            parts.setdefault(v, True)
    d = DIR_ATTR.search(html or '')
    return {'html': top, 'parts': sorted(parts), 'dir': (d.group(1).lower() if d else '')}


# ISO 639-2/3 three-letter forms (bibliographic and terminological), so `lang="spa"` counts as
# declared. Used by `_declares` ONLY: in LANG_CODE, /may/ and /ben/ paths would read as locales.
_ISO_639_23 = {
    'spa': 'Spanish', 'por': 'Portuguese', 'fra': 'French', 'fre': 'French',
    'deu': 'German', 'ger': 'German', 'ita': 'Italian', 'pol': 'Polish',
    'ron': 'Romanian', 'rum': 'Romanian', 'vie': 'Vietnamese', 'som': 'Somali',
    'hat': 'Haitian Creole', 'tgl': 'Tagalog', 'fil': 'Tagalog', 'tur': 'Turkish',
    'ukr': 'Ukrainian', 'rus': 'Russian', 'bul': 'Bulgarian', 'srp': 'Serbian',
    'mkd': 'Macedonian', 'mac': 'Macedonian', 'bel': 'Belarusian',
    'ara': 'Arabic', 'fas': 'Persian', 'per': 'Persian', 'prs': 'Persian',
    'urd': 'Urdu', 'pus': 'Pashto', 'kur': 'Kurdish', 'ckb': 'Kurdish', 'heb': 'Hebrew',
    'amh': 'Amharic', 'tir': 'Tigrinya', 'swa': 'Swahili', 'yor': 'Yoruba', 'hmn': 'Hmong',
    'chi': 'Chinese', 'zho': 'Chinese', 'jpn': 'Japanese', 'kor': 'Korean',
    'khm': 'Khmer', 'tha': 'Thai', 'lao': 'Lao', 'mya': 'Burmese', 'bur': 'Burmese',
    'hin': 'Hindi', 'ben': 'Bengali', 'guj': 'Gujarati', 'pan': 'Punjabi', 'tam': 'Tamil',
    'tel': 'Telugu', 'mal': 'Malayalam', 'kan': 'Kannada', 'mar': 'Marathi',
    'ori': 'Odia', 'asm': 'Assamese', 'sin': 'Sinhala',
    'ell': 'Greek', 'gre': 'Greek', 'hye': 'Armenian', 'arm': 'Armenian',
    'kat': 'Georgian', 'geo': 'Georgian', 'aze': 'Azerbaijani', 'kaz': 'Kazakh',
    'kir': 'Kyrgyz', 'uzb': 'Uzbek', 'mon': 'Mongolian', 'bod': 'Tibetan', 'tib': 'Tibetan',
    'nld': 'Dutch', 'dut': 'Dutch', 'swe': 'Swedish', 'nor': 'Norwegian', 'nob': 'Norwegian',
    'nno': 'Norwegian', 'dan': 'Danish', 'fin': 'Finnish', 'isl': 'Icelandic', 'ice': 'Icelandic',
    'ces': 'Czech', 'cze': 'Czech', 'slk': 'Slovak', 'slo': 'Slovak', 'slv': 'Slovenian',
    'hrv': 'Croatian', 'bos': 'Bosnian', 'sqi': 'Albanian', 'alb': 'Albanian',
    'lit': 'Lithuanian', 'est': 'Estonian', 'hun': 'Hungarian', 'mlt': 'Maltese',
    'cat': 'Catalan', 'glg': 'Galician', 'eus': 'Basque', 'baq': 'Basque',
    'msa': 'Malay', 'may': 'Malay', 'ind': 'Indonesian', 'jav': 'Javanese',
}


def _declares(tags, language):
    """Whether any of these tags names this language, through the switcher vocabulary or the
    three-letter 639-2/3 table above."""
    return any(_lookup_language(LANG_CODE, t) == language
               or _lookup_language(LANG_TOKEN, t) == language
               or _ISO_639_23.get((t or '').strip().lower().split('-')[0]) == language
               for t in tags if t)


def undeclared_languages(result):
    """The findings whose own document never names the language, as a list of records.

    Each record is `{'url', 'language', 'declared', 'dir', 'rtl_undeclared'}`: neither `<html lang>`
    nor any element `lang` resolves to the language read there; `rtl_undeclared` flags an RTL
    language with no `dir="rtl"`. Derived, not stored: a record without `lang_declared` returns [].
    English is skipped. Not a conformance or accessibility finding (see `docs/USAGE.md`).
    """
    decl = getattr(result, 'lang_declared', None)
    if decl is None and isinstance(result, dict):
        decl = result.get('lang_declared')
    if not decl:
        return []
    out, seen = [], set()
    for e in (result.get('evidence') if isinstance(result, dict) else result.evidence) or []:
        lg = _ev_lang(e)
        if not lg or lg == ENGLISH:
            continue
        url = _ev_url(e)
        d = decl.get(url) or decl.get(url.rstrip('/')) or decl.get(url + '/')
        if not d:
            continue
        if _declares([d.get('html', '')] + list(d.get('parts') or []), lg):
            continue
        key = (url, lg)
        if key in seen:
            continue
        seen.add(key)
        out.append({'url': url, 'language': lg, 'declared': d.get('html', ''),
                    'dir': d.get('dir', ''),
                    'rtl_undeclared': lg in RTL_LANGUAGES and d.get('dir', '') != 'rtl'})
    return out


# ----------------------------------------------------- getting the readable text out of a document


def _without_names(text, exclude):
    """The text with the site's own name strings taken out of it.

    Latin-script languages are read off function words across a window, so the name has to leave the
    text rather than fail a whole-run comparison as in `_is_name`.
    """
    for s in exclude or ():
        s = ' '.join(str(s).split())
        if len(s) < NAME_KEY_MIN:
            continue
        try:
            # as whole words, or a name like `Info` comes out of `informacion`
            text = re.sub(r'(?<!\w)' + r'\s+'.join(re.escape(t) for t in s.split()) + r'(?!\w)',
                          ' | ', text, flags=re.I)
        except re.error:
            continue
    return text
def _nfc(t):
    """One composed form, for every place a language name is compared against a literal.

    Autonyms here are typed composed; a decomposed `Español` on a page matches neither `re` nor
    `dict.get`, silently. Unlike `_fold`, diacritics are kept.
    """
    return unicodedata.normalize('NFC', t or '')


def _strip_cf(t):
    """Format-category characters out of a LABEL before it is compared with a vocabulary.

    A zero-width joiner in an autonym renders identically and matches nothing. Labels only; page
    TEXT keeps them (see SCRIPT_SEP).
    """
    return ''.join(c for c in t if unicodedata.category(c) != 'Cf')


USERWAY_RX = r'cdn\.userway\.org'
# USERWAY'S LIVE SITE TRANSLATOR, SWITCHED ON: the icon is drawn everywhere and has `hidden`
# where the module is off. Only a rendered document contains the icon.
USERWAY_TRANSLATE_ON_RX = re.compile(
    r'class=["\'](?![^"\']*\bhidden\b)[^"\']*\bulsti\b[^"\']*["\'][^>]*id=["\']userwayLstIcon["\']|'
    r'id=["\']userwayLstIcon["\'][^>]*class=["\'](?![^"\']*\bhidden\b)[^"\']*\bulsti\b', re.I)
STYLE_BODY_RX = re.compile(r'(?is)(<style\b[^>]*>).*?(</style>)')
# Commented-out markup (an old widget install) is not on the page. Exceptions: script bodies pass
# whole (`<script><!-- ... //--></script>` runs), and a comment naming MotionPoint is kept, since
# MotionPoint signs its mirror in one.
COMMENT_OR_SCRIPT_RX = re.compile(r'(?is)(<script\b[^>]*>.*?</script>)|(<!--.*?-->)')


def _drop_comments(html):
    if not html or '<!--' not in html or '-->' not in html:
        return html
    return COMMENT_OR_SCRIPT_RX.sub(
        lambda m: m.group(1) or (m.group(2) if 'motionpoint' in m.group(2).lower() else ''), html)


# A refusal is not a page.
#
# Right-hand word boundaries go on alternatives where a longer word is a different statement
# (`found` in `founded`/`foundation`, `security check` in `checklist`, `just a moment` in
# `momentary`), and not where the longer word is a plural or inflection (`server errors`). Each
# bounded alternative has a trap string in tests/test_pattern_gates.py.
#
# WALL_UNGATED_RX: wording no organization page uses, so it decides alone at any length: vendor
# interstitials (W1, W2), a default server page (W8) and an unresolvable host (W9).
WALL_UNGATED_RX = re.compile(r'just a moment\b|'
                             r'verify you are human|verifying you are human|'
                             r'please enable cookies|'
                             r'ddos protection|security check\b|access denied|'
                             r'403 forbidden|not authorized\b|'
                             r'request blocked|rate limited|'
                             # W1, press-and-hold and prove-you-are-human interstitials
                             r'press ?(?:&|and) ?hold to confirm you are a human|'
                             r'verifying that you are not a robot|please prove that you are human|'
                             # W2, the security-verification interstitial
                             r'performing security verification|'
                             r'(?:while we|before you can proceed) .{0,30}verify your (?:request|session)|'
                             r'we must verify your session|while your request is being verified|'
                             r'while we verify your request|'
                             # W8, a server default page or an open directory index
                             r'welcome to nginx|default vhost page|webserver is functioning normally|'
                             r'this page is automatically generated by the system|'
                             r'this hostname is not configured|'
                             r'index of / name last modified size description|'
                             r'web hosting - courtesy of|powered by cpanel.s site publisher|'
                             # W9, a host or platform that cannot resolve the address
                             r'this site can.t be reached|dns address could not be found|'
                             r'domain not found\b|deployment (?:cannot be found|is unavailable|'
                             r'is temporarily paused)|deployment_not_found|'
                             r'no active website at this address|site not found\b|'
                             r'website not found\b|'
                             r'this site is not published|not associated with any active site|'
                             r'the domain name in the url is not associated', re.I)
# WALL_GATED_RX: wording a live page can show in its furniture (`attention required` in prose, a
# cookie notice), so it decides only on a page with nothing else. All remain in WALL_RX, so `_read`
# still waits a challenge out; only `is_wall` reads the gate.
# Bare `captcha` is out (the reCAPTCHA footer sentence); only the demand to solve one is a wall.
WALL_GATED_RX = re.compile(r'checking the site connection|requires cookies to be enabled|'
                           r'attention required|enable javascript|checking your browser|'
                           r'server error|you do not have permission|'
                           r'(?:solve|complete|pass) (?:this |the |a )?captcha|'
                           # W3, gateway, capacity and rate statuses
                           r'bad gateway|service (?:temporarily )?unavailable|'
                           r'the service is unavailable|too many requests|authorization required|'
                           r'access (?:blocked|restricted)|bandwidth limit exceeded|'
                           r'upstream server is not reachable|'
                           # W5, a CMS or application error page; gated, since a site can
                           # continue past a WordPress error
                           r'error establishing a database connection|'
                           r'there has been a critical error on this website|'
                           r'database connection error|'
                           r'application error: a client-side exception|'
                           r'something went wrong\. if you are the application owner|'
                           r'the custom error module does not recognize this error|'
                           # a hosting provider's refusal page, which can arrive under HTTP 200
                           r'page cannot be displayed\. please contact your service provider|'
                           # W6, a suspended or expired hosting account
                           r'account (?:has been |is )?suspended|website suspended|'
                           r'this account has expired|website expired|'
                           r'this site is no longer available|inactive account|'
                           # W7, refusal wording `403 forbidden` and `you do not have permission`
                           # miss; gated because stale banners contain it
                           r'(?:you )?don.t have permission to access|'
                           r'it appears you don.t have permission|'
                           r'access to this page is forbidden|'
                           # W10, a login or password wall (often an email address stored as a
                           # website, which opens a mail sign-in screen)
                           r'this site is currently private\b|please login to continue|'
                           r'sign in to continue to|site is password protected|'
                           # W11, a maintenance or relaunch interstitial
                           r'(?:down|offline) for maintenance|this site is down for maintenance|'
                           r'we are (?:doing some|performing) (?:work|maintenance|site-wide updates)\b|'
                           r'website under maintenance|we.ll be back soon|'
                           r'(?:currently|now) (?:updating|rebuilding|reconstructing) (?:our|the) website',
                           re.I)
# W4, a not-found status at the recorded address, under a 300-character gate (live pages print 404
# in search boxes and footers). An organization's own 404 page at the address on file is
# unreachable by the codebook.
WALL_NOTFOUND_RX = re.compile(
    r'(?:the )?requested (?:url|resource|page) .{0,60}(?:not be found|not found|does not exist)\b|'
    r'\b404\b[^a-z0-9]{0,4}(?:not found|page not found|file not found|error|unknown site|'
    r'that.s an error)\b|page (?:not found|cannot be found)\b|file not found \(404 error\)|'
    r'no such website|website you requested does not exist', re.I)
# Every alternative of both wall lists, ungated. A read tests all of them, where a hit costs a wait
# or another address and never a classification (`_read` waits out a challenge, `_read_home` moves on,
# `_plain_fetch` discards the body). Only `is_wall` decides a site was not read, with the gates.
WALL_RX = re.compile(WALL_UNGATED_RX.pattern + '|' + WALL_GATED_RX.pattern, re.I)
# The windows the wording is searched in. The gates read the length of the WHOLE home text, since a
# 600-character slice never reaches 1,500, so `is_wall` and `is_parked` cut the window themselves.
WALL_WINDOW = 600
PARKED_WINDOW = 1200
# 1,500 characters of home text is where walls and real pages separate. 300 and 200 are the tighter
# gates the two riskiest wordings need.
PAGE_IS_SUBSTANTIAL = 1500
WALL_NOTFOUND_MAX = 300
PARKED_SOON_MAX = 200


def is_wall(home_text):
    """True when the home read is an interstitial, a refusal or a server status page.

    The whole home text, not a slice: the gates are read off its length.
    """
    head = (home_text or '')[:WALL_WINDOW]
    if not head:
        return False
    if WALL_UNGATED_RX.search(head):
        return True
    n = len(home_text)
    if n < PAGE_IS_SUBSTANTIAL and WALL_GATED_RX.search(head):
        return True
    return n < WALL_NOTFOUND_MAX and bool(WALL_NOTFOUND_RX.search(head))


def is_parked(home_text):
    """True when the home read is a registrar's page, a builder placeholder or an empty shell.

    The whole home text, for the reason `is_wall` gives.
    """
    head = (home_text or '')[:PARKED_WINDOW]
    if not head:
        return False
    if PARKED_RX.search(head):
        return True
    n = len(home_text)
    if n < PAGE_IS_SUBSTANTIAL and PARKED_EXPIRED_RX.search(head):
        return True
    return n < PARKED_SOON_MAX and bool(PARKED_SOON_RX.search(head))


# An error status with almost no body is a refusal; with a whole page behind it, a site serving
# content under a 404 or 500. Only the first is unreachable, and only on the home read.
HTTP_ERROR_MAX_BODY = 1200
# Block pages a web application firewall serves with a 4xx. Read only on a short error body, so the
# wording cannot fire on a site's own page about security.
SECURITY_BLOCK_RX = re.compile(
    r'sorry, you have been blocked|you are unable to access \S+'
    r'|this website is using a security service to protect itself'
    r'|attention required!? \| cloudflare|access denied[^\n]{0,60}(?:cloudflare|incapsula|imperva|sucuri)'
    r'|request blocked\.?\s+we can.?t connect to the server', re.I)
TRY_PATHS = ['/es', '/es/', '/espanol', '/zh', '/zh-hans', '/ko', '/vi', '/ar', '/ru', '/fr', '/ht', '/pt']
# A second language often lives at the language's own word, unlinked. Off by default: a fetch each,
# and it changes the measure.
DEEP_PATHS = ['/spanish', '/chinese', '/korean', '/vietnamese', '/arabic', '/russian', '/french',
              '/portuguese', '/tagalog', '/somali', '/amharic', '/nepali', '/khmer', '/burmese',
              '/haitian', '/kreyol', '/creole', '/japanese', '/hindi', '/urdu', '/中文', '/zh-cn',
              '/kr', '/jp', '/tl', '/fil', '/so', '/am', '/ne', '/km', '/my', '/hi', '/uk', '/pl']


#
# Two independent questions: WHO produced the non-English text and WHAT a reader without English
# can do with it. Both are recorded and the class is derived, so a boundary dispute is a threshold
# on a recorded scale.
#
# AUTHORSHIP, strongest first (the order a Result summarizes evidence in).
AUTHOR_AUTHORED = 'authored'              # in the server's response, and nothing translated it there
AUTHOR_SERVER_PLUGIN = 'server_plugin'    # in the server's response, but a CMS plugin may have written it
AUTHOR_CLIENT_WIDGET = 'client_widget'    # a browser-side widget is present and the server response has none
# A translation control was drawn that no pattern can name, and no non-English text was found. Not
# a rung of the authorship ladder: whether the site offers a translation is open, and this names
# that state instead of reporting `none`. It cannot move a classification (`class_for` ignores
# it); `review.py` hands it to a person, see `unsettled_kind`.
AUTHOR_UNKNOWN_WIDGET = 'unknown_widget'
AUTHOR_NONE = 'none'                      # no non-English text
# `unknown_widget` ranks just above `none`: `authorship_summary` returns it only in place of
# `none`, and any real finding outranks it.
AUTHORSHIP_ORDER = (AUTHOR_AUTHORED, AUTHOR_SERVER_PLUGIN, AUTHOR_CLIENT_WIDGET,
                    AUTHOR_UNKNOWN_WIDGET, AUTHOR_NONE)

# SUFFICIENCY: what a reader without English can do with what was found (slogan, notice, page,
# locale tree).
SUFF_NONE = 0
SUFF_TOKEN = 1        # a name, slogan, nav label, menu item, a title in a list, a quoted testimonial
SUFF_NOTICE = 2       # a grammatical passage inside a page that is otherwise another language
SUFF_PAGE = 3         # `language_coverage` at or above PAGE_COVERAGE: the page is written in it
SUFF_SECTION = 4      # two or more level-3 pages in one language, or a declared locale tree
SUFFICIENCY_NAMES = {SUFF_NONE: 'none', SUFF_TOKEN: 'token', SUFF_NOTICE: 'notice',
                     SUFF_PAGE: 'page', SUFF_SECTION: 'section'}
# The rung at which a reader can do something with the finding, which is where the derivation cuts.
# Rule 3: true_multilingual needs a PAGE written in the language, not a passage inside an English
# page. A passage (level 2) is still recorded, in `criteria`.
SUFFICIENCY_COUNTS = SUFF_PAGE
# How many level-3 pages in one language make a section: two.
SECTION_PAGES = 2
# How many advertised locale front doors make a site a platform mirror under codebook rule 17.
# Five, since a rule-17 error overrides a site's own languages.
# Chosen in-sample (see LIMITATIONS).
RULE17_ROOTS = 5
# Rung per mechanism when the audit recorded none. `translated_page` and `inline_text` have it by
# definition; `language_control` (switcher-reached, coverage never measured) takes the lower rung; a
# plugin marker names no language (rule 11); `testimonial` is rung 1, see TESTIMONIAL_RX.
MECH_TESTIMONIAL = 'testimonial'
# A control that turned the page into the language produced a PAGE in it; under a widget that page
# is the widget's and is not counted anyway.
MECH_SUFFICIENCY = {'translated_page': SUFF_PAGE, 'inline_text': SUFF_NOTICE,
                    'language_control': SUFF_PAGE, 'translation_plugin': SUFF_NONE,
                    MECH_TESTIMONIAL: SUFF_TOKEN}

#
# A rung-2 passage with a telephone number hands the reader to a person; one without
# does not. An OBSERVATION
# only; `class_for` never reads it. The pattern lives in `core` because layers may import from
# `core` and not the reverse.
CONTACT_PHONE = re.compile(
    r'(?:\+?1[\s.-]?)?(?:\(\d{3}\)|\b\d{3})[\s.-]?\d{3}[\s.-]?\d{4}\b|'
    r'\b1[\s.-]?8(?:00|33|44|55|66|77|88)[\s.-]?\d{3}[\s.-]?\d{4}\b|'
    r'\b(?:711|911|211|311)\b')
# An email address, linked (`mailto:`) or printed bare; both hand the reader the same thing.
CONTACT_EMAIL = re.compile(r'mailto:[^\s"\'<>]+|\b[\w.+-]+@[\w-]+\.[\w.-]+\b', re.I)
# A postal address at its weakest shape: street number and name, then a state abbreviation or ZIP
# in the same run. A number alone is a fee and a ZIP alone a service-area list.
CONTACT_POSTAL = re.compile(
    r'\b\d{1,6}\s+[A-Z][\w.\'-]*(?:\s+[\w.\'-]+){0,5}\s*,?\s*'
    r'(?:[A-Z][a-z]+\s*,?\s*)?(?:[A-Z]{2}\s*)?\d{5}(?:-\d{4})?\b')
# Ranked by speed of reply: telephone, email, then post. The
# first that fires is reported; every one that fires is listed.
CONTACT_KINDS = (('phone', CONTACT_PHONE), ('email', CONTACT_EMAIL), ('postal', CONTACT_POSTAL))


def contact_in(text):
    """The contact handles this text hands a reader, as (kind, token) pairs, strongest first.

    A pure function of the string; `reach_of` is what the audit calls with the specified window.
    """
    out = []
    for kind, rx in CONTACT_KINDS:
        m = rx.search(text or '')
        if m:
            out.append((kind, m.group(0).strip()))
    return out


def reach_of(page_text, quote, window=None):
    """Whether the passage `quote` is within reach of a contact handle on `page_text`.

    The window is PARA_WINDOW characters either side of the passage start (the `phone_near`
    window). A quote the page does not contain is answered from the quote alone. Returns a dict, or
    {} when there is no quote or no handle in reach.
    """
    q = (quote or '').strip()
    if not q:
        return {}
    n = window or PARA_WINDOW
    text = page_text or ''
    i = text.find(q[:80]) if q else -1
    scope = text[max(0, i - n):i + len(q) + n] if i >= 0 else q
    found = contact_in(scope)
    if not found:
        return {}
    return {'kinds': [k for k, _ in found], 'token': found[0][1][:60],
            'from_page': i >= 0}
_CYR_ALL = collections.Counter(w for v in CYR_FUNC.values() for w in set(v.split()))
CYR_RX = {k: re.compile(r'\b(?:' + '|'.join(w for w in sorted(set(v.split()))
                                            if _CYR_ALL[w] == 1) + r')\b', re.I)
          for k, v in CYR_FUNC.items()}
# every name a Cyrillic reading can come back under, so `_script_prose` knows which list to use
_CYR_LANGS = set(CYR_FUNC) | {n for n, _ in CYRILLIC} | {'Cyrillic'}
_ETH_ALL = collections.Counter(w for v in ETH_FUNC.values() for w in set(v.split()))
ETH_RX = {k: re.compile(r'\b(?:' + '|'.join(w for w in sorted(set(v.split()))
                                            if _ETH_ALL[w] == 1) + r')\b', re.I)
          for k, v in ETH_FUNC.items()}
_DEV_ALL = collections.Counter(w for v in DEV_FUNC.values() for w in set(v.split()))
DEV_RX = {k: re.compile('(?<![%s])(?:%s)(?![%s])'
                        % (DEV_EDGE,
                           '|'.join(re.escape(w)
                                    for w in sorted(set(v.split()), key=lambda w: (-len(w), w))
                                    if _DEV_ALL[w] == 1),
                           DEV_EDGE))
          for k, v in DEV_FUNC.items()}
_BEN_ALL = collections.Counter(w for v in BEN_FUNC.values() for w in set(v.split()))
BEN_RX = {k: re.compile('(?<![%s])(?:%s)(?![%s])'
                        % (BEN_EDGE,
                           '|'.join(re.escape(w)
                                    for w in sorted(set(v.split()), key=lambda w: (-len(w), w))
                                    if _BEN_ALL[w] == 1),
                           BEN_EDGE))
          for k, v in BEN_FUNC.items()}


# A control whose visible text names a language, with no href, which swaps the page in place. The
# name may be anywhere in the label (`En Español`); the length cap stops a sentence that mentions
# Spanish from counting as a switcher.
LANGLABEL_MAX = 24
# LANGNAME and LANGLABEL themselves are built beside the switcher vocabulary they are drawn from;
# see `_click_vocabulary`. They are read only from inside functions, so the definition is there.


# Rule 8 needs the site to say its own name, and a page states it in four places. Read from the
# HOME page only: an interior <h1> is that page's heading, which on a Spanish services page is
# Spanish prose, and feeding that to the exclusion would delete the very text being looked for.
NAME_SPLIT = re.compile(r'(?<!\s)\s*[|»·]\s*|(?<!\s)\s+[–—-]\s+|(?<!\s)\s*::\s*')
SITE_NAME_MAX = 120
SITE_NAME_LIMIT = 12


def _clean_markup(s):
    return ' '.join(_html.unescape(re.sub(r'<[^>]+>', ' ', s or '')).split())


def _site_names(html):
    """Strings by which this site names itself: <title> and its parts, og:site_name, <h1>, logo."""
    out = []
    hl = (html or '').lower()
    m = re.search(r'<title[^>]*>(.*?)</title>', html or '', re.I | re.S) if '</title' in hl else None
    if m:
        t = _clean_markup(m.group(1))
        out.append(t)
        out += [p for p in NAME_SPLIT.split(t) if p]
    for m in re.finditer(r'<meta\b[^>]*>', html or '', re.I):
        tag = m.group(0)
        if re.search(r'(?:property|name)=["\'](?:og:site_name|application-name)["\']', tag, re.I):
            c = re.search(r'content=["\']([^"\']*)["\']', tag, re.I)
            if c:
                out.append(_clean_markup(c.group(1)))
    if '</h1' in hl:
        for m in re.finditer(r'<h1\b[^>]*>(.*?)</h1>', html or '', re.I | re.S):
            out.append(_clean_markup(m.group(1)))
    for m in re.finditer(r'<img\b[^>]*>', html or '', re.I):
        tag = m.group(0)
        if not re.search(r'logo|brand', tag, re.I):
            continue
        a = re.search(r'\balt=["\']([^"\']*)["\']', tag, re.I)
        if a:
            out.append(_clean_markup(a.group(1)))
    seen, keep = set(), []
    for s in out:
        if NAME_KEY_MIN <= len(s) <= SITE_NAME_MAX and s.lower() not in seen:
            seen.add(s.lower())
            keep.append(s)
    return keep[:SITE_NAME_LIMIT]


# Third-party directory profiles, one shape further out than SOCIAL_HOST. Reading one audits the
# directory (its own /about, /news, /team). Host AND profile-shaped path are both required, because
# a false exclusion loses a real site. The hosts are namespace facts, like SUFFIX_HOST; this is the
# one place the file names sites.
DIRECTORY_HOST = re.compile(
    r'(?:^|\.)(?:getholdings\.com|candid\.org|guidestar\.org|philanthropy\.org|'
    r'impala\.digital|idealist\.org|creativeground\.org|tcml-mandarin\.org|gudsy\.org|'
    r'albanianregistry\.org|globalphiladelphia\.org|immigrationadvocates\.org|bcharitable\.org|'
    r'instrumentl\.com|benevity\.org|greatnonprofits\.org|charitynavigator\.org|causeiq\.com|'
    r'nonprofitfacts\.com|propublica\.org|bangladeshcircle\.com|'
    r'alianzaamericas\.org)$', re.I)
DIRECTORY_PATH = re.compile(r'/(?:profiles?|organizations?|listings?|agenc(?:y|ies)|schools?|'
                            r'nonprofits?|charit(?:y|ies)|causes|members?|npo|directory|'
                            r'990[a-z-]*|ein|[a-z-]*-directory)/', re.I)


#
# Since Python 3.11 `urlsplit`/`urljoin` RAISE ValueError on a bracketed non-IP netloc
# (`//[telephone_number_link]/...`), and one unguarded call aborts a whole site's audit. An
# unparseable link is not a link, like a `mailto:`.
def _join(base, href):
    """`urljoin`, answering '' where the href is not an address. Never raises."""
    try:
        return urljoin(base, href)
    except ValueError:
        return ''


def _split(u):
    """`urlsplit`, answering None where the address cannot be parsed. Never raises."""
    try:
        return urlsplit(u)
    except ValueError:
        return None


# Segments repeated on most pages read are the site's furniture (nav, footer, cookie banner), found
# by repetition rather than selector. Segments are inner_text lines; below three pages nothing is
# compared.
BOILERPLATE_MIN_PAGES = 3
BOILERPLATE_SHARE = 0.5


def _page_segments(raw):
    """The blocks of a rendered page, as the browser laid them out."""
    return [s for s in (x.strip() for x in (raw or '').splitlines()) if s]


def _boilerplate(raws, min_pages=BOILERPLATE_MIN_PAGES, share=BOILERPLATE_SHARE):
    """The segments that repeat across most of the pages read, which is the site's furniture."""
    raws = [r for r in raws if r]
    if len(raws) < min_pages:
        return set()
    counts = collections.Counter()
    for r in raws:
        counts.update(set(_page_segments(r)))
    return {s for s, n in counts.items() if n > share * len(raws)}


# THE TRANSLATION TOOL'S OWN WORDS ARE NOT THE SITE'S WRITING: a translator disclaimer in six
# languages would otherwise read as a notice in each. A segment is set aside when, within
# TRANSLATION_HELP_NEAR characters, it names translation AND either the machine (vendor, browser,
# "automatic", drop-down, globe, button) or the WEBSITE. Both
# are needed: "Para solicitar la traduccion de un documento, llame a..." is authored provision. A
# long segment is tested on its first TRANSLATION_HELP_HEAD characters only (a disclaimer opens on
# its subject). Vietnamese `dich` is excluded before `vu` ("service").
TRANSLATION_WORD_RX = re.compile(
    r'(?:traduc|tradu[zç]|traduir|traduis|translat|[uü]bersetz|t[lł]umacz|перев[оеі]д|перекла|'
    r'turju|tafsiri|isalin|tradui|txhais)\w*|dịch(?! vụ)|翻译|翻譯|翻訳|번역|ترجم|ژباړ|'
    r'अनुवाद|অনুবাদ|ਅਨੁਵਾਦ|અનુવાદ|แปล|បកប្រែ|ແປພາສາ|ဘာသာပြန်|թարգման|ትርጉም|ተርጉም', re.I)
TRANSLATION_MACHINE_RX = re.compile(
    r'google|microsoft|\bbing\b|yandex|deepl|smartling|gtranslate|weglot|safari|chrome|firefox|'
    r'navegador|navigateur|browser\w*|autom[aá]tic\w*|automat\w*|automatiqu\w*|\bmachine\b|'
    r'm[aá]quina|neural|neuronal|icono|globo|globe|desplegable|drop-?down|bot[oó]n|button|bouton|'
    r'按钮|按鈕|버튼|nút|кнопк\w*|'
    r'谷歌|自动|自動|机器|機器|機械|浏览器|瀏覽器|자동|기계|브라우저|tự động|تلقائي|آلي|'
    r'автомат\w*|mashiin\w*|makina|otomatik', re.I)
TRANSLATION_SITE_RX = re.compile(
    r'sitio web|site web|le site|website|trang web|웹사이트|网站|網站|ウェブサイト|сайт|ویب|سایت|'
    r'موقع|वेबसाइट|ওয়েবসাইট|página web|pagina web|webpage', re.I)
TRANSLATION_HELP_MAX = 1200
TRANSLATION_HELP_HEAD = 400
TRANSLATION_HELP_NEAR = 100


def _translation_help(seg):
    """Whether one segment is the translation tool talking about itself (see the note above)."""
    if len(seg) > TRANSLATION_HELP_MAX:
        seg = seg[:TRANSLATION_HELP_HEAD]
    words = [m.start() for m in TRANSLATION_WORD_RX.finditer(seg)]
    if not words:
        return False
    for rx in (TRANSLATION_MACHINE_RX, TRANSLATION_SITE_RX):
        for m in rx.finditer(seg):
            if any(abs(m.start() - w) <= TRANSLATION_HELP_NEAR for w in words):
                return True
    return False


# A PAGE ABOUT THE TRANSLATOR (browser-translation steps in several languages that mostly do not
# name translation) is dropped whole when its address matches AND it has at least
# TRANSLATION_PAGE_MIN tool segments. Both are required, so a translation REQUEST form survives.
TRANSLATION_PAGE_RX = re.compile(r'/[^/?#]*(?:translat|traducc?i|tradu[cç][aã]o)[^/?#]*/?(?:[?#]|$)',
                                 re.I)
TRANSLATION_PAGE_MIN = 2


# A PASSAGE IN ANOTHER LANGUAGE ON EVERY PAGE IS NOT FURNITURE. Repetition finds the nav and the
# footer, and it also finds a notice the site prints everywhere (an Arabic class schedule on every
# page). On the home read a repeated segment is kept when it is a passage and not a label:
# SITEWIDE_PASSAGE_MIN characters, most of them outside the Latin alphabet or a run the identifier
# reads.
SITEWIDE_PASSAGE_MIN = 140
SITEWIDE_SCRIPT_SHARE = 0.5
_LATIN_LETTER = re.compile(r'[A-Za-z\u00c0-\u024f]')


def _sitewide_passage(seg):
    """Whether one repeated segment is a passage written in a language other than English."""
    if len(seg) < SITEWIDE_PASSAGE_MIN:
        return False
    letters = [c for c in seg if c.isalpha()]
    if not letters:
        return False
    other = sum(1 for c in letters if not _LATIN_LETTER.match(c))
    if other / len(letters) >= SITEWIDE_SCRIPT_SHARE:
        return True
    return bool(_prose_runs(' '.join(seg.split())))


# QUOTED SPEECH WITH A NAME UNDER IT IS A VISITOR'S WORDS. TESTIMONIAL_RX finds a testimonial by
# its container, and a site can print one in a plain block. A block that opens with a quotation
# mark and closes with a dash and a name, or is followed by a block that is a dash and a name, is
# taken out of the counted text and recorded as `testimonial` evidence.
QUOTE_OPEN = '\u201c"\u00ab\u201e\u2018'
QUOTE_CLOSE = '\u201d"\u00bb\u201c\u2019'
QUOTED_SPEECH_MIN = 40
ATTRIBUTION_MAX = 70
# A name: it opens with a capital letter, holds no quotation mark and does not end a sentence.
# A time range ("9 a.m.-12 p.m. en la sala"), a gloss after a quoted title ("- informacion sobre
# horarios.") and a hyphen inside a quoted name ("St.-Mary Community Center") are none of these.
_NAME = r'([^\W\d_][^!?%s%s]{0,%d})(?<![.:;,])' % (QUOTE_OPEN, QUOTE_CLOSE, ATTRIBUTION_MAX)
_ATTRIBUTION = re.compile(r'^[-\u2013\u2014~]\s*%s$' % _NAME)
_QUOTED_ATTRIBUTED = re.compile(
    r'^(.{%d,}?[.!?\u2026%s])\s*[-\u2013\u2014~]\s*%s$' % (QUOTED_SPEECH_MIN, QUOTE_CLOSE, _NAME), re.S)
# What closes each opening mark. An apostrophe (`We\u2019ve`, `J\u2019ai`) closes only a quotation a
# single mark opened, and a second opening mark inside one closes nothing.
QUOTE_PAIR = {'\u201c': '\u201d', '"': '"', '\u00ab': '\u00bb', '\u201e': '\u201c\u201d',
              '\u2018': '\u2019'}
# The quotation runs to the attribution: a mark that closes it earlier, with this much text after
# it, opened a quoted word or title at the head of the site's own sentence.
QUOTE_TAIL_MAX = 12


def _quote_runs_to(body):
    """Whether the quotation opened at the head of `body` is still open near its end."""
    close = min((i for i in (body.find(c, 1) for c in QUOTE_PAIR.get(body[:1], QUOTE_CLOSE)) if i > 0),
                default=-1)
    return close < 0 or len(body) - close <= QUOTE_TAIL_MAX


def _names_someone(m):
    """Whether an attribution match names someone: its first letter is not lower case."""
    return bool(m) and not m.group(m.lastindex)[:1].islower()


def _quoted_speech(seg, following=''):
    """Whether one block is a quotation attributed to a person."""
    seg = (seg or '').strip()
    if len(seg) < QUOTED_SPEECH_MIN or seg[0] not in QUOTE_OPEN:
        return False
    m = _QUOTED_ATTRIBUTED.match(seg)
    if m:
        return _names_someone(m) and _quote_runs_to(m.group(1))
    return (seg[-1] in QUOTE_CLOSE and _quote_runs_to(seg)
            and _names_someone(_ATTRIBUTION.match((following or '').strip())))


def _quoted_speech_at(segs):
    """The positions of the attributed quotations among a page's blocks."""
    return {i for i, s in enumerate(segs) if _quoted_speech(s, segs[i + 1] if i + 1 < len(segs) else '')}


def _quoted_speech_segments(raw):
    """The attributed quotations among a page's blocks, in page order."""
    segs = _page_segments(raw)
    return [segs[i] for i in sorted(_quoted_speech_at(segs))]


def _drop_boilerplate(raw, boiler, url='', home=False):
    """One page's text with the furniture taken out, collapsed the way the audit reads it.

    Furniture is segments repeated across most pages read (`_boilerplate`) plus a translation tool's
    own text (`_translation_help`); returns '' for a translation page (see TRANSLATION_PAGE_RX).
    On the home read (`home`) a repeated passage in another language is kept (`_sitewide_passage`).
    An attributed quotation is a visitor's words and is taken out (`_quoted_speech`).
    """
    segs = _page_segments(raw)
    quoted = _quoted_speech_at(segs)        # by position: an unattributed copy elsewhere is kept
    segs = [s for i, s in enumerate(segs)
            if i not in quoted and (s not in boiler or (home and _sitewide_passage(s)))]
    help_ = [_translation_help(s) for s in segs]
    if url and TRANSLATION_PAGE_RX.search(url) and sum(help_) >= TRANSLATION_PAGE_MIN:
        return ''
    return ' '.join(' '.join(s.split()) for s, h in zip(segs, help_) if not h)


# One home-read retry with a plain HTTP client before giving up: some sites refuse Chromium and
# answer a plain client with the same user agent. It uses the context's request client, which
# _install_host_guard's route handler does not see, so the caller resolves the host itself.
# Interior pages are not retried.
PLAIN_FETCH_MIN_TEXT = 400


# TAGS ARE READ BY A SCANNER. `<[^>]+>` cuts a tag at a `>` inside a quoted attribute and leaks the
# rest of the tag as text. Below is the tag-consumption part of the HTML5 tokenizer: quoting
# decides where a tag ends, `<!--` comments and `<!`/`<?` bogus comments, raw-text elements run to
# their own end tag (`</style >` too; an unterminated `<style>` hides the rest), and a `<` not
# followed by a letter, `/`, `!` or `?` is text. Not `html.parser`: it builds nothing, raises on bad
# input and is slower; lxml and selectolax are not dependencies. One O(n) pass.
_RAW_TEXT = ('script', 'style', 'noscript', 'template')
# Only ever entered from a START tag, and left at the element's own end tag. HTML5 requires the end
# tag's name to be followed by whitespace, `/` or `>`, so `</scriptural>` does not close a script.
_RAW_END = {name: re.compile(r'</%s(?=[\s/>])' % name, re.I) for name in _RAW_TEXT}
# Tags read as a line break; anything else is a space. Attributes do not matter: `<br class="x">` is
# the same break as `<br>`.
_LINE_BREAK_TAGS = {'br', '/p', '/div', '/li', '/tr', '/h1', '/h2', '/h3', '/h4', '/h5', '/h6'}
_TAG_NAME = re.compile(r'[a-zA-Z][^\s/>]*')
# inside a tag, the only two characters that decide anything: `=` opens a value, `>` ends the tag
_TAG_STOP = re.compile(r'[=>]')
_UNQUOTED_END = re.compile(r'[\s>]')


def _tag_end(s, p):
    """The index just past the `>` that closes the tag whose name ends at `p`, or the end of `s`.

    A quote opens an attribute value only after `=`, and until it closes a `>` is ordinary. A quote
    elsewhere is part of an attribute name (browsers keep it), and a `>` after it ends the tag.
    """
    n = len(s)
    while True:
        m = _TAG_STOP.search(s, p)
        if m is None:
            return n
        if m.group() == '>':
            return m.end()
        p = m.end()
        while p < n and s[p].isspace():
            p += 1
        if p >= n:
            return n
        quote = s[p]
        if quote == '"' or quote == "'":
            end = s.find(quote, p + 1)
            if end < 0:
                return n           # an unterminated value swallows the rest of the document
            p = end + 1
        else:
            v = _UNQUOTED_END.search(s, p)
            if v is None:
                return n
            p = v.start()


# A feed embed (Smash Balloon, Elfsight, POWR, Juicer, SociableKIT) is another account's writing.
# Removed before reading, as `_strip_widget` does. Matched by the vendor's documented container (id,
# class, iframe src), never by content. FEED_SEL (browser) and `_without_feeds` (stored bytes) share
# these tuples, so `languages_in` and `_confirm_server_html` see the same removal. `cff`/`cff-` match
# Custom Facebook Feed (`<div id="cff">`, `cff-album-item`); `cff-item` alone matches nothing.
FEED_ID = ('sb_instagram', 'cff')
FEED_CLASS = ('sbi_item', 'powr-social-feed', 'juicer-feed')
FEED_CLASS_PREFIX = ('elfsight-app-', 'sk-ww-', 'cff-')
# Iframe embeds are invisible to `inner_text` and `page.content()` anyway; named because
# `blockquote.instagram-media` is the same embed before its script runs (slow vs fast pages).
FEED_IFRAME_SRC = ('facebook.com/plugins', 'instagram.com/')
FEED_BLOCKQUOTE_CLASS = ('instagram-media',)
FEED_SEL = ', '.join(
    ['#%s' % i for i in FEED_ID]
    + ['.%s' % c for c in FEED_CLASS]
    + ['[class^="%s"]' % p for p in FEED_CLASS_PREFIX]
    + ['[class*=" %s"]' % p for p in FEED_CLASS_PREFIX]
    + ['iframe[src*="%s"]' % s for s in FEED_IFRAME_SRC]
    + ['blockquote.%s' % c for c in FEED_BLOCKQUOTE_CLASS])
# A cheap refusal for the documents that contain none of these, which is nearly all of them. Every
# marker is a literal, so one search over the document decides whether the scan below runs at all.
_FEED_HINT = re.compile('|'.join(re.escape(x) for x in (
    FEED_ID + FEED_CLASS + FEED_CLASS_PREFIX + FEED_IFRAME_SRC + FEED_BLOCKQUOTE_CLASS)), re.I)
# Not `_ATTR_RX`: that name is taken by a quoted-values-only pattern further down.
_FEED_ATTR_RX = re.compile(r'([\w:.-]+)\s*=\s*(?:"([^"]*)"|\'([^\']*)\'|([^\s>]+))')


def _attr_map(text):
    """The attributes of one start tag, lower-cased names, first value of each."""
    out = {}
    for m in _FEED_ATTR_RX.finditer(text or ''):
        out.setdefault(m.group(1).lower(), m.group(2) or m.group(3) or m.group(4) or '')
    return out


# A site builder's interface strings rendered in a locale are not the org's writing (Wix's empty
# blog state, its members sign-up dialog). Matched by container (`data-hook`, `data-testid`), never
# content, so it works in every language.
PLACEHOLDER_HOOK = ('empty-state-container', 'empty-states__title')
PLACEHOLDER_TESTID = ('siteMembersDialogLayout', 'siteMembersDialogBlockingLayer')
PLACEHOLDER_SEL = ', '.join(['[data-hook="%s"]' % h for h in PLACEHOLDER_HOOK]
                            + ['[data-testid="%s"]' % t for t in PLACEHOLDER_TESTID])
_PLACEHOLDER_HINT = re.compile('|'.join(re.escape(x) for x in
                                        PLACEHOLDER_HOOK + PLACEHOLDER_TESTID), re.I)
_PLACEHOLDER_ATTR = frozenset(x.lower() for x in PLACEHOLDER_HOOK + PLACEHOLDER_TESTID)

# Second line, applied to TEXT: placeholder sentences for pages served without the naming
# attribute. Every string is copied from a stored page and none is translated, so the list covers
# only the languages seen; the language-independent container strip runs first.
PLACEHOLDER_TEXT = (
    'Aún no hay ninguna entrada publicada en este idioma',
    'Una vez que se publiquen entradas, las verás aquí.',
    '¿Ya tienes un perfil personal?',
    'Tu perfil se configurará como público automáticamente cuando te registres.',
    'Puedes cambiarlo más tarde en la configuración de tu perfil.',
)
# Whitespace is generalized (inner_text and stored markup break lines differently); accents are not
# folded, since both readers see the same rendered form.
_PLACEHOLDER_TEXT_RX = re.compile('|'.join(
    r'\s+'.join(re.escape(w) for w in t.split()) for t in PLACEHOLDER_TEXT), re.I)


def _without_placeholder_text(text):
    """The builder's own placeholder sentences out of a page's text, by the list above."""
    if not text or not _PLACEHOLDER_TEXT_RX.search(text):
        return text
    return _PLACEHOLDER_TEXT_RX.sub(' ', text)


def _is_placeholder_element(tag, attrs_text):
    """Is this start tag the container a site builder renders its own empty state into?"""
    at = _attr_map(attrs_text)
    return (at.get('data-hook', '').strip().lower() in _PLACEHOLDER_ATTR
            or at.get('data-testid', '').strip().lower() in _PLACEHOLDER_ATTR)


def _is_feed_element(tag, attrs_text):
    """Is this start tag the container one of the named feed embeds renders into?"""
    at = _attr_map(attrs_text)
    if at.get('id', '').strip().lower() in FEED_ID:
        return True
    classes = at.get('class', '').lower().split()
    if any(c in FEED_CLASS for c in classes):
        return True
    if any(c.startswith(FEED_CLASS_PREFIX) for c in classes):
        return True
    if tag == 'iframe':
        src = at.get('src', '').lower()
        if src and any(mark in src for mark in FEED_IFRAME_SRC):
            return True
    if tag == 'blockquote' and any(c in FEED_BLOCKQUOTE_CLASS for c in classes):
        return True
    return False


# Elements with no end tag; an `<img>` left on the stack below would swallow what follows.
_VOID_TAGS = frozenset(('area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta',
                        'param', 'source', 'track', 'wbr'))


_FEED_LITS = tuple(x.lower() for x in (
    FEED_ID + FEED_CLASS + FEED_CLASS_PREFIX + FEED_IFRAME_SRC + FEED_BLOCKQUOTE_CLASS))
_PLACEHOLDER_LITS = tuple(x.lower() for x in PLACEHOLDER_HOOK + PLACEHOLDER_TESTID)
_FEED_HINT_CS = re.compile(_FEED_HINT.pattern.lower())
_PLACEHOLDER_HINT_CS = re.compile(_PLACEHOLDER_HINT.pattern.lower())


def _without_containers(html, hint, test, hint_lits=None, hint_cs=None):
    """The document with one family of containers removed, bytes in and bytes out.

    `hint` is a cheap pattern over the whole document (no match: returned unchanged) and
    `test(tag, attrs)` decides each start tag. Families (feeds, placeholders, widget) keep separate
    lists so a change to one cannot move another. Uses `_tag_end` so containers are read as the text
    reader reads markup; raw-text elements are skipped whole. One pass over a stack, since forward
    search per container is quadratic on unclosed markup. A container never closed is left in: a
    guessed end would cut every byte after it.
    """
    s = html or ''
    if not s:
        return s
    sl = None
    if hint_lits is not None:
        sl = s.lower()
        if not any(k in sl for k in hint_lits):
            return s
    elif not hint.search(s):
        return s
    same_idx = sl is not None and len(sl) == len(s)
    cuts = []
    stack = []
    open_counts = {}
    i, n = 0, len(s)
    while i < n:
        j = s.find('<', i)
        if j < 0:
            break
        k = j + 1
        closing = k < n and s[k] == '/'
        at = k + 1 if closing else k
        m = _TAG_NAME.match(s, at)
        if m is None:
            i = j + 1
            continue
        tag = m.group(0).lower()
        after = _tag_end(s, m.end())
        if not closing and tag in _RAW_TEXT:
            close = _RAW_END[tag].search(s, after)
            i = n if close is None else _tag_end(s, close.end())
            continue
        if closing:
            if open_counts.get(tag):
                # pop until the name matches, as a browser does with misnested end tags, so a container
                # is never resolved against another element's end tag
                for pos in range(len(stack) - 1, -1, -1):
                    if stack[pos][0] == tag:
                        if stack[pos][2]:
                            cuts.append((stack[pos][1], after))
                        for t, _j, _f in stack[pos:]:
                            open_counts[t] -= 1
                        del stack[pos:]
                        break
        elif tag not in _VOID_TAGS:
            end_attr = max(m.end(), after - 1)
            attrs = s[m.end():end_attr]
            if hint_cs is not None:
                al = sl[m.end():end_attr] if same_idx else attrs.lower()
                flag = bool(hint_cs.search(al)) and test(tag, attrs)
            elif hint_lits is not None:
                al = sl[m.end():end_attr] if same_idx else attrs.lower()
                flag = any(k in al for k in hint_lits) and test(tag, attrs)
            else:
                flag = bool(hint.search(attrs)) and test(tag, attrs)
            stack.append((tag, j, flag))
            open_counts[tag] = open_counts.get(tag, 0) + 1
        i = after
    if not cuts:
        return s
    out, keep = [], 0
    for a, b in sorted(cuts):
        if a < keep:                 # a container inside a container that is already going
            keep = max(keep, b)
            continue
        out.append(s[keep:a])
        keep = b
    out.append(s[keep:])
    return ''.join(out)


def _without_feeds(html):
    """The document with the embedded social feeds removed. See `_without_containers`."""
    return _without_containers(html, _FEED_HINT, _is_feed_element, _FEED_LITS, _FEED_HINT_CS)


def _without_placeholders(html):
    """The document with the site builder's own empty states removed. See `_without_containers`."""
    return _without_containers(html, _PLACEHOLDER_HINT, _is_placeholder_element,
                               _PLACEHOLDER_LITS, _PLACEHOLDER_HINT_CS)


# A testimonial's TEXT cannot be told from the org's own words (LIMITATIONS 7.2), but its CONTAINER
# can: themes mark it by class. NOT REMOVED like a feed: taken out of the counted stream and put on
# the record via `_testimonial_blocks` and `testimonial_evidence` (SUFF_TOKEN, outside
# OWN_MECHANISMS); `class_for` and `classification_for` are untouched. A pattern, not a CSS selector,
# because a word needs non-letter boundaries: `[class*="review"]` matches `preview`. The browser
# builds its RegExp from this pattern's source, so the DOM and byte strips match the same
# containers. `quote(s)` refused: Enfold's `modern-quote` wraps the site's own headings, and
# `<blockquote>` classes already catch real quotations.
# READER COMMENTS are visitors' words on the same terms. Only the containers a comment thread is
# drawn in are named (WordPress `comments-area`, `comment-list`, `commentlist`; Wix
# `wc-comments-root`); the bare word `comment` is on icons, scripts and form fields.
TESTIMONIAL_WORDS = ('testimonial', 'testimonials', 'review', 'reviews',
                     'comments-area', 'comment-list', 'commentlist', 'wc-comments-root')
# Matched against a LOWER-CASED value, hence no IGNORECASE: under it `[^a-z]` stops excluding
# `A-Z` (here and in the browser), so a capital letter would walk through the boundary.
TESTIMONIAL_RX = re.compile(r'(?:^|[^a-z])(?:%s)(?:[^a-z]|$)' % '|'.join(TESTIMONIAL_WORDS))
# Elements that ARE a quotation in HTML. `<figure>` counts only with a `<cite>` naming who is
# quoted, since figures also hold photographs, tables and code listings.
QUOTED_TAGS = ('blockquote', 'q')
QUOTED_FIGURE_CHILD = 'cite'
# The document itself, which no quotation inside it can be. Not optional: Squarespace writes
# `tweak-quote-block-alignment-center` on <body>, and without this every Squarespace page would be
# removed. A <body> class is a document-wide setting.
QUOTED_NEVER = ('html', 'head', 'body', 'main')
# Cheap pre-check deciding whether the scan runs at all; it is loose and case-insensitive, and
# `_is_quoted_element` decides each element.
_QUOTED_HINT = re.compile('|'.join(
    [r'<blockquote', r'<q[\s/>]', r'<cite'] + [re.escape(w) for w in TESTIMONIAL_WORDS]), re.I)


def _is_quoted_element(tag, attrs_text):
    """Is this start tag a container a quotation is published in?"""
    if tag in QUOTED_TAGS:
        return True
    if tag in QUOTED_NEVER:
        return False
    at = _attr_map(attrs_text)
    # `class` and `id` only: `<a href="/reviews/">` links to testimonials, and
    # `data-testimonial-id` names a record rather than drawing it.
    return bool(TESTIMONIAL_RX.search(at.get('class', '').lower())
                or TESTIMONIAL_RX.search(at.get('id', '').lower()))


_QUOTED_LITS = ('<blockquote', '<cite') + TESTIMONIAL_WORDS
_QUOTED_WORDS_CS = re.compile('|'.join(re.escape(w) for w in TESTIMONIAL_WORDS))


def _testimonial_split(html):
    """(the document with the quoted containers taken out, the text of each one taken out).

    Same scanner as `_without_containers`; a `<figure>` becomes a container when a `<cite>` is found
    inside it, and cuts are returned. Nested containers come back as one block.
    """
    s = html or ''
    if not s:
        return s, []
    sl = s.lower()
    if not any(k in sl for k in _QUOTED_LITS) and not ('<q' in sl and _QUOTED_HINT.search(s)):
        return s, []
    same_idx = len(sl) == len(s)
    cuts = []
    stack = []
    open_counts = {}
    i, n = 0, len(s)
    while i < n:
        j = s.find('<', i)
        if j < 0:
            break
        k = j + 1
        closing = k < n and s[k] == '/'
        at = k + 1 if closing else k
        m = _TAG_NAME.match(s, at)
        if m is None:
            i = j + 1
            continue
        tag = m.group(0).lower()
        after = _tag_end(s, m.end())
        if not closing and tag in _RAW_TEXT:
            close = _RAW_END[tag].search(s, after)
            i = n if close is None else _tag_end(s, close.end())
            continue
        if closing:
            if open_counts.get(tag):
                for pos in range(len(stack) - 1, -1, -1):
                    if stack[pos][0] == tag:
                        if stack[pos][2]:
                            cuts.append((stack[pos][1], after))
                        for t, _j, _f in stack[pos:]:
                            open_counts[t] -= 1
                        del stack[pos:]
                        break
        elif tag not in _VOID_TAGS:
            end_attr = max(m.end(), after - 1)
            attrs = s[m.end():end_attr]
            if tag in QUOTED_TAGS:
                is_q = True
            elif tag in QUOTED_NEVER:
                is_q = False
            else:
                al = sl[m.end():end_attr] if same_idx else attrs.lower()
                is_q = bool(_QUOTED_WORDS_CS.search(al)) and _is_quoted_element(tag, attrs)
            stack.append([tag, j, is_q])
            open_counts[tag] = open_counts.get(tag, 0) + 1
            if tag == QUOTED_FIGURE_CHILD and open_counts.get('figure'):
                # nearest figure only: a nested figure's cite is the inner one's quotation
                for pos in range(len(stack) - 1, -1, -1):
                    if stack[pos][0] == 'figure':
                        stack[pos][2] = True
                        break
        i = after
    if not cuts:
        return s, []
    out, blocks, keep = [], [], 0
    for a, b in sorted(cuts):
        if a < keep:                 # a container inside a container that is already going
            keep = max(keep, b)
            continue
        out.append(s[keep:a])
        blocks.append(s[a:b])
        keep = b
    out.append(s[keep:])
    return ''.join(out), blocks


def _without_testimonials(html):
    """The document with the quoted containers removed, bytes in and bytes out."""
    return _testimonial_split(html)[0]


def _testimonial_blocks(html, page_text=None, feedless=None):
    """The readable text of each quoted container on this page, in the order they were published.

    Feeds are removed first, so a testimonial inside an embedded feed is not recorded twice.
    Attributed quotations printed outside any such container follow (`_quoted_speech`).
    """
    src = feedless if feedless is not None else _without_feeds(html)
    pt = page_text if page_text is not None else _page_text(html)
    return ([t for t in (' '.join(_text_from_html(b).split())
                         for b in _testimonial_split(src)[1]) if t]
            + [' '.join(s.split()) for s in _quoted_speech_segments(pt)])


def _collect_testimonials(out, seen, url, html, exclude=(), page_text=None, feedless=None):
    """This page's quoted findings, appended once per language and quotation.

    A sitewide slider would otherwise repeat on every page; the first address found is kept.
    """
    for e in testimonial_evidence(url, html, exclude=exclude, page_text=page_text, feedless=feedless):
        key = (e.language, e.quote)
        if key in seen:
            continue
        seen.add(key)
        out.append(e)


# INJECTED ADVERTISING IS NOT THE SITE'S WRITING: hidden gambling/pharmacy text on a hacked page.
# An injected page (INJECT_DISTINCT_MIN distinct terms) is read for English only; the rest of the
# site still is.
INJECT_TERMS = re.compile(
    r'\b(?:situs|judi|slot ?gacor|slot ?demo|bandar|togel|toto macau|pengeluaran|keluaran|'
    r'sbobet|казино|online[- ]casinos?|sports ?betting|poker ?online|'
    r'live-dealer-casinos?|freispiele|bonusbedingungen|gokkast\w*|free ?spins|casino ?bonus\w*|'
    r'viagra|cialis|no prescription|slot dana|rtp slot|gacor|deposit pulsa|maxwin|'
    r'kasino\w*|nettikasino\w*|kasyno\w*|cassino\w*|cazinou\w*|casinò|'
    r'blackjack|baccarat|roulette|ruleta|rulett\w*|ruletă|ruletka|bookmakers?|bahis|apostas?|apostar|'
    r'apostadores|spielothek|spielautomaten|glücksspiel\w*|sportwetten|wettanbieter|'
    r'bonukset|talletusbonus|ilmaiskierro\w*|vedonlyönti\w*|spelbolag|bonusar|'
    r'bukmacher\w*|pariuri|sazkov\w+|'
    # the help footer of an Indonesian marketplace, cloned whole by gambling doorway pages
    r'pembatalan pesanan|pengembalian barang|pesanan saya)\b'
    r'|ставки'
    r'|καζίνο|στοίχημα'
    r'|카지노|토토|배팅|슬롯'
    r'|สล็อต|คาสิโน'
    r'|カジノ|赌场|娱乐城'
    r'|\blive dealers?\b|\bfree spins\b|\bwelcome bonus\b|\bdeposit bonus\b'
    r'|\bwagering\b|\bbet365\b|\bggbet\b|\b1xbet\b|\bbetway\b|\bbetsson\b'
    r'|κουλοχέρηδες', re.I)
INJECT_DISTINCT_MIN = 3
INJECTED_NOTE = 'a page carrying injected advertising was not read for other languages'
HIJACKED_NOTE = "a home page of gambling or pharmacy advertising, not the organization's own website"


def _injected(text):
    """True when one page's text has INJECT_DISTINCT_MIN distinct advertising terms or more."""
    return len({m.group(0).lower() for m in INJECT_TERMS.finditer(text or '')}) >= INJECT_DISTINCT_MIN


def _injected_quote(body, lg):
    """True when the passage quoted for a language other than English has one advertising term.

    Catches pages under INJECT_DISTINCT_MIN: a quoted non-English passage with a term is
    advertising."""
    return bool(INJECT_TERMS.search(_quote(body, lg) or ''))


def _page_text(html, feedless=None):
    """The readable text of one document, with the furniture named by vendor taken out of it first.

    The one reader: live audit (`page.content()`), `rejudge`, plain-client rescue and
    `_confirm_server_html` all use it, so they agree. Order matters: containers (feeds,
    placeholders, testimonials, widget) are cut from markup first; the placeholder sentence list is
    applied last, to text. Testimonials return via `testimonial_evidence`.
    """
    src = feedless if feedless is not None else _without_feeds(html)
    return _without_placeholder_text(_text_from_html(_without_widget(
        _without_testimonials(_without_placeholders(src)))))


def _text_from_html(html):
    """The readable text of a document fetched without a browser.

    Removes markup the way a browser tokenizes it (see the note above); no layout or nav hiding.
    """
    s = html or ''
    n = len(s)
    out = []
    i = 0
    while i < n:
        j = s.find('<', i)
        if j < 0:
            out.append(s[i:])
            break
        out.append(s[i:j])
        k = j + 1
        nxt = s[k] if k < n else ''
        if nxt == '!':
            if s.startswith('!--', k):
                end = s.find('-->', k + 3)
                i = n if end < 0 else end + 3
            else:
                end = s.find('>', k)      # a doctype, a bogus comment, `<![CDATA[` in HTML
                i = n if end < 0 else end + 1
            out.append(' ')
            continue
        if nxt == '?':
            end = s.find('>', k)
            i = n if end < 0 else end + 1
            out.append(' ')
            continue
        start = k + 1 if nxt == '/' else k
        name = _TAG_NAME.match(s, start)
        if name is None:
            # `a < b` is not a tag.
            out.append('<')
            i = j + 1
            continue
        tag = name.group(0).lower()
        after = _tag_end(s, name.end())
        if nxt != '/' and tag in _RAW_TEXT:
            # `<script/>` does not close a script element in HTML; only `</script>` does, which is
            # why the trailing solidus is not consulted here.
            out.append(' ')
            close = _RAW_END[tag].search(s, after)
            if close is None:
                break                      # never closed: the rest of the document is not text
            i = _tag_end(s, close.end())
            continue
        out.append('\n' if (('/' + tag) if nxt == '/' else tag) in _LINE_BREAK_TAGS else ' ')
        i = after
    s = ''.join(out)
    return '\n'.join(x for x in (' '.join(l.split()) for l in _html.unescape(s).splitlines()) if x)


# Ceiling on a side fetch's declared body length, so `resp.text()` cannot read a multi-gigabyte
# body into memory. 10 MB is far above any real page.
API_MAX_BYTES = 10_485_760


def _too_large(resp):
    """True when the response declares a Content-Length past API_MAX_BYTES.

    No declared length is not refused (navigation bounds those by time). Callers apply it only when
    block_private_hosts is on, so trusted-host runs read large sitemaps whole."""
    try:
        cl = resp.headers.get('content-length')
        return cl is not None and int(cl) > API_MAX_BYTES
    except (AttributeError, TypeError, ValueError):
        return False


# Read by `WIDGET_SEL` in the browser and `_without_widget` on stored bytes, so a
# re-judge does not read a widget's autonym menu as content.
WIDGET_ID = ('google_translate_element',)
WIDGET_CLASS = ('goog-te-menu-frame', 'goog-te-menu2', 'skiptranslate', 'gtranslate_wrapper',
                'gt_switcher')
# Substring match in `class`/`id`: vendors add per-site suffixes (`weglot-container`).
WIDGET_SUBSTRING = ('weglot', 'conveythis')
WIDGET_SEL = ', '.join(
    ['#%s' % i for i in WIDGET_ID]
    + ['.%s' % c for c in WIDGET_CLASS]
    + [s for p in WIDGET_SUBSTRING for s in ('[class*="%s"]' % p, '[id*="%s"]' % p)])
_WIDGET_HINT = re.compile('|'.join(re.escape(x) for x in
                                   (WIDGET_ID + WIDGET_CLASS + WIDGET_SUBSTRING)), re.I)


def _is_widget_element(tag, attrs_text):
    """Is this start tag the translation widget's own furniture?"""
    at = _attr_map(attrs_text)
    ident = at.get('id', '').strip().lower()
    if ident in WIDGET_ID:
        return True
    cls = at.get('class', '').lower()
    if any(c in WIDGET_CLASS for c in cls.split()):
        return True
    return any(p in cls or p in ident for p in WIDGET_SUBSTRING)


_WIDGET_LITS = tuple(x.lower() for x in (WIDGET_ID + WIDGET_CLASS + WIDGET_SUBSTRING))
_WIDGET_HINT_CS = re.compile(_WIDGET_HINT.pattern.lower())


def _without_widget(html):
    """The document with the widget's own furniture removed. The byte half of `_strip_widget`."""
    return _without_containers(html, _WIDGET_HINT, _is_widget_element,
                               _WIDGET_LITS, _WIDGET_HINT_CS)


# How far either end of a quote may travel to avoid cutting a word.
QUOTE_SNAP = 24


def _snip(text, a, b, snap=QUOTE_SNAP):
    """`text[a:b]`, with each end moved off the middle of a word.

    Each end travels up to `snap` characters to the nearest space and does not move when none is
    that close, so a quote in a script written without spaces does not collapse to nothing.
    """
    a, b = max(0, a), min(len(text), b)
    if a >= b:
        return ''
    if a > 0 and not text[a - 1].isspace() and not text[a].isspace():
        j, stop = a, min(a + snap, b)
        while j < stop and not text[j].isspace():
            j += 1
        if j < stop:
            a = j + 1
    if b < len(text) and not text[b].isspace() and not text[b - 1].isspace():
        j, stop = b, max(b - snap, a + 1)
        while j > stop and not text[j - 1].isspace():
            j -= 1
        if j > stop:
            b = j - 1
    return text[a:b].strip()


def _aux_quote(text, lang, n=140):
    """The first block of text the auxiliary reader reads as this language, or ''.

    Splits as `_aux_languages` does, so the quote shows what was read and not the page's English
    opening. Asks `_aux_name` instead of a langid code lookup, since Sorani has no code.
    """
    if lang not in AUX_NAMES:
        return ''
    if _ft() is None:
        return ''
    for block in AUX_SPLIT.split(text)[:200]:
        if not _aux_asked(block):
            continue
        if _aux_name(_lid(block)[0], block) == lang:
            return _snip(block, 0, n)
    return ''


def _quote(text, lang, n=140):
    text = _nfc(text)
    rx = FUNC_RX.get(lang)
    # A language with its own script AND a function-word list is quoted from the script first,
    # since romanized Ukrainian `take` is English too. With no script run, the romanized window is
    # quoted.
    _own = _coverage_script(lang) if rx else None
    if _own:
        m = re.search(_own + '{6,}', text)
        if m:
            return _snip(text, m.start() - 20, m.start() + n)
    if rx:
        # Quote the WINDOW that fired (same fold and spans as `languages_in`), not the first
        # matching word, which can be a stray header word far from the qualifying passage.
        folded, offsets = _fold_offsets(text)
        spans = _func_spans(lang, text, folded, offsets,
                            [(m.start(), m.group(0).lower()) for m in FUNC_RX[ENGLISH].finditer(folded)])
        if spans and offsets:
            a = offsets[min(spans[0][0], len(offsets) - 1)]
            return _snip(text, a - 40, a + n)
        run = _prose_runs(text).get(lang)
        if run:
            return _snip(text, run[0] - 20, run[0] + n)
        m = rx.search(text)
        if m: return _snip(text, m.start() - 40, m.start() + n)
    # Range via `_coverage_script`, which maps languages to scripts (e.g. Russian to Cyrillic).
    # Quote only, no classification.
    pat = _coverage_script(lang)
    if pat:
        m = re.search(pat + '{6,}', text)
        if m: return _snip(text, m.start() - 20, m.start() + n)
    aux = _aux_quote(text, lang, n)
    return aux if aux else text[:n]


# --------------------------------------------------------------------- naming a translation vendor


FUNC_RX = {k: re.compile(r'\b(?:' + '|'.join(_fold(v).split()) + r')\b', re.I) for k, v in FUNC.items()}
# The language this instrument reports and never counts; in FUNC to share the Latin-list machinery,
# named so the places that must not count it say so once.
ENGLISH = 'English'
# Words that belong to one language alone; one must match before a language is reported, so a
# Spanish page cannot report Portuguese on shared vocabulary. English is left out of the count so
# adding it cannot shrink another language's own word list; it shares no word with the other lists,
# checked by `test_english_shares_no_word_with_another_language`.
_SHARED = {w for w, c in collections.Counter(
    w for k, v in FUNC.items() if k != ENGLISH
    for w in set(_fold(v).split())).items() if c > 1}
FUNC_ONLY_RX = {k: re.compile(r'\b(?:' + '|'.join(sorted(set(_fold(v).split()) - _SHARED)) + r')\b', re.I)
                for k, v in FUNC.items() if set(_fold(v).split()) - _SHARED}
_FUNC_WORD_LANGS = collections.defaultdict(list)
for _fnm, _fv in FUNC.items():
    for _fw in set(_fold(_fv).split()):
        _FUNC_WORD_LANGS[_fw].append(_fnm)
_FUNC_WORD_LANGS = {k: tuple(v) for k, v in _FUNC_WORD_LANGS.items()}
_FUNC_TOK_RX = re.compile(r'\w+')

# No `karen`: spliced into the href test at `_link_score`, it would score `/staff/karen-lee/` as a
# language route. Karen is still found through the exact switcher lookup.
LANGWORD = (r'spanish|espanol|chinese|korean|vietnamese|arabic|russian|french|haitian|creole|kreyol|somali|'
            r'amharic|tagalog|nepali|dari|pashto|swahili|burmese|ukrainian|portuguese|hmong|khmer|'
            r'farsi|persian|urdu|bengali|punjabi|hungarian|latvian|polish|italian|german')

# A vendor name that is also ordinary prose or a JSON key is a false marker, worse than a missing
# one: under rule 14 one stray match moves a site to machine_translate. Bare `smartling` is mostly a
# shop platform's JSON key; real installs sign with a `smartling-<lang>` body class or the vendor's
# delivery host, and both alternatives are needed.
SMARTLING_RX = (r'smartling-[a-z]{2}\b|//[^/"\'\s]*\.smartling\.com|'
                r'class=["\'][^"\']*\bsl_(?:norewrite|notranslate)')
# SMARTLING PROXY ENGLISH DOOR: a Smartling proxy's English front door may have only
# `class="notranslate sl_norewrite"` on the menu; without it the proxy's languages read as the
# site's own. sl_norewrite/sl_notranslate are matched only inside a class attribute.
# ONELINK: TransPerfect's OneLink (`onelink-edge.com`, `OneLinkTx`, `GlobalLinkNoTx`) may deliver
# machine or human output, so it is recorded like Smartling. Bare `onelink` is not the pattern:
# AppsFlyer deep links live at `onelink.me`.
ONELINK_RX = r'onelink-edge\.com/|\bOneLinkTx|\bGlobalLinkNoTx'
# Addresses the Google widget's RUNTIME fetches after the loader runs (script, stylesheet, logo).
# They appear in rendered documents and never in server documents.
# Anchored to asset paths, since a bare `translate.googleapis.com`
# matches the API called server-side. A plain translate.google.com hyperlink is still not a widget.
GOOGLE_RUNTIME_RX = (r'translate\.googleapis\.com/_/translate_http/|'
                     r'gstatic\.com/_/translate_http/_/ss/|'
                     r'gstatic\.com/s/i/productlogos/translate/')
# MT_RX is not used by the audit (which names from MT_NAME and routes from ROUTE_WIDGET); kept
# public for callers testing a stored page for any widget marker, so AMBIGUOUS_NAME markers are in
# it too. Everything MT_NAME or AMBIGUOUS_NAME names matches here, not the reverse; the Google
# loader and `googleTranslateElementInit` are included so the two agree on a consent-gated site.
# `translate\.goog` is anchored to the proxy host, or it matches translate.google.com.
# Vendor markers are verbatim capture strings: TRANSPOSH (anchored, the word is also a surname),
# PRISNA GWT (loads Google only on demand), LINGUISE, EASYLING, the Microsoft Translator widget
# (endpoint and element id; a bare bv.aspx link is a hyperlink) and the Yandex widget.
# False fingerprints, never to be added: `lionbridge` (MillionBridges), `smartcat`
# (smartcatalogiq.com, theme credits), `crowdin` ("overcrowding"); `weblate`, `ackuna` unconfirmed.
TRANSPOSH_RX = r'transposh'
# More Google installs: the `google-translate-customization` meta tag and
# `google_translate_languages` select of a municipal template, and the Drupal Google Translator
# module's `google-translator-switch`.
GOOGLE_INSTALL_RX = (r'name=["\']google-translate-customization["\']|'
                     r'id=["\']google_translate_languages["\']|google-translator-switch')
# GOOGLE LANGUAGE TRANSLATOR (WordPress) mounts the element at `google_language_translator` and
# loads the runtime only when the menu opens.
# RECITE ME's toolbar Translation button machine-renders the page. Named by its loader only, never
# the PDF tool on document-remediator.reciteme.com, which translates nothing.
# GPTRANSLATE, the Joomla `mod_gptranslate` flag switcher.
GPTRANSLATE_RX = r'mod_gptranslate|gpt_float_switcher'
# FRENGLISH, a WordPress plugin that serves machine-translated copies of each page and draws a
# `frenglish-language-selector`. Named by the plugin path or the selector.
FRENGLISH_RX = r'/plugins/frenglish-translations/|(?<![\w-])frenglish-language-selector'
RECITE_RX = (r'(?<![a-z-])(?:[a-z]+)?api\.reciteme\.com/asset/js|\bRecite\.load\(|'
             r'cdn\.reciteme\.com/reciteme_toolbar_launcher')
# AN EMPTY GTRANSLATE WRAPPER IS NOT AN INSTALL. A municipal template writes an empty
# `gtranslate_wrapper` div that nothing fills. A real install leaves its plugin folder, script host,
# settings object, handler, block or a filled wrapper. A wrapper filled by an inline script reads as
# bare in a store that empties inline scripts.
GTRANSLATE_INSTALL_RX = (r'gtranslate\.(?:net|io)|gtranslateSettings|doGTranslate|'
                         r'/plugins/gtranslate/|mod_gtranslate|block-gtranslate|gtranslate[_-]block|'
                         r'gtranslate_menu_wrapper|menu-item-gtranslate|gtranslate\.css|nc\.gtranslate\.js|'
                         r'class=["\'][^"\']*\b(?:gt_(?:float|switcher|selector|container)[\w-]*|glink)\b|'
                         r'class=["\']gtranslate_wrapper["\'][^>]*>\s*<(?!/)')
# The Google element itself, distinct from its runtime. UserWay loads Google's runtime for its own
# translation module, often switched off, so with UserWay on the page Google is named only beside
# the element, gadget, combo, loader or init callback. Not widened to every runtime-only page
# (fixture `google_runtime_render_only`).
GOOGLE_ELEMENT_RX = (r'google_translate_element|goog-te-(?:gadget|combo|menu)|'
                     r'translate\.google\.com/translate_a/element|googletranslateelementinit')
# AN INSTALL THAT NEVER LOADS: the element id and `googleTranslateElementInit` with no element.js
# and no control. Alone they name Google only beside a TRIGGER, since on-demand loading is common:
# an id, class or label naming translation or language (not the element itself, not a CSS
# transform like `-translate-x-1`), or two options or links offering a language.
GOOGLE_LIVE_RX = re.compile(r'translate_a/element|goog-te|translate\.google|translate\.goog|'
                            r'translate\.googleapis|gstatic\.com/_/translate_http|VIpgJd|'
                            r'skiptranslate|glt-|gtranslate', re.I)
_TRIGGER_ATTR_RX = re.compile(r'\b(?:id|class|aria-label|title|alt)=["\']([^"\']+)["\']', re.I)
_TRIGGER_TOKEN_RX = re.compile(r'translat|language|idioma|^lang-', re.I)
_CSS_TRANSFORM_RX = re.compile(r'(?:^|[:-])translate-[xyz]\b|^translate[xyz]?$', re.I)
_TRIGGER_TEXT_RX = re.compile(r'<(?:option|a|button|li|span)\b[^>]*>\s*([^<]{2,30})<', re.I)


def _google_unloaded(html):
    """True when the Google element's id or callback is all there is: no loader, nothing rendered,
    and no control that could load it. `html` arrives with style bodies and comments removed."""
    if not re.search(r'google_translate_element|googletranslateelementinit', html, re.I):
        return False
    if GOOGLE_LIVE_RX.search(html) or re.search(GLT_PLUGIN_RX, html, re.I):
        return False
    for v in _TRIGGER_ATTR_RX.findall(html):
        for tok in v.split():
            if (tok.lower() != 'google_translate_element' and _TRIGGER_TOKEN_RX.search(tok)
                    and not _CSS_TRANSFORM_RX.search(tok)):
                return False
    offered = {t.strip() for t in _TRIGGER_TEXT_RX.findall(html)
               if _langlabel(t.strip())
               and _lookup_language(LANG_TOKEN, t.strip()) != SWITCHER_ENGLISH}
    return len(offered) < 2


# THE RUNTIME WITH NOTHING TO OPERATE IT. A Revize template loads element.js on every page and
# binds it to a `#translation-links` menu a site may lack, so the runtime alone with no trigger does
# not name Google. Tested over the whole site, since the trigger need not be on every page.
_RUNTIME_SELF_TOKEN_RX = re.compile(r'^(?:skiptranslate|notranslate|google_translate_element)$|^VIpgJd',
                                    re.I)
GOOGLE_RUNTIME_ONLY_NOTE = ('the Google runtime loaded with no control to operate it, so no widget '
                            'was counted')
# A control that opened Google's translate.goog proxy of this site: the only record of that
# click a stored capture holds, so a re-judge can name Google as the live audit did.
GOOGLE_PROXY_NOTE = "a language control opened Google's proxy of this site"
# THE CUSTOMIZATION TAG WITH NOTHING BEHIND IT. `google-translate-customization` is a setting of the
# element and outlives it: a site can keep the tag with no element, runtime, select, link or
# control. The tag names Google only beside another Google sign somewhere on the site.
GOOGLE_META_RX = re.compile(r'''<meta\b[^<>]*\bname=["']google-translate-customization["'][^<>]*>''', re.I)
# Any other way Google is named, read off a document with the tag taken out. Wider than
# GOOGLE_BEYOND_RUNTIME_RX: the cookie-and-frame pair, a `#googtrans(` link and the
# runtime's own `goog-te-` classes each name Google with no tag, and none of them is this case.
_GOOGLE_OTHER_SIGN_RX = re.compile(
    r'google_translate_element|goog-te|googletranslateelementinit|googtrans|translate\.google\.|'
    r'translate\.goog\b|translate_a/element|translate\.googleapis\.|google_language_translator|'
    r'google_translate_languages|google-translator-switch|evo_v2_translate_option|evov2translateelementinit|'
    r'/plugins/google-language-translator/|gstatic\.com/_/translate_http/|productlogos/translate/',
    re.I)
GOOGLE_META_ONLY_NOTE = ('a Google Translate customization tag with no element, runtime or control '
                         'on any page read, so no widget was counted')


def _translation_trigger(html):
    """Whether a document has a control that could operate a translation runtime."""
    hl = (html or '').lower()
    if any(k in hl for k in ('translat', 'language', 'idioma', 'lang-')):
        for v in _TRIGGER_ATTR_RX.findall(html or ''):
            vl = v.lower()
            if not any(k in vl for k in ('translat', 'language', 'idioma', 'lang-')):
                continue
            for tok in v.split():
                if (_TRIGGER_TOKEN_RX.search(tok) and not _CSS_TRANSFORM_RX.search(tok)
                        and not _RUNTIME_SELF_TOKEN_RX.search(tok)):
                    return True
    offered = {t.strip() for t in _TRIGGER_TEXT_RX.findall(html or '')
               if _langlabel(t.strip())
               and _lookup_language(LANG_TOKEN, t.strip()) != SWITCHER_ENGLISH}
    return len(offered) >= 2


def _google_signs(html):
    """(names Google beyond its runtime, has a trigger, has the customization tag, names
    Google some other way than the tag) for one document.

    The tag is set aside before the first test; see GOOGLE_META_RX."""
    full = html or ''
    if '</style' in full.lower():
        full = STYLE_BODY_RX.sub(r'\1\2', full)
    full = _drop_comments(full)
    fl = full.lower()
    h = GOOGLE_META_RX.sub('', full) if 'google-translate-customization' in fl else full
    return (bool(GOOGLE_BEYOND_RUNTIME_RX.search(h)), _translation_trigger(h),
            h != full, bool(_GOOGLE_OTHER_SIGN_RX.search(h)))


def _drop_google_runtime_only(r, beyond, trigger, meta_only=False):
    """`meta_only`: the tag was on a page read and nothing else of Google's was on any."""
    if r.machine_translation != 'Google Translate':
        return
    if meta_only:
        note = GOOGLE_META_ONLY_NOTE         # a control has nothing to operate, whatever its label
    elif not beyond and not trigger:
        note = GOOGLE_RUNTIME_ONLY_NOTE
    else:
        return
    r.machine_translation = ''
    if note not in r.note:
        r.note = (r.note + '; ' if r.note else '') + note


# A CONSENT-GATED LOADER WITH NOTHING TO LOAD IT FROM: one template's consent registry loads Google
# only on a click on `.iwt_switcher_wrapper`, which a page may lack. Without the switcher the
# loader's address is not read.
IWT_LOADER_RX = re.compile(r'''(iwt_translate_script\.src\s*=\s*)(['"])[^'"]*\2''', re.I)
IWT_SWITCHER_RX = re.compile(r'''class=["'][^"']*\biwt_switcher_wrapper\b''', re.I)
# A SQUARESPACE LANGUAGE PICKER WITH NO LANGUAGE IN IT: Weglot's script is injected on any site
# that enabled the integration, but only `language-item` entries in `#language-picker-menu` mean a
# language is on. Rendered documents only.
SQS_PICKER_RX = re.compile(r'''id=["']language-picker-menu["']''', re.I)
SQS_PICKER_ITEM_RX = re.compile(r'''class=["'][^"']*\blanguage-item\b''', re.I)
# A Weglot script whose project is gone: Weglot answers a deleted project's settings request with
# 403 or `deleted_at` and the script draws nothing. A live install draws a switcher, stylesheet or
# Squarespace picker item into the rendered document; a served document never contains these, so
# only rendered documents are tested. A non-English `hreflang` alternate is not a sign: alternates
# outlive a deleted project.
WEGLOT_LIVE_RX = re.compile(
    r'''weglot-container|\bwg-drop\b|\bwg-default\b|country-selector|weglot_switcher|'''
    r'''weglot(?:\.min)?\.css''', re.I)
WEGLOT_GONE_NOTE = 'a Weglot script drew nothing on any page read, so no widget was counted'


_WEGLOT_LITS = ('weglot', 'wg-drop', 'wg-default', 'country-selector', 'language-item')


def _weglot_drawn(html):
    hl = (html or '').lower()
    if not any(k in hl for k in _WEGLOT_LITS):
        return False
    if SQS_PICKER_ITEM_RX.search(html or '') or WEGLOT_LIVE_RX.search(html or ''):
        return True
    # A page Weglot served in another language (html lang not English) is a live project whether
    # or not a switcher was drawn; a deleted project serves no such page.
    m = LANG_ATTR.search(html or '')
    return bool(m) and not m.group(1).lower().startswith('en')


def _drop_weglot_gone(r, drawn):
    """Over the whole site and not one document, because the script and the switcher it draws need
    not be on the same page, and a front page read with a plain client (`drawn` is then True) is
    a served document that never contains what the script draws."""
    if r.machine_translation == 'Weglot' and not drawn:
        r.machine_translation = ''
        if WEGLOT_GONE_NOTE not in r.note:
            r.note = (r.note + '; ' if r.note else '') + WEGLOT_GONE_NOTE


class _SiteWidgetSigns:
    """What the pages read showed about whether a named widget can be operated at all.

    Fed one document at a time by the live crawl and by `rejudge`, and decided once over the
    site, so the two readers apply the same tests (WEGLOT_LIVE_RX, GOOGLE_RUNTIME_ONLY_NOTE).
    """
    __slots__ = ('weglot', 'google_beyond', 'google_trigger', 'google_meta', 'google_other')

    def __init__(self):
        self.weglot = self.google_beyond = self.google_trigger = False
        self.google_meta = self.google_other = False

    def see(self, html, served=False):
        self.weglot = self.weglot or served or _weglot_drawn(html)
        beyond, trigger, meta, other = _google_signs(html)
        self.google_beyond = self.google_beyond or beyond
        self.google_trigger = self.google_trigger or trigger
        self.google_meta = self.google_meta or meta
        self.google_other = self.google_other or other

    def settle(self, r):
        _drop_weglot_gone(r, self.weglot)
        _drop_google_runtime_only(r, self.google_beyond, self.google_trigger,
                                  meta_only=self.google_meta and not self.google_other)




def _google_hash_links(html):
    """G6: a `#googtrans(en|xx)` link whose target is a language other than English."""
    return any(not m.group(1).lower().startswith('en') for m in GOOGLE_HASH_LINK_RX.finditer(html))


def _opencities_toolbar(html):
    """The OpenCities language toolbar with a language other than English behind it.

    Two forms: a no-script list of `?oc_lang=` links, or only the button (`toolbar-button-language`)
    that loads the list when opened; both count.
    """
    return bool(OPENCITIES_TOOLBAR_RX.search(html)
                and (OPENCITIES_OTHER_LANGUAGE_RX.search(html)
                     or OPENCITIES_BUTTON_RX.search(html)))


def _google_concatenated_target(html):
    """G2: the same address with `u=` built in script from the address bar."""
    for m in GOOGLE_LINK_RX.finditer(html):
        a = max(0, m.start() - CONCATENATED_TARGET_WINDOW)
        b = min(len(html), m.end() + CONCATENATED_TARGET_WINDOW)
        if CONCATENATED_TARGET_RX.search(html[a:b]):
            return True
    return False




def _google_element_runtime(html):
    """G4: the element's own cookie name together with the class it puts on its own frame."""
    return bool(GOOGLE_COOKIE_RX.search(html)) and bool(GOOGLE_SKIPTRANSLATE_RX.search(html))


def _cms_declared_translation(html):
    """G5: the content manager's asset host, its translation payload, and a second language in it."""
    return bool(APPTEGY_ASSET_RX.search(html) and APPTEGY_PAYLOAD_RX.search(html)
                and APPTEGY_SECOND_LANGUAGE_RX.search(html))


def unnamed_control(html):
    """Is there an element on this page whose whole label is the word Translate.

    An observation, not a vendor name: it says a control was drawn, not what it does. It feeds
    AUTHOR_UNKNOWN_WIDGET, which hands the site to a person.
    """
    s = html or ''
    if 'translate' not in s.lower():
        return False
    return bool(UNNAMED_CONTROL_RX.search(s))


def _google_own_target_any(html, urls):
    if not urls:
        return False
    for m in GOOGLE_LINK_RX.finditer(html):
        got = GOOGLE_LINK_TARGET_RX.search(
            m.group(1).replace('&amp;', '&').replace('&#038;', '&').replace('&#38;', '&'))
        if got:
            t = _target_address(got.group(1))
            if any(_same_site(u, t) or _same_name_other_suffix(u, t) for u in urls):
                return True
    for m in GOOGLE_LINK_FRAGMENT_RX.finditer(html):
        t = _target_address(m.group(1))
        if any(_same_site(u, t) for u in urls):
            return True
    return False


def _google_own_proxy_any(html, urls):
    if not urls:
        return False
    for m in GOOGLE_PROXY_HOST_RX.finditer(html):
        t = 'https://' + _undash_proxy_host(m.group(1))
        if any(_same_site(u, t) for u in urls):
            return True
    return False


def widget_name(html, url='', also=()):
    """The vendor this document names, or ''.

    The single scanner shared by the live crawl, the re-judge and the tests. MT_NAME is checked
    first and in its own order, so Google element plus GTranslate wrapper reports Google Translate.

    `url` is the site's own address. Fingerprints G1 and G3 need it to ask whether the page handed
    to Google is this site's; without it they do not fire. The other three read the
    document alone. Names found this way are MT_ADDRESS_NAME, checked against the kind table by
    `test_the_vendor_lists_and_the_kind_table_agree`.
    """
    html = html or ''
    if not html:
        return ''
    hl = html.lower()
    # A stylesheet that names a widget is not the widget: accessibility toolbars ship
    # `.goog-te-combo` rules in case a site runs one. Style bodies are emptied; a stylesheet link
    # is kept.
    changed = False
    if '</style' in hl:
        html = STYLE_BODY_RX.sub(r'\1\2', html)
        changed = True
    if '<!--' in html:
        html = _drop_comments(html)
        changed = True
    if 'iwt_translate_script' in hl and not IWT_SWITCHER_RX.search(html):
        html = IWT_LOADER_RX.sub(r'\1\2\2', html)
        changed = True
    if changed:
        hl = html.lower()
    # The customization tag with nothing else of Google's does not outrank another vendor, or a
    # leftover tag beside a working GTranslate names Google, the site-level test drops Google and
    # no widget is left. Alone on a document the tag still names Google.
    if 'google-translate-customization' in hl:
        _untagged = GOOGLE_META_RX.sub('', html)
        if _untagged != html and not _GOOGLE_OTHER_SIGN_RX.search(_untagged):
            _other = widget_name(_untagged, url, also)
            if _other:
                return _other
    for nm, rx, hints in _MT_NAME_FAST:
        if not any(k in hl for k in hints):
            continue
        if rx.search(html):
            if nm == 'GTranslate' and not re.search(GTRANSLATE_INSTALL_RX, html, re.I):
                continue                # an empty template wrapper; see GTRANSLATE_INSTALL_RX
            if (nm == 'Weglot' and SQS_PICKER_RX.search(html)
                    and not SQS_PICKER_ITEM_RX.search(html)):
                continue                # an empty Squarespace picker; see SQS_PICKER_RX
            if (nm == 'Google Translate' and re.search(USERWAY_RX, html, re.I)
                    and not re.search(GOOGLE_ELEMENT_RX, html, re.I)):
                continue                # UserWay's own module; see GOOGLE_ELEMENT_RX
            if nm == 'Google Translate' and _google_unloaded(html):
                continue                # an install that never loads; see GOOGLE_LIVE_RX
            return nm
    # `also`: other addresses that are this site's own, above all the one requested. A site may hand
    # Google an old address of its own, which G1 refuses against the final address alone.
    owned = list(dict.fromkeys(x for x in (url,) + tuple(also or ()) if x))
    if ('translate.google.' in hl and (
            _google_own_target_any(html, owned) or _google_concatenated_target(html))):
        return 'Google Translate'
    if 'translate.goog' in hl and _google_own_proxy_any(html, owned):
        return 'Google Translate'
    if 'googtrans' in hl and 'skiptranslate' in hl and _google_element_runtime(html):
        return 'Google Translate'
    if 'googtrans(' in hl and _google_hash_links(html):
        return 'Google Translate'
    if ('apptegy.net' in hl or 'thrillshare.com' in hl) and _cms_declared_translation(html):
        return 'Apptegy'
    if 'toolbar-language' in hl and _opencities_toolbar(html):
        return 'OpenCities Translate'
    if 'userwaylsticon' in hl and 'ulsti' in hl and USERWAY_TRANSLATE_ON_RX.search(html):
        return 'UserWay Translate'
    return ''


def _own_google_proxy(base, url):
    """Whether `url` is Google's translation proxy of the site at `base`."""
    m = GOOGLE_PROXY_HOST_RX.match(url or '')
    return bool(m) and _same_site(base, 'https://' + _undash_proxy_host(m.group(1)))


def _record_proxy(outcome):
    """Note, in the caller's outcome dict, that a control opened Google's proxy of the site."""
    if outcome is not None:
        outcome['google_proxy'] = True


# ----------------------------------------------------------------- what a language switcher offers


def _langlabel(s):
    """`LANGLABEL` against a control's visible text, in the composed form the pattern is written in.

    None for a label naming a PLACE (`Russian Federation`, see CLICK_EXCLUDE).
    """
    t = _strip_cf(_nfc(s))
    if CLICK_EXCLUDE_RX.search(t):
        return None
    return LANGLABEL.match(t)


# How many <option> candidates one <select> may contribute. One select is one control; two, because
# the first option is often a placeholder or the current language and `_select_drive` needs another.
# Without a cap, one Google Translate combo (~100 options) spends the whole `limit` on Afrikaans and
# Albanian.
SELECT_OPTION_CANDIDATES = 2

# Distinct language-named labels above which a page is a vendor MENU, not controls to work one by
# one (catches anchor-list menus the per-select cap misses, with no vendor list to go stale).
MENU_SIZE = 30

# Which option of a full vendor menu is driven first: the languages most served in the US, so an
# alphabetical menu does not report Amharic first. Orders clicks only; no rule reads it. A curated
# switcher (below MENU_SIZE) keeps page order.
MENU_PREFERENCE = ('Spanish', 'Chinese', 'Vietnamese', 'Korean', 'Arabic', 'Tagalog', 'Russian',
                   'French', 'Haitian Creole', 'Portuguese')


def _menu_first(cands):
    """A vendor menu's candidates, most-served language first, page order inside a tie.

    Labels resolve through the switcher vocabulary, so `Espanol`, `Spanish` and `es` are one
    language. Unresolved labels keep their place behind the preferred ones; `sorted` is stable.
    """
    rank = {name: i for i, name in enumerate(MENU_PREFERENCE)}
    return sorted(cands, key=lambda p: rank.get(_lookup_language(LANG_TOKEN, p[1]), len(rank)))


# The note rule 16 reads when a clicked control produced nothing. One constant: three call sites
# derive the flag from it, and a drifted copy silently disables rule 16.
CONTROL_DEAD_NOTE = 'a clicked language control changed nothing'
# Said beside CONTROL_DEAD_NOTE when the clock stopped the control scan with candidates left: a
# weaker observation for rule 16, recorded so the shape is countable; no class moves on it. Not a
# starved clock: controls are worked before the interior crawl.
CONTROL_SCAN_CUT_NOTE = 'the clock stopped the language controls before they were all worked'
# Rule 15's sentence, the same way: one constant, four call sites, and a drifted copy in any of
# them is rule 15 silently not firing.
ROUTE_ENGLISH_NOTE = 'locale route returned English'
# The class that observation produced. It is NOT english_only, which asserts that no other
# language was found; a control that was worked and did nothing says what this client could
# obtain. No reading returns it; kept so stored results that hold it still read.
MT_ERROR = 'machine_translate_error'


def _new_language(after, before, exclude=()):
    """Whether `after` has a language other than English that `before` did not.

    Catches in-place translations that leave the first 400 characters (the dead-control test)
    unchanged, e.g. a `notranslate` header. Asked only when those characters match.
    """
    if after == before:
        return False
    try:
        new = set(languages_in(after, exclude=exclude, script_words=True))
        old = set(languages_in(before, exclude=exclude, script_words=True))
    except Exception:
        return False
    return bool((new - old) - {ENGLISH})


# `languages` is the organization's own writing and `machine_translation` one vendor name; the
# switcher's option list records which languages a widget offers. Read off `home_html` (taken
# before `_strip_widget`), so no extra request or click, and `rejudge` reproduces it exactly.
# Rendered documents contain it far more often than plain ones, since Google's combo is built by
# JavaScript.
#
# Not a switcher: a COUNTRY dropdown (donation forms; values are country names) and a directory's
# PROVIDER-LANGUAGE facet (real language labels but slug values and no widget class). So a group
# needs an explicit language-selection signal, and its labels must resolve.

# Codes of this package's own vocabulary (AUX_ISO holds only the auxiliary reader's additions).
# A name here the detector cannot read belongs in SWITCHER_ONLY.
SWITCHER_ISO = {
    'es': 'Spanish', 'zh': 'Chinese', 'zh-cn': 'Chinese', 'zh-tw': 'Chinese', 'zh-hans': 'Chinese',
    'zh-hant': 'Chinese', 'yue': 'Chinese', 'ko': 'Korean', 'vi': 'Vietnamese', 'ar': 'Arabic',
    'ru': 'Russian', 'fr': 'French', 'ht': 'Haitian Creole', 'pt': 'Portuguese', 'so': 'Somali',
    'am': 'Amharic', 'ti': 'Tigrinya', 'om': 'Oromo', 'tl': 'Tagalog', 'fil': 'Tagalog',
    'ja': 'Japanese',
    'km': 'Khmer',
    'ne': 'Nepali', 'hi': 'Hindi', 'bn': 'Bengali', 'th': 'Thai', 'he': 'Hebrew', 'iw': 'Hebrew',
    'de': 'German', 'it': 'Italian', 'pl': 'Polish', 'ro': 'Romanian', 'tr': 'Turkish',
    'hu': 'Hungarian', 'id': 'Indonesian', 'sq': 'Albanian', 'lv': 'Latvian', 'uk': 'Ukrainian',
    'bg': 'Bulgarian', 'be': 'Belarusian', 'mk': 'Macedonian', 'sr': 'Serbian',
    'bs': 'Bosnian/Croatian/Serbian', 'hr': 'Bosnian/Croatian/Serbian',
    # Google writes `my` for Burmese and `hmn` for Hmong; Pashto arrives through AUX_ISO.
    'my': 'Burmese', 'hmn': 'Hmong',
    # Kurdish: Google writes `ku` (Kurmanji) and `ckb` (Sorani), both labeled `Kurdish`; `kmr` is a
    # third Kurmanji code.
    'ku': 'Kurdish', 'ckb': 'Kurdish', 'kmr': 'Kurdish',
}

# Names a switcher may be reported offering that the reader cannot read a page in. A reporting-only
# asymmetry, pinned by name so an addition shows in review. Empty. Kurdish: Sorani is read via
# `_aux_name` (see SORANI_NAME) and Kurmanji is not, so `Kurdish` in `switcher_languages` but not
# `languages` may be an unread Kurmanji site.
SWITCHER_ONLY = frozenset()

# The autonyms a switcher writes, mapped to the name the package reads that language under. This is
# the SOURCE of the click vocabulary (`_click_vocabulary` builds LANGNAME from it), so a label the
# package can name is a label it will work.
SWITCHER_AUTONYM = {
    'español': 'Spanish', 'espanol': 'Spanish', '中文': 'Chinese', '简体': 'Chinese',
    '简体中文': 'Chinese', '繁體': 'Chinese', '繁體中文': 'Chinese', '한국어': 'Korean',
    'tiếng việt': 'Vietnamese', 'tieng viet': 'Vietnamese', 'العربية': 'Arabic',
    'русский': 'Russian', 'français': 'French', 'francais': 'French', 'kreyòl': 'Haitian Creole',
    'kreyol': 'Haitian Creole', 'kreyòl ayisyen': 'Haitian Creole',
    'kreyol ayisyen': 'Haitian Creole', 'português': 'Portuguese', 'portugues': 'Portuguese',
    'soomaali': 'Somali', 'afsoomaali': 'Somali', 'af-soomaali': 'Somali',
    # ትግርኛ: the exonym resolves through COVERED; this is the autonym a menu writes.
    'af soomaali': 'Somali', 'አማርኛ': 'Amharic', 'ትግርኛ': 'Tigrinya',
    # both spellings a control writes, the bare name and the way the language names itself
    'afaan oromoo': 'Oromo', 'oromoo': 'Oromo', 'tagalog': 'Tagalog',
    'नेपाली': 'Nepali', '日本語': 'Japanese', 'ខ្មែរ': 'Khmer', 'українська': 'Ukrainian',
    'deutsch': 'German', 'italiano': 'Italian', 'polski': 'Polish', 'português brasileiro':
    'Portuguese', 'shqip': 'Albanian', 'türkçe': 'Turkish', 'magyar': 'Hungarian',
    'فارسی': 'Persian', 'دری': 'Persian', 'עברית': 'Hebrew', 'ไทย': 'Thai', 'हिन्दी': 'Hindi',
    # Brahmic-script autonyms: the English names already resolved through COVERED/AUX_NAMES; these
    # are the spellings a community organization puts on the control.
    'বাংলা': 'Bengali', 'অসমীয়া': 'Assamese', 'ਪੰਜਾਬੀ': 'Punjabi', 'ગુજરાતી': 'Gujarati',
    'தமிழ்': 'Tamil', 'తెలుగు': 'Telugu', 'հայերեն': 'Armenian', 'ქართული': 'Georgian',
    'bahasa indonesia': 'Indonesian', 'kiswahili': 'Swahili',
    'latviešu': 'Latvian', 'lietuvių': 'Lithuanian', 'română': 'Romanian', 'български': 'Bulgarian',
    'မြန်မာ': 'Burmese', 'မြန်မာဘာသာ': 'Burmese', 'hmoob': 'Hmong', 'lus hmoob': 'Hmong',
    'پښتو': 'Pashto', 'کوردی': 'Kurdish', 'kurdî': 'Kurdish', 'kurdi': 'Kurdish',
}

# The English names a switcher writes that are not the name this package reads the language under.
# Every value is a name the package can already report; an unreadable language is left unresolved
# and counted.
SWITCHER_ALIAS = {
    'filipino': 'Tagalog', 'farsi': 'Persian', 'dari': 'Persian', 'mandarin': 'Chinese',
    'cantonese': 'Chinese', 'creole': 'Haitian Creole', 'haitian': 'Haitian Creole',
    'bosnian': 'Bosnian/Croatian/Serbian', 'croatian': 'Bosnian/Croatian/Serbian',
    # Google writes `Myanmar (Burmese)`, which SWITCHER_TRIM reduces to `Myanmar`.
    'myanmar': 'Burmese',
    # the two Kurdish varieties, when not written in brackets, map to the one reported name
    'sorani': 'Kurdish', 'kurmanji': 'Kurdish',
}

# English is in neither COVERED nor AUX_ISO (the detector never names it). It is resolved here so
# switcher English entries do not count as unresolved, then dropped from the answer.
SWITCHER_ENGLISH = 'English'

# What a switcher calls English when written in another language (`Inglés`, `英語`, `영어`).
# English returned by a control labeled English is the control working, not a dead control.
# A wrong entry only loses one dead-control record; a missing one gives a wrong classification.
# `test_switcher` asserts no token here resolves to another language.
ENGLISH_EXONYM = (
    'english', 'en', 'inglés', 'ingles', 'inglês', 'inglese', 'anglais', 'englisch', 'angielski',
    'anglisht', 'angol', 'engleză', 'engleza', 'ingilizce', 'anglų', 'anglu', 'angļu', 'anglu val',
    'anglè', 'angle', 'ingiriisi', 'af-ingiriisi', 'kiingereza', 'bahasa inggris', 'inggris',
    'îngilîzî', 'ingilizi', 'lus askiv', 'askiv', 'tiếng anh', 'tieng anh',
    '英語', '英语', '영어', 'английский', 'англійська', 'английски', 'እንግሊዝኛ', 'អង់គ្លេស',
    'अंग्रेजी', 'अङ्ग्रेजी', 'अंग्रेज़ी', 'ইংরেজি', 'ภาษาอังกฤษ', 'อังกฤษ', 'انگلیسی', 'الإنجليزية',
    'الانجليزية', 'إنجليزي', 'انګلیسي', 'אנגלית', 'အင်္ဂလိပ်',
)


def _switcher_vocabulary():
    """Every token a switcher can write, mapped to the name this package reads the language under.

    Returns `(LANG_CODE, LANG_TOKEN)`: codes only, and codes plus English names and autonyms. The
    split is what rejects a country dropdown (`am` is Amharic, `Armenia` is nothing). Built only on
    the package's own vocabulary (COVERED, AUX_ISO, SWITCHER_ISO); unresolved tokens are counted.
    """
    code = {'en': SWITCHER_ENGLISH}
    token = {SWITCHER_ENGLISH.lower(): SWITCHER_ENGLISH}
    for name in COVERED:
        token[_nfc(name.lower())] = name
    for src in (AUX_ISO, SWITCHER_ISO):
        for c, name in src.items():
            code[c] = name
            token[c] = name
            token[_nfc(name.lower())] = name
    for tok, name in SWITCHER_AUTONYM.items():
        token[_nfc(tok)] = name
    for tok, name in SWITCHER_ALIAS.items():
        token[_nfc(tok)] = name
        token[_nfc(name.lower())] = name
    for tok in ENGLISH_EXONYM:
        token[_nfc(tok)] = SWITCHER_ENGLISH
    return code, token


LANG_CODE, LANG_TOKEN = _switcher_vocabulary()


# Place words that contain a language name (`French Guiana`, `Russian Federation`). A country list
# would read as language controls, each clicked one recorded dead.
# Word boundaries already stop `Somalia`/`somali`; this short list, read off the ISO country list,
# covers the multi-word names that survive a boundary.
CLICK_EXCLUDE = ('guiana', 'polynesia', 'federation', 'republic', 'islands', 'territories')
CLICK_EXCLUDE_RX = re.compile(r'\b(?:%s)\b' % '|'.join(CLICK_EXCLUDE), re.I)


def _latin_only(t):
    """Whether every letter in this token is a Latin letter, so a word boundary means what it says.

    Accented Latin letters count as Latin (`\\b` works on `español` as on `espanol`); `\\b` never
    matches between two Han characters, which is why non-Latin tokens are left unanchored.
    """
    saw = False
    for ch in t:
        if ch.isalpha():
            saw = True
            if 'LATIN' not in unicodedata.name(ch, ''):
                return False
    return saw


def _click_vocabulary():
    """Every language name a control can be clicked on, drawn from the switcher vocabulary.

    A label this package can name a language for is a label it will click. Codes are
    excluded: a two-letter code in a substring test matches most English. Latin tokens are anchored
    with `\\b` so `odia` misses `Cambodia` and `somali` misses `Somalia`; non-Latin tokens are not,
    because `\\b` between Han characters never matches and `中文版` must still match.
    """
    toks = set()
    for tok in SWITCHER_AUTONYM:
        toks.add(tok)
    for tok in SWITCHER_ALIAS:
        toks.add(tok)
    for name in COVERED:
        toks.add(name.lower())
    for src in (AUX_ISO, SWITCHER_ISO):
        for _code, name in src.items():
            toks.add(name.lower())
    # The length minimum applies to LATIN tokens only, so `中文` and `简体` are kept. English is
    # not a click candidate: it can never yield evidence, and each click would spend a slot of
    # `limit`.
    toks = {_nfc(t) for t in toks
            if not CLICK_EXCLUDE_RX.search(t)
            and _nfc(t) != SWITCHER_ENGLISH.lower()
            and _nfc(t) not in {_nfc(x) for x in ENGLISH_EXONYM}}
    latin = sorted((t for t in toks if _latin_only(t) and len(t) >= 3),
                   key=lambda s: (-len(s), s))
    other = sorted((t for t in toks - set(latin)), key=lambda s: (-len(s), s))
    return '|'.join([r'\b%s\b' % re.escape(t) for t in latin] + [re.escape(t) for t in other])


LANGNAME = _click_vocabulary()
LANGLABEL = re.compile(r'^(?=[\s\S]{0,%d}$)[\s\S]*?(?:%s)' % (LANGLABEL_MAX, LANGNAME), re.I)
_LANGNAME_RX = re.compile(LANGNAME, re.I)
# The words a switcher puts beside a language name. Anything else beside it makes the label a
# heading or a link ABOUT the language, not a control that offers it.
LANGLABEL_FILLER = frozenset((
    'en', 'in', 'em', 'auf', 'na', 'po', 'the', 'to', 'for', 'para', 'pour', 'version', 'versión',
    'versao', 'versão', 'language', 'languages', 'idioma', 'langue', 'sprache', 'translate',
    'traducir', 'site', 'page', 'página', 'pagina', 'view', 'ver', 'read', 'leer', 'select',
    'simplified', 'traditional', 'simplificado', 'tradicional',
))


def _bare_langlabel(label):
    """True when a label is a language name and switcher words only.

    Rule 16 needs a control that offers a language; labels like `The Arizona German Guide` pass
    `_langlabel` but are links about a language. A leftover in another script is allowed, so
    `中文版` still counts as a control.
    """
    rest = _LANGNAME_RX.sub(' ', _strip_cf(_nfc(label or '')))
    return not any(w.lower() not in LANGLABEL_FILLER
                   for w in re.findall(r'[A-Za-zÀ-ɏ]{2,}', rest))

# Drops a trailing parenthetical or two-letter region before lookup (`Chinese (Simplified)`,
# `English US`).
SWITCHER_TRIM = re.compile(r'\s*[\(\[][^\)\]]*[\)\]]\s*$|\s+(?:US|UK|BR|MX|CA|AU)$', re.I)

# A BCP 47 language tag shape; licenses `_lookup_language` to read the part before a hyphen as the
# language (see the Somali/Afrikaans note there).
BCP47_SHAPE = re.compile(r'^[a-z]{2,3}(?:[-_][a-z]{4})?(?:[-_](?:[a-z]{2}|[0-9]{3}))?$', re.I)

# The attributes a switcher writes its language into: `hreflang` plus the known widget families'
# equivalents (GTranslate `data-gt-lang`; one Google skin writes the NAME into `data-lang`).
SWITCHER_ATTRS = ('data-gt-lang', 'hreflang', 'data-lang', 'data-wg-lang', 'data-language', 'lang')

# A <select> that IS the switcher says so in its class (`goog-te-combo` and vendor equivalents),
# which separates it from a provider-language facet beside it.
SWITCHER_SELECT_RX = re.compile(
    r'goog-te-combo|gtranslate|gt_selector|weglot|conveythis|linguise|transposh|'
    r'lang(?:uage)?[-_]?(?:switch|select|picker|chooser)|(?:switch|select|picker)[-_]?lang', re.I)

# Resolved languages that make a list a switcher; one Español link is a route `_routes` collects.
SWITCHER_MIN = 2
# Share of labels that must resolve for an Unsignaled group. Not applied to vendor groups: Google
# offers ~250 languages and the package names ~80, so it would reject the Google combo.
SWITCHER_RESOLVED_SHARE = 0.5

# The prompt at the top of a switcher, not an offer; kept out of the unresolved count.
SWITCHER_PLACEHOLDER = re.compile(
    r'^(?:select|choose|pick|change|translate|powered\s+by)\b|^language[s]?$|^-+$', re.I)

_SELECT_RX = re.compile(r'<select\b([^>]*)>(.*?)</select>', re.I | re.S)
_OPTION_RX = re.compile(r'<option\b([^>]*)>(.*?)</option>', re.I | re.S)
_ANCHOR_RX = re.compile(r'<a\b([^>]*)>(.{0,300}?)</a>', re.I | re.S)
_ATTR_RX = re.compile(r'([a-zA-Z_:][-\w:.]*)\s*=\s*["\']([^"\']*)["\']')
_TAG_RX = re.compile(r'<[^>]+>')


def _attrs_of(raw):
    return {k.lower(): v for k, v in _ATTR_RX.findall(raw or '')}


def _label_of(raw):
    """The visible words of one control, with its markup and entities resolved."""
    return ' '.join(_html.unescape(_TAG_RX.sub(' ', raw or '')).split())


def _switcher_code(value, href=''):
    """The language token a switcher control holds, out of its value or its address.

    A Google combo writes `en|es`, meaning from English into Spanish, and the second half is the
    offer. A locale route has the code in the path or the query, which LOCALE_PARAM already
    knows how to read.
    """
    v = _html.unescape(value or '').strip()
    if '|' in v:
        v = v.rsplit('|', 1)[-1].strip()
    if v:
        return v
    href = _html.unescape(href or '').strip()
    if not href:
        return ''
    pm = LOCALE_PARAM.search(href)
    if pm:
        return unquote(pm.group(1)).strip()
    parts = _split(href)
    path = parts.path if parts is not None else ''
    for seg in path.strip('/').split('/'):
        if len(seg) <= 7 and seg.lower() in LANG_CODE:
            return seg
    return ''


def _switcher_groups(html):
    """The candidate switchers in a document, each a list of (label, code) and a signal flag.

    A <select> is one group, because the browser makes it one control. Every code-carrying anchor in
    the document is taken as a single further group: a page can render the same switcher in its
    header and its footer, and the resolved-share test below is what rejects a document whose only
    code-carrying anchors are ordinary links.
    """
    groups = []
    s = html or ''
    sl = s.lower()
    if '</select' in sl:
        for m in _SELECT_RX.finditer(s):
            opts = []
            if '</option' in m.group(2).lower():
                for om in _OPTION_RX.finditer(m.group(2)):
                    a = _attrs_of(om.group(1))
                    opts.append((_label_of(om.group(2)), _switcher_code(a.get('value', ''))))
            if not opts:
                continue
            # the select's own class is the signal; without one, the option values have to be codes
            signal = bool(SWITCHER_SELECT_RX.search(m.group(1) or ''))
            groups.append((opts, signal))
    anchors = []
    if '</a' in sl:
        for m in _ANCHOR_RX.finditer(s):
            a = _attrs_of(m.group(1))
            code = ''
            for attr in SWITCHER_ATTRS:
                if a.get(attr):
                    code = a[attr]
                    break
            if not code:
                continue
            anchors.append((_label_of(m.group(2)), _switcher_code(code, a.get('href', ''))))
    if anchors:
        groups.append((anchors, True))
    return groups


# Empty off-site observation, so older records and unfilled `Result`s keep the expected shape.
NO_OFF_SITE = {'alternates': 0, 'languages': []}


def switcher_languages(html):
    """The languages the page's language switcher offers, and how many labels did not resolve.

    Returns `(languages, unresolved)`; `languages` is sorted, deduped, English left out. A statement
    about the MENU, not the writing: nothing here is counted or passed to `class_for`. Platform
    declarations (`declared_languages`) are unioned in here so both pass one vocabulary and dedupe,
    and `rejudge` over a stored capture sees the same answer.
    """
    # DISTINCT entries: a page can render the same switcher in header and footer.
    names, unresolved = {}, {}
    for opts, signal in _switcher_groups(html):
        resolved, missed = {}, {}
        for label, code in opts:
            by_label = _lookup_language(LANG_TOKEN, label)
            by_code = _lookup_language(LANG_CODE, code)
            if signal:
                # known switcher: an unknown label (`Hrvatski`) can be named from its code (`hr`)
                got = by_label or by_code
            else:
                # No vendor class: label AND code must resolve. The label rejects a country
                # dropdown (`AM`, `BG`); the code rejects facet slugs like `haitian-creole`.
                got = by_label if by_code else ''
            if got:
                resolved.setdefault(got, label or code)
            elif not (label or code) or (not code and SWITCHER_PLACEHOLDER.match(label)):
                continue                # the menu's own prompt, which offers nothing
            else:
                missed.setdefault(label or code, True)
        seen = len(resolved) + len(missed)
        if not seen or len(resolved) < SWITCHER_MIN:
            continue
        if not signal and len(resolved) / seen < SWITCHER_RESOLVED_SHARE:
            continue                    # a list with no vendor class must be mostly languages
        for name in resolved:
            names.setdefault(name, True)
        for label in missed:
            unresolved.setdefault(label, True)
    # No base: roots and off-site belong to the crawl and `Result.declared_off_site`.
    d_names, d_unresolved, _d_roots, _d_off = declared_languages(html)
    for name in d_names:
        names.setdefault(name, True)
    for tok in d_unresolved:
        unresolved.setdefault(tok, True)
    return sorted(n for n in names if n != SWITCHER_ENGLISH), len(unresolved)


# ------------------------------------------------------------ evidence, authorship and the classification


@dataclass
class Evidence:
    mechanism: str
    url: str = ''
    quote: str = ''
    language: str = ''
    # Was this language also in the SERVER document (no JavaScript run)? CLIENT_SIDE_WIDGET output
    # cannot be there, so this means "not a client-side widget", never "the organization wrote it":
    # server-side translators put output there too. See `_confirm_server_html`.
    server_html: bool = False
    # Did the server document contain a CMS translation-plugin marker (CMS_RX). A fact;
    # `authorship_of` turns it into `server_plugin`.
    server_plugin: bool = False
    # The two axes, filled by the audit after the crawl; derived when unrecorded ('' and 0), so old
    # rows and hand-built evidence read as before.
    authorship: str = ''
    sufficiency: int = 0
    # The codebook rules (by number, see RULES) that decided this evidence, so a disagreement can be
    # argued about a rule.
    rules: list = field(default_factory=list)
    # Contact handle within reach of this passage; see `reach_of`. A dict so that "reaches nobody"
    # and "never looked" are distinct. No rule reads it.
    reach: dict = field(default_factory=dict)


@dataclass
class Result:
    url: str
    # The address as given, before a scheme was added or a redirect followed. `url` is where the
    # browser ended up, right to quote and wrong to join on, since a redirect moves a row off its
    # frame address. Empty on old records; readers fall back to `url`.
    requested_url: str = ''
    classification: str = 'unreachable'
    languages: list = field(default_factory=list)
    evidence: list = field(default_factory=list)
    machine_translation: str = ''
    pages_read: int = 0
    note: str = ''
    # When the reading was taken and which version of the instrument took it. This reads live
    # sites, so a stored classification describes a page at one moment, judged by one set of rules;
    # without both of these a row in a stored table cannot be compared with a row taken at another
    # time.
    audited_at: str = ''
    tool_version: str = ''
    # Which bytes of `core.py` took the reading (`build_id()`, first 12 hex digits of its sha256). A
    # version label names a release, not a build, and one label can cover two instruments. Empty on
    # old records or when the file cannot be read.
    tool_build: str = ''
    # When the judgment was made and by which build: the capture's own on a live audit, different
    # on a re-judge. `audited_at`/`tool_version` say which bytes were fetched when; `judged_*` say
    # which rules were applied when. On the record and not in `read_quality`, which describes the
    # search and is copied from the capture.
    # On a live audit the four agree; differing versions show a re-judge. Left out of the reading
    # freeze like `audited_at`, and the builds too, since a comment edit would re-record the gate.
    judged_at: str = ''
    judged_version: str = ''
    judged_build: str = ''
    # The two axes the classification is derived from, summarized over the whole site.
    # `authorship` is the strongest present over ALL the evidence, so a widget-produced language
    # still shows as client_widget; `sufficiency` is the highest rung among the evidence the
    # classification COUNTED.
    authorship: str = AUTHOR_NONE
    sufficiency: int = SUFF_NONE
    # The same two per language, {language: {'authorship': str, 'sufficiency': int}}, because one
    # summary hides a common shape: a site with authored Spanish and a widget-produced
    # Vietnamese has one of each, and `languages` only lists the ones the classification counted.
    by_language: dict = field(default_factory=dict)
    # What the language switcher lists: the menu, distinct from `languages` (the organization's own
    # writing). On a widget site it is the widget's offer, so 200-language and 4-language Google
    # installs differ. Never counted and never passed to `class_for`. `switcher_unresolved` counts
    # unnamed entries.
    switcher_languages: list = field(default_factory=list)
    switcher_unresolved: int = 0
    # What each document declared about itself, `{url: {'html', 'parts', 'dir'}}`, from
    # `page_language` on the reading's own bytes. Stored because a Result keeps no pages, so it
    # cannot be derived later; a map because declarations go wrong per page. Nothing classifies on
    # it; `undeclared_languages` is the derivation, a function so old records answer nothing.
    lang_declared: dict = field(default_factory=dict)
    # Where the declaration pointed, `{'alternates': int, 'languages': list}`: alternates on the
    # home document resolving to another site, and languages known only from them (see
    # `declared_languages`). An observation, since a second domain of the organization's own and a
    # lapsed domain's squatter look identical; `review.needs_human` sends such sites to a person.
    declared_off_site: dict = field(default_factory=lambda: dict(NO_OFF_SITE))
    # The codebook rules that decided this site's class, by number, strongest evidence included:
    # the rules on the evidence the classification counted, plus the site-level rules that fired here
    # (1 for a social profile, 2 for a parked domain, 17 for a platform mirror, 15 or 16 for a
    # widget that translates nothing, 14 for a widget that is merely present, 13 for an archive
    # page that was dropped, 11 for a plugin marker, 12 always). See RULES.
    rules: list = field(default_factory=list)
    # Steps a re-judge over a stored capture could not reproduce, by reason code (REJUDGE_LIMITS).
    # Always empty on a live audit.
    unreproducible: list = field(default_factory=list)
    # What the search was worth (pages read, what stopped the crawl, timeouts, whether it supports
    # an absence claim, escalation); see `read_quality_of`. Reported for every class, since a run
    # degraded by machine load loses accuracy with nothing else in its output saying so.
    # `capture_acceptance` is the run-level form.
    read_quality: dict = field(default_factory=dict)
    # The pages read, {url: html}, when keep_pages is asked for, so callers need not fetch again.
    pages: dict = field(default_factory=dict)
    # Caller metadata passed through untouched and never read: the population an address belongs
    # to. Class accuracy differs by sector (government `true_multilingual`; see `sector_caveat` and
    # LIMITATIONS section 1), so a stamped sector allows per-stratum correction without a join.
    sector: str = ''
    # The four criteria the class is derived from, each recorded on its own, so a
    # reader can regroup them without re-crawling: C1 access, C2 language pages (published, counted),
    # C3 passages inside English pages (recorded, not counted), C4 the translation widget's state.
    # See `criteria_for`.
    criteria: dict = field(default_factory=dict)

    def __repr__(self):
        # The auto repr prints `pages` and floods a notebook cell; this names four fields.
        # `to_dict()` remains the full record.
        langs = ', '.join(self.languages) if self.languages else '-'
        return ('Result(%r classification=%s languages=[%s] evidence=%d pages_read=%d)'
                % (self.requested_url or self.url, self.classification, langs,
                   len(self.evidence), self.pages_read))

    def to_dict(self, with_pages=False):
        d = asdict(self)
        if not with_pages:
            d.pop('pages', None)
        d['evidence'] = [asdict(e) if not isinstance(e, dict) else e for e in self.evidence]
        if not d.get('criteria'):
            # an unread site is never classified, but C1 still has an answer
            try:
                d['criteria'] = criteria_for(self)
            except Exception:
                d['criteria'] = {}
        return d


# The one stratum caveat the validation set supports: government `true_multilingual` has the lowest
# precision (the number is in LIMITATIONS section 1 only, so the two agree). A warning,
# never a reclassification.
GOVERNMENT_TM_CAVEAT = (
    'true_multilingual on a government site is the weakest cell in the validation set, its lowest '
    'precision; see LIMITATIONS section 1. Check a government true_multilingual reading by hand '
    'before counting it.')
# Government labels a caller is likely to write in free-text `sector`, beyond the `gov` substring,
# including common names for levels of government. An unrecognized sector gets no caveat (the safe side).
_GOV_SECTORS = frozenset({'government', 'gov', 'federal', 'state', 'local', 'municipal',
                          'municipality', 'city', 'cities', 'county', 'counties', 'place', 'places',
                          'town', 'township', 'village', 'borough', 'parish'})


def _is_government(sector):
    s = (sector or '').strip().lower()
    return 'gov' in s or s in _GOV_SECTORS


def sector_caveat(result):
    """A one-line warning when a reading falls in a stratum the validation set reads poorly, or ''
    when it does not. It reads `result.sector`, which a caller sets (see `audit_many`'s `sectors=`),
    and the classification, and judges nothing: the caveat points to a known weak cell so a consumer
    can check or correct per stratum. Accepts a Result or the dict `to_dict` returns."""
    if isinstance(result, dict):
        sector, classification = result.get('sector', ''), result.get('classification', '')
    else:
        sector, classification = getattr(result, 'sector', ''), getattr(result, 'classification', '')
    if _is_government(sector) and classification == 'true_multilingual':
        return GOVERNMENT_TM_CAVEAT
    return ''


def testimonial_evidence(url, html, exclude=(), page_text=None, feedless=None):
    """One row per non-English language named inside a quoted container on this page, at rung 1.

    These rows can never move a class: the mechanism is outside `OWN_MECHANISMS` (dropped by
    `counted_evidence`), the rung is SUFF_TOKEN, and authorship is `none` since a visitor's words
    are not the organization's. A language seen only here is on `by_language` at rung 0, off
    `languages`.
    """
    out = []
    for block in _testimonial_blocks(html, page_text=page_text, feedless=feedless):
        for lg in languages_in(block, exclude=exclude, script_words=True):
            # English decides nothing anywhere in this package and `Result.evidence` never receives
            # a piece of it; see `_english_evidence`.
            if lg == ENGLISH:
                continue
            out.append(Evidence(MECH_TESTIMONIAL, url, _quote(block, lg), lg,
                                authorship=AUTHOR_NONE, sufficiency=SUFF_TOKEN, rules=[]))
    return out


# Held back from a navigation's timeout for the post-navigation tail (settle wait, scroll, document,
# two text reads), which takes about 3 s plus DOM reads; six gives room.
READ_TAIL_RESERVE = 6.0
# Shortest navigation worth starting; below it the read cannot finish and spends the reserve.
READ_MIN_MS = 1500
# How far the audit's deadline is set back from the caller's cancel, so pages already read are
# judged before the cancel arrives.
AUDIT_GRACE = 5.0


# Reserve kept to judge what was read; the crawl stops queueing with this much left, so a canceled
# audit does not record a partially read site as `unreachable`, the expensive direction.
TIME_BUDGET_RESERVE = 20.0
# and the last few seconds of that reserve are not enough to start another fetch in
SERVER_HTML_RESERVE = 6.0


# `english_only` is the only class asserting an ABSENCE, worth what the search behind it was worth.
# The chance of missing non-English text falls steadily with pages read
# with no clear break, so this minimum refuses only claims based on almost nothing.
READ_ENOUGH_PAGES = 3
# Extra pages for an escalated pass, double the ordinary `max_pages + 8`; the budget counts pages
# that ANSWERED, and a site reading to its budget is not shallow, so never escalates.
ESCALATE_PAGES = 16
# Cap on new declared locale addresses an escalated pass may queue: empty pages cost fetches but no
# budget, so an uncapped tree spends the clock.
LOCALE_ESCALATE_LIMIT = ESCALATE_PAGES
# Clock needed beyond the reserve before escalating: a read costs up to 25 s plus its tail, and
# forty seconds is room for two.
ESCALATE_RESERVE = 40.0


def read_quality_of(pages_read, unread=0, budget_exhausted=False, clock_exhausted=False,
                    reads_timed_out=0, reads_failed=0, escalated=False, unread_locale_links=0,
                    lid_absent=False):
    """What the search behind a classification was worth, as a record a reader can check.

    `sufficient` answers only whether the search can support an ABSENCE claim: False when fewer than
    READ_ENOUGH_PAGES were read, the clock stopped it with addresses queued, or a read timed out. It
    is not a confidence in a found classification and never says a search was thorough.
    `unread_locale_links` counts site-declared locale addresses FOUND and not read (from
    `_note_locale_links`); recorded and escalated on, but not in `sufficient`. `budget_exhausted`
    is also excluded: a full budget is a decision, and counting it would make escalation loop
    without a stopping rule.
    """
    shallow = int(pages_read) < READ_ENOUGH_PAGES
    return {
        'pages_read': int(pages_read),
        'unread': int(unread),
        'unread_locale_links': int(unread_locale_links),
        'shallow': bool(shallow),
        'budget_exhausted': bool(budget_exhausted),
        'clock_exhausted': bool(clock_exhausted),
        'reads_timed_out': int(reads_timed_out),
        'reads_failed': int(reads_failed),
        'escalated': bool(escalated),
        'sufficient': not (shallow or clock_exhausted or int(reads_timed_out) > 0),
        # the language identifier failed to load, so this run's readings are not comparable with
        # ones taken with it
        'lid_absent': bool(lid_absent),
    }


# Evidence is a dataclass or, after JSON, a dict; every reader goes through these.
def _ev_mech(e):
    return e['mechanism'] if isinstance(e, dict) else e.mechanism


def _ev_url(e):
    return e.get('url', '') if isinstance(e, dict) else (e.url or '')


def _ev_lang(e):
    return e.get('language', '') if isinstance(e, dict) else (e.language or '')


def _ev_quote(e):
    """The words that decided this piece of evidence, whatever shape the evidence is in."""
    return e.get('quote', '') if isinstance(e, dict) else (e.quote or '')


def _ev_server(e):
    """Was this evidence also in the document the server sent, before any JavaScript ran."""
    if isinstance(e, dict):
        return bool(e.get('server_html', False))
    return bool(getattr(e, 'server_html', False))


def _ev_plugin(e):
    """Did the server document for this address contain a CMS translation-plugin marker."""
    if isinstance(e, dict):
        return bool(e.get('server_plugin', False))
    return bool(getattr(e, 'server_plugin', False))


# Older stored names of renamed fields; stored keys are permanent. `tests/test_rejudge.py` holds an
# old-shape record.
_STORED_ALIAS = {'authorship': ('provenance',)}


def _ev_recorded(e, field):
    """A value the audit wrote onto this evidence, or the unrecorded default.

    A dict row may come from an older version, so renamed fields are also read under their old
    stored names (`_STORED_ALIAS`).
    """
    if isinstance(e, dict):
        got = e.get(field)
        if got is None:
            for old in _STORED_ALIAS.get(field, ()):
                got = e.get(old)
                if got is not None:
                    break
        return got
    return getattr(e, field, None)


def authorship_of(e, widget=''):
    """Who produced the non-English text in one piece of evidence; a recorded value wins.

      `authored`       in the server response, and nothing on the server translated it.
      `server_plugin`  CMS_RX matched the server document (WPML, Polylang...); rule 11 applies.
      `client_widget`  a widget is present and the language is not in the server response. A
                       translation proxy (`translate.goog`) is here: the page is Google's output.
      `none`           no non-English text.
    """
    got = _ev_recorded(e, 'authorship')
    if got:
        return got
    lang = _ev_lang(e)
    if not lang:
        return AUTHOR_NONE
    url = _ev_url(e)
    # Google's proxy and Google run on the server (Granicus `?lang_update=`) are machine output
    # whether or not a vendor was named, and ahead of a plugin marker on the same page (rule 28).
    if TRANSLATE_PROXY.search(url) or LIVE_SERVER_URL.search(url):
        return AUTHOR_CLIENT_WIDGET
    if _ev_plugin(e):
        return AUTHOR_SERVER_PLUGIN
    if not widget:
        return AUTHOR_AUTHORED
    # A translation route is tested BEFORE server confirmation:
    # Granicus runs Google Translate ON the server at /home?lang_update=<ticks>, so at a
    # translated-variant address server text proves delivery, not authorship. Ordinary addresses
    # do not enter this branch.
    if _ev_mech(e) == 'language_control' or LOCALE_ROUTE.search(url):
        return AUTHOR_CLIENT_WIDGET
    # Only CLIENT_SIDE_WIDGET vendors rewrite in the browser; Weglot, Localize, Bablic and Smartling
    # can run as server proxies, so their server document proves nothing.
    if _ev_server(e) and widget in CLIENT_SIDE_WIDGET:
        return AUTHOR_AUTHORED
    # Under a widget, text in a language counts as the site's own only where the server sent it
    # (MEASURE.md, C2 condition 3): an OpenCities menu, once worked, keeps serving translated pages
    # at ordinary addresses.
    return (AUTHOR_AUTHORED if _ev_mech(e) in OWN_MECHANISMS and _ev_server(e)
            else AUTHOR_CLIENT_WIDGET)


def sufficiency_of(e):
    """What a reader who does not read English can do with one piece of evidence, 0 to 4.

    A recorded value wins; otherwise the mechanism answers (`translated_page` met PAGE_COVERAGE,
    `inline_text` did not). Level 1 (name, slogan, nav label) is never produced by the crawl; it
    exists so the excluded thing has a place on the scale.
    """
    got = _ev_recorded(e, 'sufficiency')
    # `if got:` and not `is not None`: a recorded 0 cannot be told from the unset default, so both
    # fall back.
    if got:
        return int(got)
    if not _ev_lang(e):
        return SUFF_NONE
    return MECH_SUFFICIENCY.get(_ev_mech(e), SUFF_TOKEN)


def counted_evidence(evidence, widget, event_set_aside=None):
    """The evidence the classification actually counts, in the order it was found.

    Counts own-mechanism evidence authored or `server_plugin` per `authorship_of`, off archive
    paths, minus event pages set aside by rule 13 (appended to `event_set_aside` when given).
    """
    # A plugin marker says a plugin is installed, not that anything was translated with it.
    def counts(e):
        return _ev_mech(e) != 'translation_plugin' or any(_ev_lang(x) for x in evidence)

    # true_multilingual has to name the language.
    out = [e for e in evidence
           if _ev_lang(e) and not ARCHIVE_PATH.search(_ev_url(e))
           and _ev_mech(e) in OWN_MECHANISMS and counts(e)
           and authorship_of(e, widget) in (AUTHOR_AUTHORED, AUTHOR_SERVER_PLUGIN)]
    # Rule 13, event half: a dated event page cannot be the only page-rung evidence of a language.
    # `event_set_aside` receives what was set aside, for reporting.
    aside = _event_page_set_aside(out)
    if event_set_aside is not None:
        event_set_aside.extend(aside)
    if aside:
        dropped = {id(e) for e in aside}
        out = [e for e in out if id(e) not in dropped]
    return out


def authorship_summary(evidence, widget, control_unnamed=False):
    """The strongest authorship present, over ALL the evidence and not only what was counted.

    Over all of it so a widget-made language is still reported (`client_widget` exists nowhere
    else). `control_unnamed` turns `none` into `unknown_widget`, only when no vendor was named; it
    is asked last, so any finding outranks it. `class_for` treats `unknown_widget` as `none`.
    """
    seen = {authorship_of(e, widget) for e in evidence}
    best = AUTHOR_NONE
    for p in AUTHORSHIP_ORDER:
        # a statement about the SITE; `authorship_of` never returns it
        if p != AUTHOR_UNKNOWN_WIDGET and p in seen:
            best = p
            break
    if best == AUTHOR_NONE and control_unnamed and not widget:
        return AUTHOR_UNKNOWN_WIDGET
    return best


def sufficiency_summary(counted, advertised_roots=0):
    """The highest rung among the counted evidence, promoted to `section` where it is one.

    A section is two or more level-3 pages in one language, or a page in hand plus two or more
    advertised roots (rule 17). Descriptive only: levels 3 and 4 fall on the same side of every cut
    in `class_for`.
    """
    best = SUFF_NONE
    pages = collections.defaultdict(set)
    for e in counted:
        s = sufficiency_of(e)
        if s > best:
            best = s
        if s >= SUFF_PAGE and _ev_lang(e):
            pages[_ev_lang(e)].add(_ev_url(e).rstrip('/').lower())
    if best >= SUFF_PAGE and (any(len(u) >= SECTION_PAGES for u in pages.values())
                              or advertised_roots >= SECTION_PAGES):
        best = SUFF_SECTION
    return best


def language_summary(evidence, widget):
    """Per language, the best authorship seen and the highest rung the classification counted.

    Authored Spanish beside widget-made Vietnamese is recorded as one
    of each.
    """
    rank = {p: i for i, p in enumerate(AUTHORSHIP_ORDER)}
    counted = counted_evidence(evidence, widget)
    out = {}
    for e in evidence:
        lg = _ev_lang(e)
        if not lg:
            continue
        p = authorship_of(e, widget)
        row = out.setdefault(lg, {'authorship': AUTHOR_NONE, 'sufficiency': SUFF_NONE})
        if rank[p] < rank[row['authorship']]:
            row['authorship'] = p
    for lg, row in out.items():
        # advertised-root promotion is site-level, so it applies to the overall figure only
        row['sufficiency'] = sufficiency_summary([e for e in counted if _ev_lang(e) == lg])
    return {lg: out[lg] for lg in sorted(out)}


def _english_evidence(url, body, cov, home):
    """One page's English finding, built exactly as the same page's Spanish finding would be.

    Never enters `Result.evidence`, so no class can move because a site is written in English.
    """
    kind = 'inline_text' if home else (
        'translated_page' if _is_page(body, cov, ENGLISH) else 'inline_text')
    rung = (SUFF_PAGE if _is_page(body, cov, ENGLISH) else SUFF_NOTICE)
    return Evidence(kind, url, _quote(body, ENGLISH), ENGLISH, sufficiency=rung,
                    rules=_evidence_rules(ENGLISH, kind, home=home))


def _report_english(r, eng_ev):
    """Put English on `languages` and in `by_language`, and nowhere else.

    Uses `language_summary` as for any language, without `advertised_roots` (locale trees belong
    to the OTHER languages). `by_language` gets a row whenever English was SEEN; `languages` lists
    it only when it passes `counted_evidence`, on the same terms as every other language. Called
    after the classification fields are set, so nothing English touches a class.
    """
    if not eng_ev:
        return
    row = language_summary(eng_ev, r.machine_translation).get(ENGLISH)
    if not row:
        return
    r.by_language[ENGLISH] = row
    counted = counted_evidence(eng_ev, r.machine_translation)
    if any(_ev_lang(e) == ENGLISH for e in counted) and ENGLISH not in r.languages:
        r.languages = sorted(list(r.languages) + [ENGLISH])


def class_for(authorship, sufficiency, widget=False, route_was_english=False,
              control_dead=False):
    """The classes, derived from the two axes. The one place this rule lives.

    ---------------------------------------------------------------------------------------
      authorship                sufficiency          widget      class
    ---------------------------------------------------------------------------------------
      authored | server_plugin  >= page (3)          either      true_multilingual
      authored | server_plugin  <  page (3)          yes         machine_translate
      authored | server_plugin  <  page (3)          no          english_only
      client_widget             any                  yes         machine_translate
      client_widget             any                  no          english_only  (cannot occur:
                                                                 client_widget names a widget)
      none                      any (0)              yes         machine_translate
      none                      any (0)              no          english_only
      any of the above with a WIDGET that is not true_multilingual, with a route the site
      advertises coming back in English and the widget having produced nothing:
                                                                english_only    (rule 15)
      the same, but with the observation being a control that was CLICKED and changed
      nothing:                                       machine_translate (rule 16, recorded in C4)
    ---------------------------------------------------------------------------------------

    Both overrides apply only with a widget: rule 16 is about a NAMED widget's control, so a dead
    control with no vendor is english_only.
    `unreachable` is decided earlier, by whether the site was read. The cut is at `notice` because
    level 1 (name, slogan, menu label) tells a non-English reader nothing, while level 2 tells them
    one actionable thing.
    """
    if authorship in (AUTHOR_AUTHORED, AUTHOR_SERVER_PLUGIN) and sufficiency >= SUFFICIENCY_COUNTS:
        return 'true_multilingual'
    if widget:
        # An advertised route returning English is client-independent, so it outranks control_dead.
        if route_was_english:
            return 'english_only'
        # A dead control (rule 16) is recorded in C4 as broken and does not move the class.
        return 'machine_translate'
    return 'english_only'


# Rule 28: the line between machine_translate and true_multilingual is HOW the second language is
# delivered to the visitor, which a crawler and a person can both see, and not whether a person
# edited a machine draft, which neither can. A translation that has its own address on the site and
# that the server sends, with no script run, is PUBLISHED. A translation that appears only after a
# widget rewrites the page in the browser is machine_translate. Google's proxy and Google run on the
# server (Granicus `?lang_update=`) are live machine translation all the same, recognized by
# address.
LIVE_SERVER_URL = re.compile(r'lang_update=|translate\.goog|_x_tr_sl=', re.I)


def _published_pages(evidence):
    """Rule 28: pages in another language, at the site's own address, that the server sent.

    Behavior only, whatever the vendor: a live widget cannot put its output in the server's
    response, and the two server-side shapes of live translation are excluded by address. The page
    exclusions are those of `counted_evidence` (archives, and event pages as the only evidence).
    """
    pages = [e for e in evidence
             if _ev_mech(e) == 'translated_page' and _ev_lang(e) and _ev_lang(e) != ENGLISH
             and _ev_server(e) and sufficiency_of(e) >= SUFF_PAGE
             and not LIVE_SERVER_URL.search(_ev_url(e)) and not TRANSLATE_PROXY.search(_ev_url(e))
             and not ARCHIVE_PATH.search(_ev_url(e))]
    aside = {id(e) for e in _event_page_set_aside(pages)}
    return [e for e in pages if id(e) not in aside]


def _published_translation(evidence, widget):
    """Rule 28: does the site publish a page in another language? (`widget` kept for callers.)"""
    return bool(_published_pages(evidence))


def classification_for(evidence, widget, route_was_english=False, advertised_roots=0,
                control_dead=False):
    """The precedence rule on its own, so a test can exercise the rule the tool actually applies.

    Rules 15, 16, 17 and 28 describe the SITE, not a piece of evidence, so they apply here: 17 and
    28 answer a class on how the translation is served, 15 and 16 override inside `class_for`. None
    moves a finding's rung.
    """
    mech, url, lang = _ev_mech, _ev_url, _ev_lang
    own = counted_evidence(evidence, widget)

    if not widget:
        # Rule 17: no vendor marker but the home page mirrored at several locale roots (/es, /fr,
        # /pt) is a platform translator. Rule 28 does not move it: with no system named, nothing
        # shows the translation is stored and editable, and the same shape is an international
        # body's national affiliates at /de, /se, /kr. Counted at the HOME page and on what the site
        # ADVERTISES, so the classification does not depend on crawl order.
        mirrors = {lang(e) for e in own
                   if mech(e) == 'translated_page' and LOCALE_ROOT.search(url(e))}
        if max(len(mirrors), advertised_roots) >= RULE17_ROOTS:
            return 'machine_translate'
    # Rules 15 and 16: a widget that translates nothing gives a visitor nothing, but it must be
    # SHOWN; a widget that produced other-language content anywhere has not been shown that.
    produced = [e for e in evidence
                if mech(e) in ('translated_page', 'language_control') and lang(e)]
    if widget and _published_translation(evidence, widget):
        return 'true_multilingual'
    return class_for(authorship_summary(evidence, widget),
                     sufficiency_summary(own, advertised_roots),
                     widget=bool(widget),
                     route_was_english=bool(route_was_english) and not produced,
                     control_dead=bool(control_dead) and not produced)


def criteria_for(r):
    """C1-C4 for one Result: what the class is derived from, each kept on its own.

    C1 `access`: 'read', or the `failure_kind` of an unread site. C2 `language_pages`: languages with
    a counted page (authored or published translation). C3 `passages`: languages found only as
    passages inside English pages, recorded and not counted. C4 `widget`: 'none', 'works' (a control
    produced a language), 'broken' (rule 16), 'route_english' (rule 15) or 'untested'.
    """
    if r.classification == 'unreachable':
        return {'access': failure_kind(r) or 'other'}
    ev = r.evidence
    widget = r.machine_translation
    pages, passages = set(), set()
    for e in counted_evidence(ev, widget):
        (pages if sufficiency_of(e) >= SUFF_PAGE else passages).add(_ev_lang(e))
    if widget:
        pages.update(_ev_lang(e) for e in _published_pages(ev))
    if 17 in set(r.rules or []):
        # mirrors with no system named: classed machine_translate, so no language page is claimed
        passages |= pages
        pages = set()
    state = 'none'
    if widget:
        produced = any(_ev_mech(e) in ('translated_page', 'language_control') and _ev_lang(e)
                       for e in ev)
        rules = set(r.rules or [])
        state = ('works' if produced else 'route_english' if 15 in rules
                 else 'broken' if 16 in rules else 'untested')
    pages.discard(ENGLISH)
    passages.discard(ENGLISH)
    return {'access': 'read', 'language_pages': sorted(pages),
            'passages': sorted(passages - pages), 'widget': state}


def classification_rules(evidence, widget, route_was_english=False, advertised_roots=0,
                  control_dead=False):
    """Which codebook rules decided this site's class, by number.

    Reads the inputs `classification_for` reads and reports only rules that FIRED. Rule 12 is always
    present (`counted_evidence` requires a named language); rule 10 whenever evidence is counted. A
    separate function so `classification_for` keeps its return value and signature for every caller.
    """
    mech, url, lang = _ev_mech, _ev_url, _ev_lang
    event_aside = []
    own = counted_evidence(evidence, widget, event_set_aside=event_aside)
    out = {12}
    for e in evidence:
        if lang(e) and ARCHIVE_PATH.search(url(e)):
            out.add(13)              # a past-event page, a newsletter or a gallery, set aside
        if mech(e) == 'translation_plugin':
            out.add(11)              # the marker gate ran: beside content the marker counted,
                                     # alone it was refused, and either answer is rule 11's
    if event_aside:
        # the event-page half of rule 13 set evidence aside
        out.add(13)
    for e in own:
        out.update(_ev_recorded(e, 'rules') or ())
    if own:
        out.add(10)
    if widget:
        out.add(14)                  # a widget is present: machine_translate or above
        produced = [e for e in evidence
                    if mech(e) in ('translated_page', 'language_control') and lang(e)]
        if _published_translation(evidence, widget):
            out.add(18)              # the server sends the translation at the site's own address
            return sorted(out)
        # class_for's precedence: overrides never reach true_multilingual; 15 outranks 16
        authored_won = (authorship_summary(evidence, widget)
                        in (AUTHOR_AUTHORED, AUTHOR_SERVER_PLUGIN)
                        and sufficiency_summary(own, advertised_roots) >= SUFFICIENCY_COUNTS)
        if not authored_won:
            if route_was_english and not produced:
                out.add(15)           # the advertised route came back in English
            elif control_dead and not produced:
                out.add(16)           # a control was worked and the page did not change
    else:
        mirrors = {lang(e) for e in own
                   if mech(e) == 'translated_page' and LOCALE_ROOT.search(url(e))}
        if max(len(mirrors), advertised_roots) >= RULE17_ROOTS:
            out.add(17)
    return sorted(out)


# Deprecated `provenance` names for the `authorship` axis, kept one release. Stored keys are read
# forever by `_STORED_ALIAS`; source names are deprecated here. No warning is raised, since a batch
# would repeat it for every site; the docstrings announce it.
PROV_AUTHORED = AUTHOR_AUTHORED
PROV_SERVER_PLUGIN = AUTHOR_SERVER_PLUGIN
PROV_CLIENT_WIDGET = AUTHOR_CLIENT_WIDGET
PROV_NONE = AUTHOR_NONE


def provenance_of(e, widget=''):
    """Deprecated name for `authorship_of`, kept for one release. The axis is `authorship`."""
    return authorship_of(e, widget)


def provenance_summary(evidence, widget):
    """Deprecated name for `authorship_summary`, kept for one release. The axis is `authorship`."""
    return authorship_summary(evidence, widget)


def _deprecated_provenance(self):
    """Deprecated name for `authorship`, kept for one release. The axis is `authorship`."""
    return self.authorship


# --------------------------------------------------------------------- addresses, routes and hosts
# The Evo CMS translate menu loads Google's element only when an option is chosen, so the front
# page has no Google string.
GLT_PLUGIN_RX = (r'google_language_translator|/plugins/google-language-translator/|'
                 r'evo_v2_translate_option|evov2translateelementinit|'
                 + GOOGLE_INSTALL_RX)
# Google named any way but its runtime; see GOOGLE_RUNTIME_ONLY_NOTE.
GOOGLE_BEYOND_RUNTIME_RX = re.compile(
    GOOGLE_ELEMENT_RX + '|' + GLT_PLUGIN_RX
    + r'|translate\.google\.|translate\.goog\b', re.I)
PRISNA_RX = r'prisna-google-website-translator|prisna-wp-translate'
LINGUISE_RX = r'/plugins/linguise/|linguise_popup_container'
EASYLING_RX = r'app\.easyling\.com/client/'
MS_WIDGET_RX = r'microsofttranslator\.com/ajax/v3/widgetv3\.ashx|id=["\']microsofttranslatorwidget'
YANDEX_WIDGET_RX = r'translate\.yandex\.net/website-widget/'
# The second Wix marker, beside the flag assets. It proves a language SELECTOR was drawn and says
# nothing about who wrote what is behind it, so it is in AMBIGUOUS_NAME and not MT_NAME.
WIX_SELECTOR_RX = r'rb_wixui\.thunderbolt\[languageselector\]'

MT_RX = re.compile(r'google_translate_element|goog-te|googletranslateelementinit|'
                   + GLT_PLUGIN_RX + r'|'
                   r'translate\.google\.com/translate_a/element|' + GOOGLE_RUNTIME_RX +
                   r'|gtranslate|weglot|conveythis|'
                   r'localizejs|bablic|(?<![a-z0-9])motionpoint|'
                   r'elfsightcdn\.com/app-releases/website-translator/|'
                   r'static\.parastorage\.com/services/linguist-flags/|'
                   r'cdn\.userway\.org/widgetapp/[^"\'\s]*/translations/|'
                   + TRANSPOSH_RX + '|' + PRISNA_RX + '|' + LINGUISE_RX + '|' + EASYLING_RX +
                   '|' + MS_WIDGET_RX + '|' + YANDEX_WIDGET_RX + '|' + WIX_SELECTOR_RX +
                   '|' + SMARTLING_RX + '|' + ONELINK_RX + '|' + RECITE_RX + '|' + GPTRANSLATE_RX + '|' + FRENGLISH_RX + r'|//[^/]*\.translate\.goog|_x_tr_sl=', re.I)
# Route widgets serve a translation at an address of their own (/es/, ?lang=es, a proxy host), so a
# route of theirs coming back in English means the widget translated nothing. The Google element,
# the Microsoft and Yandex widgets and Prisna rewrite in place and publish no address, so their /es
# guess returning English says only that there is no /es.
ROUTE_WIDGET = re.compile(r'gtranslate|weglot|conveythis|localizejs|bablic|'
                          r'(?<![a-z0-9])motionpoint|'
                          + TRANSPOSH_RX + '|' + LINGUISE_RX + '|' + EASYLING_RX +
                          '|' + SMARTLING_RX, re.I)
# The Google element's markers (goog-te, google_translate_element) exist only after its script runs;
# behind a consent gate a headless reader sees only the loader, and rule 14 says an unseen widget is
# still a widget, so the loader names it. A bare translate.google.com hyperlink is not a widget.
# GOOGLE_RUNTIME_RX names an install that is running (see that constant).
# No `doGTranslate`: under re.I `gtranslate` already matches it.
# MotionPoint is a server-side proxy whose signature is only in the translated mirror, so the vendor
# name is matched, guarded against `promotionpoint`.
MT_NAME = [('Google Translate',
            r'google_translate_element|goog-te|googletranslateelementinit|' + GLT_PLUGIN_RX + r'|'
            r'translate\.google\.com/translate_a/element|' + GOOGLE_RUNTIME_RX),
           ('GTranslate', r'gtranslate'),
           ('Weglot', r'weglot'), ('ConveyThis', r'conveythis'), ('Localize', r'localizejs'),
           ('Bablic', r'bablic'), ('Smartling', SMARTLING_RX), ('OneLink', ONELINK_RX),
           ('MotionPoint', r'(?<![a-z0-9])motionpoint'),
           ('Elfsight Website Translator', r'elfsightcdn\.com/app-releases/website-translator/'),
           ('Transposh', TRANSPOSH_RX), ('Prisna Website Translator', PRISNA_RX),
           ('Linguise', LINGUISE_RX), ('Easyling', EASYLING_RX),
           ('Microsoft Translator', MS_WIDGET_RX), ('Yandex Translate', YANDEX_WIDGET_RX),
           ('Recite Me', RECITE_RX), ('GPTranslate', GPTRANSLATE_RX),
           ('Frenglish', FRENGLISH_RX)]

_MT_NAME_HINTS = {
    'Google Translate': ('goog', 'translate', 'evo'),
    'GTranslate': ('gtranslate',),
    'Weglot': ('weglot',),
    'ConveyThis': ('conveythis',),
    'Localize': ('localizejs',),
    'Bablic': ('bablic',),
    'Smartling': ('smartling', 'sl_norewrite', 'sl_notranslate'),
    'OneLink': ('onelink', 'globallinknotx'),
    'MotionPoint': ('motionpoint',),
    'Elfsight Website Translator': ('elfsightcdn.com/app-releases/website-translator/',),
    'Transposh': ('transposh',),
    'Prisna Website Translator': ('prisna',),
    'Linguise': ('linguise',),
    'Easyling': ('app.easyling.com/client/',),
    'Microsoft Translator': ('microsofttranslator',),
    'Yandex Translate': ('translate.yandex.net/website-widget/',),
    'Recite Me': ('recite',),
    'GPTranslate': ('mod_gptranslate', 'gpt_float_switcher'),
    'Frenglish': ('frenglish',),
}
_MT_NAME_FAST = [(nm, re.compile(pat, re.I), _MT_NAME_HINTS[nm]) for nm, pat in MT_NAME]

# Machinery this package can name but must not treat as machine translation (MT_NAME means "a
# machine produced the second language"):
#   Wix Multilingual: one selector serves authored and machine translations, so naming it MT would
#   suppress an organization's own writing under rule 10. The machine case is caught by the
#   platform-mirror count (rule 17).
#   UserWay: an accessibility widget whose translation module may never have been configured.
# Both remain in MT_RX, which answers "is there any translation machinery on this page".
AMBIGUOUS_NAME = [('Wix Multilingual',
                   r'static\.parastorage\.com/services/linguist-flags/|' + WIX_SELECTOR_RX),
                  ('UserWay', r'cdn\.userway\.org/widgetapp/[^"\'\s]*/translations/')]

# What each nameable vendor's marker establishes: `machine_translate` vs `ambiguous` decides whether
# the name may be acted on; client- vs server-side decides whether the served document can decide
# authorship (CLIENT_SIDE_WIDGET).
WIDGET_KIND = {
    'Google Translate': ('machine_translate', 'client_widget'),
    'GTranslate': ('machine_translate', 'client_widget'),
    'Weglot': ('machine_translate', 'ambiguous'),
    'ConveyThis': ('machine_translate', 'client_widget'),
    'Localize': ('machine_translate', 'ambiguous'),
    'Bablic': ('machine_translate', 'ambiguous'),
    'Smartling': ('machine_translate', 'ambiguous'),
    'OneLink': ('machine_translate', 'ambiguous'),
    'MotionPoint': ('machine_translate', 'server_proxy'),
    'Elfsight Website Translator': ('machine_translate', 'client_widget'),
    # Transposh and Linguise (WordPress) translate on the host and Easyling is a proxy, so the
    # server document IS vendor output and they are left off CLIENT_SIDE_WIDGET, as MotionPoint is.
    # Prisna, Microsoft and Yandex are browser widgets but are also left off it: their server
    # documents have not been checked.
    'Transposh': ('machine_translate', 'server_plugin'),
    'Prisna Website Translator': ('machine_translate', 'client_widget'),
    'Linguise': ('machine_translate', 'server_plugin'),
    'Easyling': ('machine_translate', 'server_proxy'),
    'Microsoft Translator': ('machine_translate', 'client_widget'),
    'Yandex Translate': ('machine_translate', 'client_widget'),
    # Named off an address (MT_ADDRESS_NAME). Server-side: the payload has the CMS's own
    # `"locale":"en"` and pre-translated strings, so the server document is that CMS's output.
    'Apptegy': ('machine_translate', 'server_plugin'),
    # Renders in the browser (`translated-ltr`); off CLIENT_SIDE_WIDGET, like Prisna.
    'OpenCities Translate': ('machine_translate', 'client_widget'),
    'Recite Me': ('machine_translate', 'client_widget'),
    'GPTranslate': ('machine_translate', 'client_widget'),
    # Off CLIENT_SIDE_WIDGET, like Prisna.
    'Frenglish': ('machine_translate', 'client_widget'),
    'UserWay Translate': ('machine_translate', 'client_widget'),
    'Wix Multilingual': ('ambiguous', 'platform'),
    'UserWay': ('ambiguous', 'client_widget'),
}
# Plugins that run a second language the organization wrote; a widget cannot fake these.
# `sitepress` is the WPML plugin's real folder name. qTranslate-X/XT emits `qtranslate_lang`, never
# `qtranxf`.
CMS_RX = re.compile(r'wpml|sitepress|polylang|pll_|translatepress|trp-language|multilingualpress'
                    r'|qtranslate|wpglobus', re.I)


#
# The markers below depend on whose document it is: Google or the site's CMS names itself while
# naming the page it was handed, and ownership of that page cannot be read off the bytes alone.
# A `translate.google.com` link counts only when its target is an address this site controls
# (`_same_site`), since that link offers Google's translation of the site; a link to someone else's
# page does not. A bare element labeled Translate is not a name: it is recorded as an observation
# by `unnamed_control`; see AUTHOR_UNKNOWN_WIDGET.
#
# G1 and G2: Google's "render this page" address with the page in the query (`/translate`, or
# `/website` per Google's docs). Scheme optional, for protocol-relative
# `//translate.google.com/translate?...` links.
GOOGLE_LINK_RX = re.compile(
    r'(?:https?:)?//translate\.google\.[a-z.]{2,10}/(?:translate|website)\?([^"\'\s>]*)', re.I)
# The target from that query. The caller unescapes `&amp;u=` first; anchored to the start or `&`
# so `hl=`, `tl=` and `sl=` are not read as it.
GOOGLE_LINK_TARGET_RX = re.compile(r'(?:^|&)u=([^&"\'\s>]+)', re.I)
# The retired fragment form translate.google.com/#auto/vi/<address>, no longer honored by Google
# but still published by sites as the same offer.
GOOGLE_LINK_FRAGMENT_RX = re.compile(
    r'(?:https?:)?//translate\.google\.[a-z.]{2,10}/#[a-z-]+/[a-z-]+/([^"\'\s>]+)', re.I)
# G2: the same address with the target built in script from the address bar, tested by proximity
# because entity escaping varies by CMS and no literal pattern survives. Such a target is the
# address bar by construction, so it cannot point at a third party; the failure mode is a miss.
# Covers an ASP.NET county CMS (`translateLink`) and CivicPlus Site Tools.
CONCATENATED_TARGET_RX = re.compile(
    r'document\.location|window\.location|location\.href|\+\s*url\b|\burl\s*\+', re.I)
CONCATENATED_TARGET_WINDOW = 200
# G3: Google's proxy host `www-example-org.translate.goog`; the undashed host must be the site's
# own, since a site can contain another site's proxy address.
GOOGLE_PROXY_HOST_RX = re.compile(r'https?://([a-z0-9-]+)\.translate\.goog', re.I)
# G4: the `googtrans` cookie AND the `skiptranslate` frame class; neither alone, since sites copy
# `skiptranslate` into their stylesheets.
GOOGLE_COOKIE_RX = re.compile(r'googtrans', re.I)
GOOGLE_SKIPTRANSLATE_RX = re.compile(r'skiptranslate', re.I)
# G5: a CMS (Apptegy) declaring its translation languages in its payload; it establishes that the
# feature is installed, not a classification on the site. Three clauses: the vendor's asset host, the
# payload key, and a second declared language (refuses an English-only configuration).
APPTEGY_ASSET_RX = re.compile(r'//[^/"\'\s]*\.(?:apptegy\.net|thrillshare\.com)', re.I)
APPTEGY_PAYLOAD_RX = re.compile(r'\\?"translation\\?"\s*:\s*\{\s*\\?"languages\\?"\s*:\s*\[', re.I)
APPTEGY_SECOND_LANGUAGE_RX = re.compile(
    r'\\?"languages\\?"\s*:\s*\[\s*\{[^\]]{0,400}?\}\s*,\s*\{', re.I)
# Vendors `widget_name` reaches this way, as names. A tuple of strings, not functions: the constant
# freeze hashes module-level assignments and a function renders with its memory address.
MT_ADDRESS_NAME = ('Google Translate', 'Apptegy', 'OpenCities Translate', 'UserWay Translate')

# G6: `href="#googtrans(en|es)"` links, the element's own documented trigger, naming the offered
# language. The target must not be English.
GOOGLE_HASH_LINK_RX = re.compile(
    r'href=["\']#googtrans\(\s*[a-z-]+\s*\|\s*([a-z]{2,3}(?:-[a-z]+)?)\s*\)', re.I)
# The OpenCities (Granicus) language toolbar: one `?oc_lang=<code>` link per language, rendered in
# the browser. Nothing on the page names Google. Requires the toolbar class and a non-English link.
OPENCITIES_TOOLBAR_RX = re.compile(r'class=["\'][^"\']*\btoolbar-language\b', re.I)
OPENCITIES_BUTTON_RX = re.compile(r'class=["\'][^"\']*\btoolbar-button-language\b', re.I)
OPENCITIES_OTHER_LANGUAGE_RX = re.compile(
    r'[?&](?:amp;)?oc_lang=(?!en(?:-[a-z]+)?\b)[a-z]{2,3}\b', re.I)

# An element whose whole label is Translate. Never a name (see the block above); recorded as an
# observation. aria-label is anchored on both sides; unanchored it adds only sites a vendor already
# names.
UNNAMED_CONTROL_RX = re.compile(r'>\s*translate\s*<|aria-label=["\']\s*translate\s*["\']', re.I)


def _target_address(raw):
    """One address out of a `u=` value, in whatever shape the markup left it.

    Handles percent-encoded, entity-escaped and scheme-less values; '' for an empty value. A missing
    scheme becomes https, since a schemeless address has an empty host for `_same_site`.
    """
    raw = (raw or '').replace('&amp;', '&').replace('&#39;', "'").strip('\'"')
    if '%' in raw:
        raw = unquote(raw)
    if not raw:
        return ''
    return raw if re.match(r'^https?://', raw, re.I) else 'https://' + raw.lstrip('/')


def _undash_proxy_host(host):
    """`www-example-org.translate.goog` -> `www.example.org`, with a real hyphen kept.

    Google's proxy writes a dot as `-` and an existing hyphen as `--`, so the doubled form has to
    come out first or `www.example-site.com` and `www.example.site.com` are the same host here.
    """
    return host.replace('--', '\x00').replace('-', '.').replace('\x00', '-')


def _same_name_other_suffix(url, target):
    """The same registered name under another suffix: `example.gov` and `example.org`.

    A site moved to `.gov` keeps translation links to its old domain. Only two-label hosts with a
    name of 4+ characters are compared, and suffix or shared hosts never match.
    """
    a, b = _split(url), _split(target)
    if a is None or b is None:
        return False
    ha = _bare_host(a).lower().replace('www.', '', 1)
    hb = _bare_host(b).lower().replace('www.', '', 1)
    pa, pb = ha.split('.'), hb.split('.')
    if len(pa) != 2 or len(pb) != 2 or pa[1] == pb[1]:
        return False
    if ha in SUFFIX_HOST or hb in SUFFIX_HOST or SHARED_HOST.search(ha) or SHARED_HOST.search(hb):
        return False
    return len(pa[0]) >= 4 and pa[0] == pb[0]


# An interstitial is not the site: reading one reports english_only for a site never read. Nor is a
# social media page (the platform's) or a parked domain (a registrar's); both are unreachable.
SOCIAL_HOST = re.compile(r'^(?:www\.|m\.|web\.)?(facebook|instagram|linkedin|twitter|x|youtube|'
                         r'tiktok|threads)\.com$', re.I)
# The risky half is gated on LENGTH, which reads the same in every language: placeholder pages are
# short, real pages long; an English keyword screen would call a multilingual site behind a stale
# `403 - Forbidden` banner not-an-organization. Not used, as too often wrong: bare `404` near the
# top, bare `forbidden`, ungated `under construction`/`coming soon`; the last is used only under 200
# characters, as PARKED_SOON_RX.
# `\bparked`: without the boundary it matches `sparked by`.
PARKED_RX = re.compile(r'this domain (?:name )?(?:is|may be) for sale|buy this domain|'
                       r'domain (?:is )?parked|\bparked (?:free,? )?(?:courtesy of|by)|'
                       r'the domain .{0,40} is for sale|inquire about this domain|'
                       r'godaddy\.com/domainsearch|sedoparking|hugedomains|afternic|'
                       # P1, a registrar or builder placeholder
                       r'is coming soon this domain is managed at|'
                       r'we.re under construction\. please check back for an update soon|'
                       r'en construcci.n\. regresa pronto para ver las novedades|'
                       r'is almost here! upload your website to get started|'
                       # P2, a domain bound to no site
                       r'this domain isn.t connected to a site|domain not claimed|'
                       r'it doesn.t have an active domain connection|'
                       r'please confirm that this domain name has been bound to your website|'
                       r'this domain has been mapped to squarespace|'
                       # P3, parked and for-sale wording the lines above miss
                       # (`domain (?:is )?parked` misses `This domain is currently parked`).
                       r'this domain is (?:currently |now )?parked|'
                       r'domain is (?:currently |now )parked|'
                       r'may be for sale, click to inquire|is for sale! buy now|'
                       r'has expired and may be available at', re.I)
# P4, an expired-domain notice, under the length gate.
PARKED_EXPIRED_RX = re.compile(r'this domain (?:has |is )expired|domain is expired|'
                               r'you may need to extend your registration|'
                               r'is no longer active\. if you are looking for', re.I)
# P6, a page whose whole content is a placeholder; gated at 200 characters (see the ungated form
# above).
PARKED_SOON_RX = re.compile(r'under construction|coming soon|work in progress|'
                            r'we will be launching soon|will launch soon|launching soon', re.I)
# THE ADDRESS AFTER REDIRECTS, which the text patterns cannot answer: a domain gone to a registrar's
# marketplace forwards to that host. Sale and parking hosts only, never site builders
# (`sites.google.com`, `wixsite.com` host real organizations). GoDaddy is left to PARKED_RX's text
# test. Exact bare host and `www.` only.
PARKED_HOST = frozenset((
    'hugedomains.com', 'sedo.com', 'sedoparking.com', 'afternic.com', 'dan.com',
    'expireddomains.net', 'expiredwixdomain.com', 'parkingcrew.net', 'bodis.com',
))


def _parked_host(url):
    """Whether a final address is a registrar's sale or parking host."""
    try:
        host = _bare_host(urlsplit(url))
    except Exception:
        return False
    if host.startswith('www.'):
        host = host[4:]
    return host in PARKED_HOST


def _directory_profile(url):
    """Is this address a profile page on somebody else's directory rather than a website?"""
    try:
        p = urlsplit(url if url.startswith('http') else 'https://' + url)
    except Exception:
        return False
    # Every port, unlike `_same_site`: a directory on port 8080 is still that directory, whereas
    # for `_same_site` a nonstandard port means a different site.
    host = p.netloc.lower().split(':')[0]
    if not DIRECTORY_HOST.search(host):
        return False
    path = p.path if p.path.endswith('/') else p.path + '/'
    return bool(DIRECTORY_PATH.search(path))


def _fetch_ms(deadline, want, keep=0.0):
    """`_budget_ms` for a side fetch, never zero.

    Playwright reads timeout=0 as unbounded; 1 ms fails at once, and every side fetch treats failure
    as the lenient answer.
    """
    return max(1, _budget_ms(deadline, want, keep))


# robots.txt is read. A disallowed address is SKIPPED; only a disallowed home page ends the audit,
# as not read (unreachable), not as no access. An unfetchable or non-200 robots.txt means no
# restrictions, so a momentary 5xx cannot make a site unreadable. Five seconds, also bounded by the
# clock.
ROBOTS_TIMEOUT = 5000
# RFC 9309 section 2.5: parse at least the first 500 KiB, i.e. 512,000 bytes (not 500,000).
ROBOTS_MAX_BYTES = 512000
# One robots.txt per ORIGIN per PROCESS, so a batch does not refetch it per audit. Trade: a
# robots.txt changed mid-run is read under its first answer.
_ROBOTS_CACHE = {}
# Ceiling for long batches; dropped whole, since entries are equally old and a refetch is one fetch.
ROBOTS_CACHE_MAX = 20000
# The cache this audit uses. A batch sets the process cache here and its tasks inherit it via the
# copied context; a lone audit reads None and keeps its own.
_BATCH_ROBOTS = contextvars.ContextVar('langaccess_batch_robots', default=None)

# Entry-point reading (`entry_only=True`): home page in the browser with its
# language controls worked, plus the language routes it publishes (language-name links, hreflang,
# locale paths) one hop deep; no interior, sitemap, subdomain, guessed path or escalation. The
# rules are the same and the reach is smaller, so do not pool its results with ordinary audits.
# Context variable as `_BATCH_ROBOTS`.
_ENTRY_ONLY = contextvars.ContextVar('langaccess_entry_only', default=False)


def clear_robots_cache():
    """Forget every robots.txt this process has read. For a caller that wants a fresh answer."""
    _ROBOTS_CACHE.clear()


def _norm_origin(p):
    """A robots-cache key that keeps one origin as one: host lowercased, default port dropped.

    IPv6 literals get their brackets back; returns '' when there is no host."""
    host = (p.hostname or '').lower()
    if not host:
        return ''
    if ':' in host:
        host = '[%s]' % host
    default = 443 if p.scheme == 'https' else 80
    port = p.port
    tail = '' if (port is None or port == default) else ':%d' % port
    return '%s://%s%s' % (p.scheme, host, tail)


async def _robots_allowed(ctx, url, cache, block_private_hosts=False, dns_cache=None,
                          deadline=None):
    """May this address be fetched, according to the host's robots.txt? Cached per origin."""
    try:
        p = urlsplit(url)
        origin = _norm_origin(p)
        if not origin:
            return True
    except Exception:
        return True
    if origin not in cache:
        rp = None
        try:
            if block_private_hosts and not await _host_is_public(p.hostname or '',
                                                                 dns_cache if dns_cache is not None
                                                                 else {}):
                raise RuntimeError('host is not public')
            if len(cache) >= ROBOTS_CACHE_MAX:
                cache.clear()
            _kw = {'timeout': _fetch_ms(deadline, ROBOTS_TIMEOUT),
                   'headers': {'User-Agent': UA}}
            if block_private_hosts:
                _kw['max_redirects'] = 0     # do not follow robots off to a private host
            resp = await ctx.request.get(origin + '/robots.txt', **_kw)
            if 200 <= resp.status < 300 and not (block_private_hosts and _too_large(resp)):
                body = await resp.text()
                parsed = robotparser.RobotFileParser()
                # Truncate and parse, per RFC 9309, so Disallow lines in an oversize file still
                # apply.
                parsed.parse(body[:ROBOTS_MAX_BYTES].splitlines())
                rp = parsed
        except Exception:
            rp = None
        cache[origin] = rp
    rp = cache[origin]
    if rp is None:
        return True
    try:
        return bool(rp.can_fetch(UA, url))
    except Exception:
        return True


# Resolver codes meaning the name is unregistered; getattr since the set varies by platform.
_DNS_NO_SUCH_HOST = {getattr(socket, n) for n in ('EAI_NONAME', 'EAI_NODATA', 'WSAHOST_NOT_FOUND')
                     if hasattr(socket, n)}


# NAT64 (64:ff9b::/96) is global but embeds an IPv4 address (64:ff9b::7f00:1 is 127.0.0.1), so
# the embedded v4 must be judged on its own.
_NAT64 = ipaddress.ip_network('64:ff9b::/96')


def _address_off_public(a):
    """True when a resolved address must not be fetched. `is_global` covers private, loopback,
    link-local, carrier-NAT and reserved ranges in one test; NAT64 is the one thing it cannot see."""
    if not a.is_global:
        return True
    if a.version == 6 and a in _NAT64:
        return not ipaddress.IPv4Address(int(a) & 0xffffffff).is_global
    return False


async def _host_is_public(host, cache):
    """Is every address this host resolves to on the public internet?

    A scope suffix (fe80::1%eth0) is not part of the address and has to come off before the address
    can be parsed at all. A host that will not resolve is not public, since nothing has been shown
    about where it points.
    """
    if host in cache:
        return cache[host]
    ok = False
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, None)
        addrs = [ipaddress.ip_address(i[4][0].split('%')[0]) for i in infos]
        ok = bool(addrs) and not any(_address_off_public(a) for a in addrs)
    except Exception:
        ok = False
    cache[host] = ok
    return ok


async def _install_host_guard(ctx, cache):
    """Stop this browser context from requesting anything that is not on the public internet.

    Tests every request the browser actually makes, since the browser re-resolves names and follows
    redirects; a one-time pre-check of the address does not cover the fetch.
    """
    async def handler(route, request):
        try:
            host = urlsplit(request.url).hostname
            allow = bool(host) and await _host_is_public(host, cache)
        except Exception:
            allow = False
        try:
            if allow:
                await route.continue_()
            else:
                await route.abort()
        except Exception:
            pass
    await ctx.route('**/*', handler)


OWN_MECHANISMS = ('inline_text', 'translated_page', 'translation_plugin', 'language_control')

# Widgets that rewrite the page in the browser, so their output can never be in the server
# document; for these only, server text is text the widget did not write (see
# `_confirm_server_html`, `counted_evidence`); Google's runtime script is in no server document.
# Weglot, Localize, Bablic and Smartling are left out: each can run as a proxy that translates
# server-side. Do not add them. MotionPoint is a server-side proxy: in MT_NAME, not here.
CLIENT_SIDE_WIDGET = ('Google Translate', 'GTranslate', 'ConveyThis',
                      'Elfsight Website Translator')


# Locale codes match the full ISO 639 list: an enumerated list misses codes like /sw/, and accepting
# any short segment reads /web/ as a language.
ISO639 = (
    'aa ab ae af ak am an ar as av ay az ba be bg bh bi bm bn bo br bs ca ce ch co cr cs cu cv cy '
    'da de dv dz ee el en eo es et eu fa ff fi fj fo fr fy ga gd gl gn gu gv ha he hi ho hr ht hu '
    'hy hz ia id ie ig ii ik io is it iu ja jv ka kg ki kj kk kl km kn ko kr ks ku kv kw ky la lb '
    'lg li ln lo lt lu lv mg mh mi mk ml mn mr ms mt my na nb nd ne ng nl nn no nr nv ny oc oj om '
    'or os pa pi pl ps pt qu rm rn ro ru rw sa sc sd se sg si sk sl sm sn so sq sr ss st su sv sw '
    'ta te tg th ti tk tl tn to tr ts tt tw ty ug uk ur uz ve vi vo wa wo xh yi yo za zh zu '
    'fil hmn ceb hat zho spa fra deu rus ukr som amh khm mya nep pan urd ben tgl kor jpn vie ara'
).split()

# A widget mirrors English at a locale address (/es, es.example.org, ?lang=es, translate.goog); a
# page at an ordinary address still counts under one. The front-door form uses the same full code
# list, so codes like /se and /kr are not missed.

# the same four parameter names LOCALE_ROUTE knows, with the value in hand so a collector can tell
# a locale route to somewhere else from a locale route back to English
LOCALE_PARAM = re.compile(r'[?&](?:lang|language|locale|hl)=([^&#]+)', re.I)

# ISO639's two-letter codes, for the HOST branch only: any two letters read hosts like `ci.`,
# `ej.`, `ub.` and `pw.` as locale subdomains.
ISO639_HOST = [c for c in ISO639 if len(c) == 2]
# BCP 47 after the language: a two-letter region or four-letter script, never three (two to four
# would read `/tr-tax/` as Turkish and `/om-oss/` as Oromo).
LOCALE_SUBTAG = r'(?:-(?:[a-z]{2}|[a-z]{4}))?'
# `.us` hosts are locality addressing (`co.<county>.<state>.us`, `ci.<city>.<state>.us`), so a
# two-letter first label there is not a language. The lookahead is on the rest of the host only.
NOT_DOT_US = r'(?![^/]*\.us(?:[:/?#]|$))'

# LOCALE_ROOT takes LOCALE_ROUTE's host guards. It matters more here: rule 17 COUNTS roots, so
# `co.` / `ci.` hosts would add phantom front doors.
LOCALE_ROOT = re.compile(
    r'(?:^|//)(?:' + '|'.join(ISO639_HOST) + r')(?:-[a-z]{2,4})?\.' + NOT_DOT_US + r'[^/]+/?$|'
    r'^https?://[^/]+/(?:' + '|'.join(ISO639) + r')(?:-[a-z]{2,4})?/?$|'
    r'^https?://[^/]+/?\?(?:lang|language|locale|hl)=[a-z-]+$', re.I)

LOCALE_ROUTE = re.compile(
    r'(?:^|//)(?:' + '|'.join(ISO639_HOST) + r')(?:-[a-z]{2,4})?\.' + NOT_DOT_US + r'|'
    r'https?://[^/]+/(?:' + '|'.join(ISO639) + r')' + LOCALE_SUBTAG + r'(?:/|$)|'
    # Granicus `lang_update` holds a tick count, not a code
    # (/home?lang_update=639212242815969751). Not in LOCALE_PARAM, whose value must name a language.
    r'[?&](?:lang|language|lang_update|locale|hl)=|translate\.goog|_x_tr_sl=', re.I)


# The English tree, so an absence claim's unread-locale record skips it. LOCALE_ROUTE matches
# `en`; `_routes` already refuses `en` hreflangs. Read by
# `_note_locale_links`, `_link_score` and `_is_locale_link`.
_ENGLISH_ROUTE = re.compile(
    r'(?:^|//)en(?:-[a-z]{2,4})?\.|'
    r'https?://[^/]+/en' + LOCALE_SUBTAG + r'(?:/|$)|'
    r'[?&](?:lang|language|locale|hl)=en\b', re.I)


# Rule 13: an archive address is set aside. Past-event write-ups, newsletter archives and gallery
# captions are not service pages; plain /news/ and /blog/ are kept, as current notices live there.
# `newsletter` matches inside a segment (`/may-newsletter/`); whole-segment
# matching would un-archive many addresses.
ARCHIVE_PATH = re.compile(r'/[^/]*(?:past[-_]?events?|pastevents?|archiv|galler|photos?|newsletter)'
                          r'|/(?:category|tag)/', re.I)


def _event_page_url(url, _rx=re.compile(
        # a whole segment to its boundary: /eventos-especiales-de-salud/ is not an event address
        r'/events?(?:[/?#]|$)'
        # calendar plugin paths: The Events Calendar's /tribe-events/, /calendar/, /event-calendar/
        r'|/(?:tribe[-_]events|events?[-_]calendar|calendar)(?:[/?#]|$)'
        r'|[?&]post_type=tribe_events\b'
        # a dated post WITH a day; a month alone is an archive listing (DATED_POST stops at the
        # month)
        r'|/(?:19|20)\d{2}/(?:0[1-9]|1[0-2])/(?:0[1-9]|[12]\d|3[01])(?:[/?#]|$)', re.I)):
    """Is this address a dated event, calendar or dated-post page, on the URL alone.

    The pattern is a default argument because the constant freeze gate (tests/test_engineering.py)
    fingerprints every module-level name.
    """
    return bool(_rx.search(url))


def _event_page_set_aside(counted):
    """Codebook rule 13 extended to the dated event page: it cannot decide the reading alone.

    Per non-English language in `counted`: when every page-rung item is at an event address and no
    non-event item is at the notice rung or above, the event items are returned to be set aside (the
    address is kept on the record). Reported under rule 13's id, since the rule registry is frozen.
    """
    aside = []
    for lg in sorted({_ev_lang(e) for e in counted if _ev_lang(e)} - {ENGLISH}):
        items = [e for e in counted if _ev_lang(e) == lg]
        paged = [e for e in items if sufficiency_of(e) >= SUFF_PAGE]
        if not paged or not all(_event_page_url(_ev_url(e)) for e in paged):
            continue
        if any(sufficiency_of(e) >= SUFF_NOTICE and not _event_page_url(_ev_url(e))
               for e in items):
            continue
        aside.extend(e for e in items if _event_page_url(_ev_url(e)))
    return aside


# Hosts where an organization's site is a PATH prefix (sites.google.com/view/<org>), so a host-only
# test would read strangers' pages. Each entry is a checked platform. Platforms with
# per-organization SUBDOMAINS are excluded: there the path is content.
SHARED_HOST = re.compile(r'(sites\.google\.com|wordpress\.com|weebly\.com|wixsite\.com|blogspot\.|'
                         r'godaddysites\.com|webnode\.|jimdofree\.com|myshopify\.com|webs\.com|'
                         r'e-clubhouse\.org|memberclicks\.net|angelfire\.com)', re.I)


# Parent domains shared by many owners, so `_same_site` refuses a subdomain site claiming its
# parent (a county site would otherwise read a state portal's pages as its own). A parent is listed
# when the hosts of a large address list show at least three DISTINCT organizations at three
# DISTINCT subdomain labels; rerun that count to rebuild. At two, universities and cities with their own centers
# qualify. Also blocks a `<name>.wordpress.com` site reading WordPress.com's own pages. These are
# namespace facts (rule 5); they attribute no finding to anyone.
SUFFIX_HOST = frozenset((
    'ac.uk', 'adventistchurch.org', 'amigosinternational.org', 'arkansas.gov', 'az.gov',
    'blogspot.com', 'ca.gov', 'ca.us', 'canva.site', 'carrd.co', 'clubexpress.com', 'co.uk',
    'co.us', 'colorado.gov', 'columbia.edu', 'cuny.edu', 'enpnetwork.com', 'fl.gov', 'fl.us',
    'ga.us', 'galaxydigital.com', 'github.io', 'godaddysites.com', 'google.com', 'harvard.edu',
    'hawaii.edu', 'ia.us', 'id.gov', 'id.us', 'il.us', 'illinois.edu', 'illinois.gov', 'in.gov',
    'in.us', 'iowa.gov', 'jl.org', 'kansasgov.com', 'kiwanis.org', 'korean.net', 'ky.gov',
    'lovable.app', 'ma.us', 'mailchimpsites.com', 'md.us', 'membershiptoolkit.com', 'mi.us',
    'mn.us', 'mo.us', 'ms.gov', 'ms.us', 'mt.gov', 'mt.us', 'my.canva.site', 'naaap.org', 'nc.us',
    'nd.us', 'ne.gov', 'ne.us', 'nebraska.gov', 'nh.us', 'nj.us', 'nm.us', 'nmsu.edu',
    'nursingnetwork.com', 'ny.us', 'oh.gov', 'oh.us', 'okcounties.org', 'or.us', 'org.gt',
    'org.il', 'org.uk', 'pa.us', 'princeton.edu', 'providence.org', 'reachapp.co', 'sc.gov',
    'sd.us', 'sdcounties.org', 'site.kiwanis.org', 'sportngin.com', 'square.site',
    'squarespace.com', 'stanford.edu', 'texas.gov', 'tx.us', 'ueniweb.com', 'uiowa.edu',
    'utah.gov', 'va.us', 'vercel.app', 'virginia.gov', 'wa.us', 'weebly.com', 'wi.gov', 'wi.us',
    'wildapricot.org', 'wixsite.com', 'wordpress.com', 'wv.gov', 'yale.edu'))


def _site_root(base):
    """The front door of the site an address is on, or '' when the address is already it.

    Without it a page recorded at <host>/us/about/<name>/ never has its home page read.
    """
    m = re.match(r'^(https?://[^/]+)', base or '')
    if not m or not urlsplit(base).path.strip('/'):
        return ''
    root = m.group(1) + '/'
    return root if _same_site(base, root) else ''


# Locale mirrors at a subdomain, which TRY_PATHS never asks for. The codes US organizations actually
# mirror into; guesses, so queued behind everything the site publishes.
SUBDOMAIN_LOCALES = ['es', 'zh', 'ko', 'vi', 'ar', 'ru', 'fr', 'pt']


def _subdomain_probes(base):
    """<code>.<host>/ for the common locale codes, on a site whose own host is not already one."""
    host = urlsplit(base if base.startswith('http') else 'https://' + base).netloc.lower()
    host = host.split(':')[0]
    if host.startswith('www.'):
        host = host[4:]
    parts = host.split('.')
    if len(parts) < 2 or not all(parts) or SHARED_HOST.search(host):
        return []
    if parts[0] in SUBDOMAIN_LOCALES:
        return []                       # already on the locale mirror
    return ['https://%s.%s/' % (c, host) for c in SUBDOMAIN_LOCALES]


# Default ports, stripped before host tests against the bare-host sets, so `nebraska.gov:443`
# matches SUFFIX_HOST. Only the DEFAULT port is dropped; `:8080` is a different service and site.
DEFAULT_PORT = {'http': '80', 'https': '443'}


def _bare_host(parts):
    """The netloc of a parsed address with a default port removed, for a test against bare hosts.

    Takes the SplitResult because which port is redundant depends on the scheme; a nonstandard port
    stays, so `example.org:8080` is a different site from `example.org`.
    """
    host = (parts.netloc or '').lower()
    port = DEFAULT_PORT.get((parts.scheme or '').lower())
    if port and host.endswith(':' + port):
        host = host[:-(len(port) + 1)]
    # IDNA-encode so a Unicode host ('español.org') matches its punycode form.
    if host and any(ord(c) > 127 for c in host):
        try:
            host = host.encode('idna').decode('ascii')
        except (UnicodeError, ValueError):
            pass
    return host


_ISO639_HOST_SET = frozenset(ISO639_HOST)


def _other_unit_host(home, url):
    """Is `url` on another host under the site's domain that is not a language sibling?

    A widget found only there is that host's, not this site's: a state portal links agencies on
    their own subdomains that run Google Translate while the portal has no control (codebook rule
    5). Text on such hosts is still read; only the widget name is withheld.
    """
    a, b = _split(home), _split(url)
    if a is None or b is None:
        return False
    ha = _bare_host(a).replace('www.', '')
    hb = _bare_host(b).replace('www.', '')
    return ha != hb and hb.split('.')[0] not in _ISO639_HOST_SET


def _language_sibling(ha, hb):
    """Whether two hosts differ only in a leading language label over one parent of their own.

    `en.example.org` linking `es.example.org` is one site, so the Spanish tree is read. The parent
    must not be a host many organizations share.
    """
    la, lb = ha.split('.', 1), hb.split('.', 1)
    if len(la) < 2 or len(lb) < 2 or la[1] != lb[1] or '.' not in la[1]:
        return False
    if la[0] not in _ISO639_HOST_SET or lb[0] not in _ISO639_HOST_SET:
        return False
    return la[1] not in SUFFIX_HOST


def _same_site(base, url):
    a, b = _split(base), _split(url)
    if a is None or b is None:
        return False        # an address nothing can parse is not this site's; see `_split`
    ha = _bare_host(a).replace('www.', '')
    hb = _bare_host(b).replace('www.', '')
    if hb == ha or hb.endswith('.' + ha):
        pass                            # the site itself, or a subdomain of it
    elif ha.endswith('.' + hb):
        # the site's parent: its own, unless the parent hosts many organizations
        if hb in SUFFIX_HOST:
            return False
    elif _language_sibling(ha, hb):
        pass                            # en.example.org and es.example.org are one site
    else:
        return False
    if SHARED_HOST.search(ha):
        # on a shared host the organization's site is the path prefix, not the domain
        pa = [x for x in a.path.split('/') if x][:2]
        pb = [x for x in b.path.split('/') if x][:2]
        return pb[:len(pa)] == pa
    return True


# Ordinary interior pages. The codebook counts content within two clicks of home, often on pages
# whose URL marks no language.
PAGE_KW = re.compile(r'about|mission|service|program|who-?we|what-?we|our-?work|help|resource|'
                     r'communit|immigrant|refugee|contact|staff|team|teacher|class|school|news|'
                     r'event|project|blog|post', re.I)
# Language-access vocabulary, prioritized so a Language Services page far down a long link list is
# not cut by document-order truncation.
LANG_ACCESS_KW = re.compile(r'language|translat|interpret|multiling|\blep\b|accessib', re.I)
LANGWORD_RX = re.compile(r'\b(?:' + LANGWORD + r')\b', re.I)
# What a link is worth, highest first. The best sixteen are taken, document order as tiebreak.
LINK_SCORE_LANGNAME = 5
LINK_SCORE_LOCALE = 4
LINK_SCORE_ACCESS = 3
LINK_SCORE_NONASCII = 2
LINK_SCORE_KEYWORD = 1


def _link_score(u, label, path):
    """How likely this link is to lead to the organization's own non-English writing."""
    # &oacute; is the same letter as ó to a reader, so the caller unescapes before this is asked
    text = label + ' ' + unquote(path)
    if LANGWORD_RX.search(text) or (label and _langlabel(label)):
        return LINK_SCORE_LANGNAME
    # the English tree is a locale route too; ranked here it would fill the interior cap with /en/
    # pages ahead of a site's own /ayuda
    if LOCALE_ROUTE.search(u) and not _ENGLISH_ROUTE.search(u):
        return LINK_SCORE_LOCALE
    if LANG_ACCESS_KW.search(text):
        return LINK_SCORE_ACCESS
    if _has_non_ascii_letter(text):
        return LINK_SCORE_NONASCII
    if PAGE_KW.search(path) or PAGE_KW.search(label):
        return LINK_SCORE_KEYWORD
    return 0


# A site's own sitemap.xml finds pages at paths no keyword list holds. Costs one fetch, as a search
# engine does.
# These fetches use ctx.request, which _install_host_guard does not see, so nested sitemap
# addresses must pass _same_site and, with block_private_hosts, every host is resolved here.
# /2019/07/ is a dated post permalink; a page has no year, so this separates the two.
DATED_POST = re.compile(r'/(?:19|20)\d{2}/(?:0[1-9]|1[0-2])(?:/|$)')


async def _sitemap_pages(ctx, base, limit=40, block_private_hosts=False, dns_cache=None,
                         deadline=None):
    root = re.match(r'^(https?://[^/]+)', base)
    if not root:
        return []
    # Up to eight 15 s fetches could spend the whole budget before any page was judged; a sitemap
    # there is no time to fetch is read as no sitemap.
    if deadline is not None and _left(deadline) <= TIME_BUDGET_RESERVE:
        return []
    if dns_cache is None:
        dns_cache = {}

    async def _fetchable(u):
        if not block_private_hosts:
            return True
        try:
            host = urlsplit(u).hostname
        except Exception:
            return False
        return bool(host) and await _host_is_public(host, dns_cache)

    out, seen = [], set()
    for path in ('/sitemap.xml', '/sitemap_index.xml', '/wp-sitemap.xml'):
        try:
            if not await _fetchable(root.group(1) + path):
                continue
            _kw = {'timeout': _fetch_ms(deadline, 15000, keep=TIME_BUDGET_RESERVE)}
            if block_private_hosts:
                _kw['max_redirects'] = 0     # do not follow a sitemap off to a private host
            resp = await ctx.request.get(root.group(1) + path, **_kw)
            if not resp.ok or (block_private_hosts and _too_large(resp)):
                continue
            body = await resp.text()
        except Exception:
            continue
        # <loc> arrives XML-escaped (?id=1&amp;lang=es); unescape before use or filtering
        locs = [_html.unescape(u) for u in re.findall(r'<loc>\s*([^<\s]+)\s*</loc>', body)]
        # a sitemap index points at more sitemaps; one level down is enough
        nested = [u for u in locs if u.lower().endswith('.xml')][:5]
        groups = [[u for u in locs if not u.lower().endswith('.xml')]]
        for n in nested:
            # somebody else's host is not this site, for a sitemap exactly as for a page
            if not _same_site(base, n):
                continue
            try:
                if not await _fetchable(n):
                    continue
                _kw = {'timeout': _fetch_ms(deadline, 15000, keep=TIME_BUDGET_RESERVE)}
                if block_private_hosts:
                    _kw['max_redirects'] = 0
                rr = await ctx.request.get(n, **_kw)
                if rr.ok and not (block_private_hosts and _too_large(rr)):
                    groups.append([_html.unescape(u) for u in
                                   re.findall(r'<loc>\s*([^<\s]+)\s*</loc>', await rr.text())])
            except Exception:
                continue
        # Interleave nested files, so one file of blog posts cannot fill the limit ahead of the
        # pages.
        locs = [u for row in itertools.zip_longest(*groups) for u in row if u]
        # Dated post addresses go last: this looks for pages.
        locs = ([u for u in locs if not DATED_POST.search(u)]
                + [u for u in locs if DATED_POST.search(u)])
        for u in locs:
            if u.lower().endswith('.xml') or not u.startswith('http'):
                continue
            _sp = _split(u)               # `https://[bad]/p` must not raise out of the audit
            if _sp is None or re.search(r'\.(pdf|docx?|xlsx?|pptx?|jpe?g|png|gif|zip|mp4)$',
                                        _sp.path, re.I):
                continue
            k = u.rstrip('/').lower()
            if k in seen or not _same_site(base, u):
                continue
            seen.add(k)
            out.append(u)
            if len(out) >= limit:
                break
        if out:
            break
    return out


# Same-site links one page contributes. Site-wide nav comes first, so a smaller cap returns the same
# nav links from every page and stops the second hop. The page budget, not this number, sets how
# much is read.
INTERIOR_LIMIT = 16
# Pages read beyond `max_pages` on an ordinary pass: 10 pages a site with the default 6. Pages read
# are most of the run's time. An english_only reading on a short search still escalates and reads
# further.
PAGE_BUDGET_EXTRA = 4


def _has_non_ascii_letter(s):
    """A letter outside ASCII. A curly apostrophe or an en-dash is punctuation and does not count."""
    return any(ord(c) > 127 and unicodedata.category(c).startswith('L') for c in s)


# A single-page site moves between sections by fragments, which the href pattern drops, so it
# would get no interior pages; some render their other language only after a fragment is visited.
FRAGMENT_LIMIT = 8
FRAGMENT_SKIP = {'top', 'main', 'content', 'header', 'footer', 'nav', 'menu', 'skip',
                 'skip-to-content', 'page', 'body', '!'}


def _fragment_targets(html, base, limit=FRAGMENT_LIMIT):
    """Same-page sections, as addresses, for a site whose whole navigation is fragments."""
    out, seen = [], set()
    root = base.split('#')[0]
    for m in re.finditer(r'<a\b[^>]*href=["\']#([^"\']+)["\']', html, re.I):
        frag = m.group(1).strip()
        k = frag.lower()
        if not frag or k in FRAGMENT_SKIP or k in seen:
            continue
        seen.add(k)
        out.append(root + '#' + frag)
        if len(out) >= limit:
            break
    return out


def _interior(html, base, limit=INTERIOR_LIMIT):
    """Same-site pages a visitor would click, in the order they appear.

    Shallow links are added alongside the keyword matches, because a bilingual site often links its
    other half under a builder path and a non-English label that English PAGE_KW cannot match; a
    link labeled in a non-English language is read first. No interior links falls back to
    fragments.
    """
    cands = _interior_candidates(html, base)
    if not cands:
        return _fragment_targets(html, base)
    out, seen = [], set()
    for _score, _order, u in sorted(cands, key=lambda c: (-c[0], c[1])):
        k = u.rstrip('/').lower()
        if k in seen:
            continue
        seen.add(k)
        out.append(u)
        if len(out) >= limit:
            break
    return out


def _interior_candidates(html, base):
    """Every same-site link worth considering, as (score, position in the document, address)."""
    out, seen = [], {base.rstrip('/').lower()}
    for i, m in enumerate(re.finditer(
            r'<a\b[^<>]*href=["\'](?!mailto:|tel:|#|javascript:)([^"\']+)["\'][^<>]*>(.{0,160}?)</a>',
            html, re.I | re.S)):
        u = _join(base, _html.unescape(m.group(1))).split('#')[0]
        if not u.startswith('http'):
            continue
        if not _same_site(base, u):
            continue
        label = ' '.join(_html.unescape(re.sub(r'<[^>]+>', ' ', m.group(2))).split())
        path = urlsplit(u).path
        if re.search(r'\.(pdf|docx?|xlsx?|pptx?|zip|jpe?g|png|gif|mp4)$', path, re.I):
            continue          # a document is not the website; see the codebook
        k = u.rstrip('/').lower()
        if k in seen:
            continue
        score = _link_score(u, label, path)
        # A link whose label and path say nothing is kept only at shallow depth.
        if not score and (not path.strip('/') or len(path.strip('/').split('/')) > 3):
            continue
        seen.add(k)
        out.append((score, i, u))
    return out


def _iframes(html, base):
    """Same-site <iframe src> addresses, as pages to read.

    `_read` reads the main frame only, so content inside a same-site iframe (intake, booking, a
    services microsite) would read as an empty shell. Cross-site iframes are refused like off-site
    links, and documents are filtered as the codebook says.
    """
    out, seen = [], {base.rstrip('/').lower()}
    for m in re.finditer(r'<iframe\b[^>]*\bsrc=["\']([^"\']+)["\']', html, re.I):
        u = _join(base, _html.unescape(m.group(1))).split('#')[0]
        if not u.startswith('http') or not _same_site(base, u):
            continue
        path = urlsplit(u).path
        if re.search(r'\.(pdf|docx?|xlsx?|pptx?|zip|jpe?g|png|gif|mp4)$', path, re.I):
            continue
        k = u.rstrip('/').lower()
        if k in seen:
            continue
        seen.add(k)
        out.append(u)
    return out


def _routes(html, base, deep=False, guessed=None):
    """Locale routes to try. `guessed` is filled with the ones nothing on the page links to.

    A published route returning the English page shows the widget translates nothing; a guessed
    route in English only shows the address does not exist.
    """
    out = []
    # A link whose visible text is a language name, whatever its address
    # (ESPAÑOL -> /acerca-de-nosotros.html).
    for m in re.finditer(r'<a\b[^<>]*href=["\'](?!mailto:|tel:|#)([^"\']+)["\'][^<>]*>(.{0,200}?)</a>',
                         html, re.I | re.S):
        # &Ntilde; is the same label as Ñ to a reader, so it has to be to the matcher
        label = ' '.join(_html.unescape(re.sub(r'<[^>]+>', ' ', m.group(2))).split())
        if label and len(label) <= 24 and _langlabel(label):
            out.append(_join(base, m.group(1)))
    # hreflang alternates, attributes in either order.
    for m in re.finditer(r'<link\b[^>]*>', html, re.I):
        tag = m.group(0)
        hl = re.search(r'hreflang=["\']([a-zA-Z\-]{2,7})["\']', tag, re.I)
        hr = re.search(r'href=["\']([^"\']+)["\']', tag, re.I)
        if hl and hr and not hl.group(1).lower().startswith('en') \
                and hl.group(1).lower() != 'x-default':
            out.append(_join(base, hr.group(1)))
    for m in re.finditer(r'href=["\'](?!mailto:|tel:)([^"\']*[/_-](?:' + LANGWORD + r')(?:[/_.-][^"\']*)?)["\']',
                         html, re.I):
        out.append(_join(base, m.group(1)))
    # The site's own page about translating it (a globe icon linking /translate-<site>-website).
    # The href or title must say translate.
    for m in re.finditer(r'<a\b([^>]*)>', html, re.I):
        attrs = m.group(1)
        hr = re.search(r'href=["\']([^"\'#][^"\']*)["\']', attrs, re.I)
        if hr and (re.search(r'translat', hr.group(1), re.I)
                   or re.search(r'title=["\'][^"\']*translat', attrs, re.I)):
            out.append(_join(base, hr.group(1)))
    # the code can end the path or be inside it: /es is as much a locale route as /es/about
    for m in re.finditer(r'href=["\']([^"\']*/(?:es|zh|zh-hans|ko|vi|ar|ru|fr|ht|pt|so|am|tl|uk|hu|lv)'
                         r'(?:/[^"\']*)?)["\']', html, re.I):
        out.append(_join(base, m.group(1)))
    # A locale in the query string (/portal?language=es_MX), the Salesforce/ServiceNow shape, which
    # no rule above collects. Unescaped first, since it often arrives as &amp;lang=.
    for m in re.finditer(r'href=["\'](?!mailto:|tel:|#|javascript:)([^"\']+)["\']', html, re.I):
        href = _html.unescape(m.group(1))
        pm = LOCALE_PARAM.search(href)
        if not pm:
            continue
        val = unquote(pm.group(1)).strip().lower()
        if val and not val.startswith('en') and val != 'x-default':
            out.append(_join(base, href))
    # Fragment-stripped, as the keep-loop keys them, or /es#main fails to shield the /es guess.
    published = {u.split('#')[0].rstrip('/').lower() for u in out}
    root = re.match(r'^(https?://[^/]+)', base)
    if root:
        out += [root.group(1) + p for p in TRY_PATHS]
        if deep:
            out += [root.group(1) + p for p in DEEP_PATHS]
        # An organization audited at a subpath (example.org/affiliate/) also gets guesses under
        # that path; added only when there is one.
        bp = urlsplit(base).path.rstrip('/')
        if bp:
            out += [root.group(1) + bp + p for p in TRY_PATHS]
            if deep:
                out += [root.group(1) + bp + p for p in DEEP_PATHS]
    if guessed is not None:
        guessed.update(u.rstrip('/').lower() for u in out
                       if u.rstrip('/').lower() not in published)
    seen, keep = set(), []
    for u in out:
        u = u.split('#')[0]                 # a fragment is not a distinct page
        k = u.rstrip('/').lower()
        if not u.startswith('http') or k in seen:
            continue
        # NB a language-named document (spanish-intake.pdf) is KEPT as a route: it signals a
        # handout. When read it is recorded as a document, not judged as a page.
        # The organization's own site only, by _same_site: comparing hosts would send the guess for
        # sites.google.com/view/someorg/home to sites.google.com/es, a stranger's site.
        if not _same_site(base, u):
            continue
        seen.add(k); keep.append(u)
    return keep


def _variants(u):
    p = urlsplit(u if u.startswith('http') else 'https://' + u)
    host = p.netloc
    alt = host[4:] if host.startswith('www.') else 'www.' + host
    out = [u]
    seen = {u.rstrip('/').lower()}
    for h in (host, alt):
        for s in ('https', 'http'):
            v = urlunsplit((s, h, p.path or '/', '', ''))
            # `https://x.org` and `https://x.org/` are one address
            if v.rstrip('/').lower() not in seen:
                seen.add(v.rstrip('/').lower())
                out.append(v)
    out = out[:6]
    # Last, the site's own front door when the address on file is a page under it: an address
    # recorded at an old deep page answers 404 while the site lives. Tried only after every variant
    # of the address failed.
    root = _site_root(urlunsplit(('https', host, p.path or '/', '', '')))
    if root and root.rstrip('/').lower() not in seen:
        out.append(root)
    return out


# --------------------------------------------------------------------- reading a site in a browser


# Two ways a language control is present yet answers no click. A COLLAPSED DROPDOWN reports its
# hidden labels, and each click waits out its timeout; asking Playwright's visibility first costs
# one round trip (visible-but-covered candidates still time out).
# A hidden candidate is not dropped: its nearest visible ancestor usually opens it (GTranslate
# `display:none` boxes, a Webflow nav), so the DOM is walked, not a vendor selector. Only the click
# is taken; hover does not open these.
OPEN_CLICK_MS = 2000
OPEN_SETTLE_MS = 600

# How long a page is given to finish writing itself after navigation, and after the scroll. Named
# here so the constant-freeze test catches a change.
HOME_SETTLE_MS = 2200
SCROLL_SETTLE_MS = 900

# Poll for the document to stop growing instead of waiting the full settle times. Off: it returns
# before Google's combo has loaded and loses click evidence.
SETTLE_BY_GROWTH = False
SETTLE_POLL_MS = 250
# Seconds the Google combo is given to set its translated class once Spanish is chosen in it.
GOOGLE_COMBO_POLLS = 10
GOOGLE_COMBO_RETRY_POLLS = 4
# Wait after pressing the control that opens Google's menu, for the menu or combo to be built.
GOOGLE_OPEN_SETTLE_MS = 1500
# Rule 2: sitemap.xml is not a route a visitor takes. A switch, so a study that wants the more
# lenient reach can turn it on.
READ_SITEMAP = False
# An HTML site map, an A-Z index or a search page lists the whole site, so a page two clicks away
# through it is no nearer a visitor than one in sitemap.xml: not read as a hop (rule 2).
INDEX_PAGE_RX = re.compile(
    r'/(?:site-?map|sitemap\.aspx|a-?z(?:-index)?|az-index|search)(?:[/?#.]|$)|[?&](?:s|q|searchphrase)=',
    re.I)
# Seconds a mounted Google element is given to build its combo before the combo step gives up.
GOOGLE_COMBO_WAIT = 6
# How often both combo waits look again. It does not change the caps above; it only ends a wait
# sooner once the combo or the translation is there.
COMBO_POLL_MS = 250
# The codes a language control may be labeled with alone, and the names they stand for.
CODE_LABEL_NAMES = {'es': 'Español', 'zh': 'Chinese', 'vi': 'Vietnamese', 'ko': 'Korean', 'fr': 'French',
                    'ar': 'Arabic', 'ru': 'Russian', 'tl': 'Tagalog', 'ht': 'Haitian Creole',
                    'so': 'Somali', 'pt': 'Portuguese', 'hmn': 'Hmong'}
CODE_LABEL_RX = re.compile(r'^(?:' + '|'.join(CODE_LABEL_NAMES) + r')$', re.I)
# How long a control that changed nothing is watched again for a navigation it started late.
LATE_NAVIGATION_MS = 4000
# How many <option> elements are read beyond the 400-element window, across every select on a page.
SELECT_OPTION_SCAN = 600
# A button that submits a language select, read in the select's container. A municipal template
# pairs `<select id="google_translate_languages">` with a Translate button, and choosing an option
# alone changes nothing.
SELECT_SUBMIT_JS = r'''sel => {
  const box = sel.closest('form') || sel.parentElement && sel.parentElement.parentElement || sel.parentElement;
  if (!box) return null;
  const re = /^\s*(translate( (this )?(website|site|page))?|go|submit|ok|apply|change|traducir)\s*$/i;
  return [...box.querySelectorAll('button,input[type=submit],input[type=button],a[role=button]')]
    .find(b => re.test(b.innerText || b.value || b.getAttribute('aria-label') || '')) || null;
}'''
MENU_TOGGLE_RX = re.compile(r'^(?:translate|translation|translations|language|languages|'
                            r'select (?:a )?language|choose (?:a )?language|idioma|idiomas)$', re.I)
OPENER_TOGGLE_SEL = ('[aria-haspopup="true"],[aria-haspopup="menu"],[aria-haspopup="listbox"],'
                     '[aria-expanded="false"],[data-bs-toggle="dropdown"],[data-toggle="dropdown"]')
_OPENER_JS = '''el => {
  const shown = n => {
    const r = n.getBoundingClientRect();
    return !!(r.width || r.height) && getComputedStyle(n).visibility !== 'hidden';
  };
  let p = el.parentElement;
  while (p && p.tagName !== 'BODY' && p.tagName !== 'HTML') {
    if (shown(p)) {
      if (p.dataset.laNoOpen) return null;
      const t = [...p.querySelectorAll(TOGGLE_SEL)].find(n => shown(n) && !n.contains(el));
      return t || p;
    }
    p = p.parentElement;
  }
  return null;
}'''.replace('TOGGLE_SEL', repr(OPENER_TOGGLE_SEL))
# WHAT IS CLICKED TO OPEN A COLLAPSED MENU: the toggle the menu declares, else the nearest shown
# container. A center click on a wide container misses a small toggle such as a
# `data-bs-toggle="dropdown"` button.
# An opener that failed is flagged and skipped for the rest of the call. Only failures are flagged:
# a working opener is needed again after navigation back closes the dropdown, while a failed one
# would cost two seconds per hidden candidate.
_NO_OPEN_JS = 'n => { n.dataset.laNoOpen = "1"; }'
# A <select> is ONE control however many options it lists; without this flag a Google combo with
# hundreds of options would spend the whole budget of eight.
_SELECT_USED_JS = 'n => { const u = !!n.dataset.laPicked; n.dataset.laPicked = "1"; return u; }'
# The widget's own furniture, hidden rather than removed, and put back afterwards.
# `_strip_widget` removes nodes, which detaches every later candidate's handle (`Element is not
# attached`). A hidden subtree is not laid out, so
# `inner_text` reads as if it were removed. `_read` still removes; this is click-loop only.
_WIDGET_HIDE_JS = '''sel => document.querySelectorAll(sel).forEach(n => {
  if (n.dataset.laWidgetHidden !== undefined) return;
  n.dataset.laWidgetHidden = n.style.display || '';
  n.style.display = 'none';
})'''
_WIDGET_SHOW_JS = '''sel => document.querySelectorAll(sel).forEach(n => {
  if (n.dataset.laWidgetHidden === undefined) return;
  n.style.display = n.dataset.laWidgetHidden;
  delete n.dataset.laWidgetHidden;
})'''


async def _hide_widget(page):
    """Take the translation widget's furniture out of the page's TEXT, reversibly."""
    try:
        await page.evaluate(_WIDGET_HIDE_JS, WIDGET_SEL)
    except Exception:
        pass


async def _show_widget(page):
    """Put back what `_hide_widget` hid, so the next control in it is still there to click."""
    try:
        await page.evaluate(_WIDGET_SHOW_JS, WIDGET_SEL)
    except Exception:
        pass


# The same hide/show pair for embedded social feeds, with its own key so a node inside both a
# widget and a feed is restored by whichever hid it. Touches the TEXT only, never the candidates.
_FEED_HIDE_JS = _WIDGET_HIDE_JS.replace('laWidgetHidden', 'laFeedHidden')
_FEED_SHOW_JS = _WIDGET_SHOW_JS.replace('laWidgetHidden', 'laFeedHidden')


async def _hide_feed(page):
    """Take the embedded social feeds out of the page's TEXT, reversibly."""
    try:
        await page.evaluate(_FEED_HIDE_JS, FEED_SEL)
    except Exception:
        pass


async def _show_feed(page):
    """Put back what `_hide_feed` hid."""
    try:
        await page.evaluate(_FEED_SHOW_JS, FEED_SEL)
    except Exception:
        pass


async def _click_can_land(el):
    """Whether this element can take a click (else its 3 s timeout runs); True when unknown."""
    try:
        return bool(await el.is_visible()) and (await el.bounding_box()) is not None
    except Exception:
        return True

# Counts this candidate against its parent <select>; -1 outside a select. The count lives on the
# node, so it survives the loop's round trips and resets with the document.
_SELECT_TALLY_JS = '''n => {
  const s = n.closest('select');
  if (!s) return -1;
  s.dataset.laCandidates = String((+(s.dataset.laCandidates || 0)) + 1);
  return +s.dataset.laCandidates;
}'''


async def _select_share(el):
    """How many candidates this element's <select> has contributed, counting this one."""
    try:
        return int(await el.evaluate(_SELECT_TALLY_JS))
    except Exception:
        return -1


async def _leads_elsewhere(el):
    """Whether this candidate is an ordinary link to another document, which the crawl follows."""
    try:
        href = (await el.get_attribute('href') or '').strip()
    except Exception:
        return False
    return bool(href) and not href.startswith('#') and not href.lower().startswith('javascript:')


async def _open_collapsed(page, el):
    """Open the control a hidden candidate is inside. True when the candidate can be clicked after."""
    if await _leads_elsewhere(el):
        return False
    try:
        opener = (await el.evaluate_handle(_OPENER_JS)).as_element()
    except Exception:
        return False
    if opener is None:
        return False
    try:
        await opener.click(timeout=OPEN_CLICK_MS)
        await page.wait_for_timeout(OPEN_SETTLE_MS)
    except Exception:
        try:
            await opener.evaluate(_NO_OPEN_JS)
        except Exception:
            pass
        return False
    if await _click_can_land(el):
        return True
    try:
        await opener.evaluate(_NO_OPEN_JS)
    except Exception:
        pass
    return False


async def _tag_of(el):
    try:
        return (await el.evaluate('n => n.tagName') or '').lower()
    except Exception:
        return ''


# `_click_language_controls` reads every candidate's text and accessible name in one call.
_LABELS_JS = '''els => els.map(n => { try {
    const i = n.querySelector('img');
    return [n.innerText, n.getAttribute('aria-label'), n.getAttribute('title'),
            i && i.getAttribute('alt')];
} catch (e) { return null; } })'''


async def _accessible_label(el):
    """The control's accessible name (aria-label, title, img alt) when its visible text is empty.

    Returns '' when nothing is there, so the caller's length and language-name gates decide.
    """
    for how in ('n => n.getAttribute("aria-label")',
                'n => n.getAttribute("title")',
                'n => { const i = n.querySelector("img"); return i && i.getAttribute("alt"); }'):
        try:
            v = await el.evaluate(how)
        except Exception:
            continue
        v = (v or '').strip()
        if v:
            return v
    return ''


async def _select_drive(el, tag):
    """The <select> to drive and the value to drive it to.

    A select is driven with `select_option`, not clicked. The option scan is an exact vocabulary
    lookup (`Somalia` is not `Somali`), because a country dropdown that changes nothing would be
    recorded and fire rule 16. An <option> candidate decides the value; a <select> takes its first
    non-English language option. The value must differ from the current selection.
    """
    try:
        sel = el if tag == 'select' else (
            await el.evaluate_handle('n => n.closest("select")')).as_element()
        if sel is None:
            return None, None
        current = await sel.input_value()
        if tag == 'option':
            value = await el.get_attribute('value')
        else:
            opts = await sel.eval_on_selector_all(
                'option', 'os => os.map(o => [(o.textContent || "").trim(), o.value])')
            value = next((v for t, v in opts
                          if len(t) <= LANGLABEL_MAX and _lookup_language(LANG_TOKEN, t)
                          and _lookup_language(LANG_TOKEN, t) != SWITCHER_ENGLISH
                          and v != current), None)
    except Exception:
        return None, None
    if not value or value == current:
        return None, None
    return sel, value


async def _choose_by_keyboard(page, control, value):
    """Choose `value` in a <select> the way a person does: focus it and type the option's label.

    Keyboard input is trusted, where `select_option` and a dispatched change event are not, and a
    closed select changes its value and fires change on type-ahead. Returns whether it was tried.
    """
    try:
        # Put the select back on its first option without an event, so typing the label is a
        # change the widget hears.
        label = await control.evaluate(
            "(s, v) => { const o = [...s.options].find(o => o.value === v);"
            " if (o && s.value === v) { s.selectedIndex = 0; }"
            " return o ? o.textContent.trim() : ''; }", value)
        if not label:
            return False
        await control.scroll_into_view_if_needed(timeout=2000)
        await control.focus()
        await page.keyboard.type(label[:12], delay=40)
        await page.keyboard.press('Enter')
        return True
    except Exception:
        return False


# The control a visitor presses to reach Google's language menu: the element's own gadget, or a
# site's button or link named for translation.
_GOOGLE_OPENER_JS = r"""() => {
  const vis = e => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
    return r.width > 2 && r.height > 2 && s.visibility !== 'hidden' && s.display !== 'none'
           && r.bottom > 0 && r.right > 0; };
  const named = /^\s*(translate|translate (this )?(page|site|website)|select language|language|languages)\s*[▼▾⌄]?\s*$/i;
  const pick = [...document.querySelectorAll('.goog-te-gadget-simple, .goog-te-gadget a')].find(vis)
    || [...document.querySelectorAll('a,button,[role=button],summary')].find(
         e => vis(e) && named.test(e.innerText || e.getAttribute('aria-label') || e.title || ''));
  if (!pick) return false;
  pick.setAttribute('data-langaccess-opener', '1');
  return true;
}"""
_GOOGLE_MENU_SPANISH = re.compile(r'^\s*(Spanish|Español|Espanol)\s*$', re.I)
# Spanish is often past the menu's visible edge; a visitor then picks a language they can see.
# Tried in this order.
_GOOGLE_MENU_LANGS = [_GOOGLE_MENU_SPANISH] + [re.compile(r'^\s*%s\s*$' % n, re.I) for n in (
    'French', r'Chinese \(Simplified\)', 'Vietnamese', 'Korean', 'Arabic', 'Russian', 'Portuguese',
    'German', 'Haitian Creole', 'Tagalog', 'Italian', 'Japanese', 'Afrikaans', 'Albanian')]


async def _open_google_menu(page, before, deadline=None):
    """Press the control that opens Google's menu and choose Spanish in it.

    Returns None when nothing could be pressed or opened; the translated text when a language was
    chosen and the page changed; False when it was chosen and the page did not change.
    """
    try:
        if not await page.evaluate(_GOOGLE_OPENER_JS):
            return None
    except Exception:
        return None
    try:
        # a locator click scrolls the control into view and presses it with the mouse
        await page.locator('[data-langaccess-opener]').first.click(timeout=3000)
        await page.wait_for_timeout(GOOGLE_OPEN_SETTLE_MS)
        if await page.evaluate("() => !!document.querySelector('select.goog-te-combo')"):
            return None                 # the combo is there now: the combo path takes it
    except Exception:
        return None
    chosen = False
    for rx in _GOOGLE_MENU_LANGS:
        for frame in page.frames:
            try:
                item = frame.get_by_text(rx).first
                if await item.count() and await item.is_visible():
                    await item.click(timeout=1500)
                    chosen = True
                    break
            except Exception:
                continue            # outside the menu's visible area: try the next language
        if chosen:
            break
    if not chosen:
        return None
    for _ in range(GOOGLE_COMBO_POLLS * 1000 // COMBO_POLL_MS):
        if deadline is not None and _left(deadline) <= TIME_BUDGET_RESERVE:
            return False
        await page.wait_for_timeout(COMBO_POLL_MS)
        try:
            after = ' '.join((await page.inner_text('body')).split())
        except Exception:
            continue
        if _new_language(after, before):
            return after or True
    return False


async def _drive_google_combo(page, deadline=None):
    """Choose Spanish in the Google element's own combo; True when the page then reads as Spanish.

    The `translated-ltr` mark alone is not enough (it can appear with nothing replaced), so the text
    must also gain a non-English language.
    """
    try:
        before = ' '.join((await page.inner_text('body')).split())
    except Exception:
        return False
    # the combo is built once Google's script loads; wait while the mount is there and it is not
    for _ in range(GOOGLE_COMBO_WAIT * 1000 // COMBO_POLL_MS):
        try:
            state = await page.evaluate(
                "() => document.querySelector('select.goog-te-combo') ? 'combo' : "
                "(document.querySelector('#google_translate_element, .goog-te-gadget') ? 'mount' : '')")
        except Exception:
            return False
        if state != 'mount':
            break                       # a test double answering anything else has no element
        await page.wait_for_timeout(COMBO_POLL_MS)
    # No combo: the menu is behind a control a visitor presses first ("Translate" button, Google's
    # "Select Language" gadget). Press it once; either the combo appears or the menu opens.
    try:
        has_combo = await page.evaluate("() => !!document.querySelector('select.goog-te-combo')")
    except Exception:
        return False
    if not has_combo:
        opened = await _open_google_menu(page, before, deadline)
        if opened is not None:
            return opened
    try:
        ok = await page.evaluate("""() => { const c = document.querySelector('select.goog-te-combo');
            if (!c || ![...c.options].some(o => o.value === 'es')) return false;
            c.value = 'es'; c.dispatchEvent(new Event('change')); return true; }""")
    except Exception:
        return False
    if ok is not True:
        return False
    # Two tries: the scripted change first, then the same choice from the keyboard, since the
    # element can ignore an untrusted event and some installs act only on the second choice.
    for attempt in range(2):
        if attempt:
            combo = await page.query_selector('select.goog-te-combo')
            if combo is None or not await _choose_by_keyboard(page, combo, 'es'):
                return False
        # the keyboard retry gets a shorter look: it is paid only by combos that did nothing
        polls = GOOGLE_COMBO_POLLS if not attempt else GOOGLE_COMBO_RETRY_POLLS
        for _ in range(polls * 1000 // COMBO_POLL_MS):
            if deadline is not None and _left(deadline) <= TIME_BUDGET_RESERVE:
                return False
            await page.wait_for_timeout(COMBO_POLL_MS)
            if await _google_translated(page):
                try:
                    after = ' '.join((await page.inner_text('body')).split())
                except Exception:
                    continue
                if _new_language(after, before):
                    return after or True
    return False


async def _rendered(el):
    """Whether an element is laid out with a size and is not hidden."""
    try:
        return (await el.evaluate(
            "e => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);"
            " return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; }")) is True
    except Exception:
        return False


# A hidden anchor with a real href is still a route and is clicked through the DOM (e.g. a language
# link behind a hamburger menu). A hidden button or bare element has no route and is not clicked.
_HIDDEN_LINK_JS = ("e => e.tagName === 'A' && !!e.getAttribute('href')"
                   " && !/^\\s*(#|javascript:|mailto:|tel:)/i.test(e.getAttribute('href'))")


# GTranslate's dropdown loads Google's library only on `pointerenter`/`focusin`, which
# `select_option` never fires. Controls are hovered and focused first, and where GTranslate is on
# the page without the Google combo, the combo is awaited up to GT_LAZY_MS.
GT_LAZY_MS = 8000
LAZY_GT_SEL = '.gt_selector, .gtranslate_wrapper, .glink, [class*="gt_switcher"], [class*="gt_float"]'


async def _wake_control(page, control, deadline=None):
    """Point at and focus a control before it is worked, and let a lazy translator load."""
    try:
        await control.hover(timeout=1500, force=True)
    except Exception:
        pass
    try:
        await control.focus()
    except Exception:
        pass
    try:
        if (await page.query_selector(LAZY_GT_SEL) is not None
                and await page.query_selector('.goog-te-combo') is None):
            await page.wait_for_function(
                "() => !!document.querySelector('.goog-te-combo')",
                timeout=_fetch_ms(deadline, GT_LAZY_MS, keep=TIME_BUDGET_RESERVE))
    except Exception:
        pass


async def _is_link(el):
    """Whether an element is an anchor with an address a click would follow."""
    try:
        return (await el.evaluate(_HIDDEN_LINK_JS)) is True
    except Exception:
        return False


async def _google_element_on(page):
    """Whether the Google element is mounted on this page, the only case its mark can arrive late."""
    try:
        return (await page.evaluate(
            "() => !!document.querySelector('.goog-te-combo, .goog-te-gadget, #google_translate_element')")) is True
    except Exception:
        return False


async def _google_translated(page):
    """Whether the Google element has set its translated class on this page."""
    try:
        return (await page.evaluate(
            "() => /\\btranslated-(ltr|rtl)\\b/.test(document.documentElement.className || '')")) is True
    except Exception:
        return False


async def _click_language_controls(page, home_text, base, limit=8, exclude=(), deadline=None,
                                   outcome=None):
    """Work anything whose label is a language name and report what the page says afterwards.

    Returns (produced, dead, stuck): controls that produced a language as (language, url, label,
    quote), controls worked that changed nothing as (label, url), the observation rule 16 uses, and
    the stuck list. `outcome`, if a dict, gets `cut_short` (the clock ended the scan with candidates
    unworked); a dict rather than a fourth return value because callers depend on the arity.

    Controls are taken only while the audit clock allows. `limit` counts controls WORKED, not
    candidates seen. Candidates are ranked before any is worked, since vendor menus are
    alphabetical (see MENU_SIZE). After one working control the navigation back detaches the
    remaining handles; they are not re-queried.
    """
    out, dead, stuck = [], [], []

    def _cut():
        """Record that the clock, and not the page, ended the scan."""
        if outcome is not None:
            outcome['cut_short'] = True

    if deadline is not None and _left(deadline) <= TIME_BUDGET_RESERVE:
        _cut()
        return out, dead, stuck   # before the DOM query, itself not free on a large page
    # A menu built only when opened (a `Translate` button that creates its language links on
    # press): one such toggle, a button and never a link, is pressed before candidates are read.
    try:
        _menu = None
        for _t in await page.query_selector_all(
                ':is(button,[role=button]):is(%s)' % OPENER_TOGGLE_SEL):
            _lab = ' '.join(((await _t.inner_text()) or '').split())
            if MENU_TOGGLE_RX.match(_lab) and await _t.is_visible():
                _menu = _t
                break
        if _menu is not None:
            await _menu.click(timeout=OPEN_CLICK_MS)
            await page.wait_for_timeout(OPEN_SETTLE_MS)
    except Exception:
        pass
    try:
        # `select`/`option` cover switchers that are only a <select>; an unrendered <option>
        # answers `innerText` with its `textContent`, so its label is read like a link's.
        els = await page.query_selector_all('a,button,span,li,div,select,option')
    except Exception:
        return out, dead, stuck   # same arity as every other exit; the caller unpacks three

    # THE GOOGLE COMBO FIRST: set `.goog-te-combo` to Spanish and fire change; the `translated-*`
    # class plus new language text is the answer. A site menu can hide it or be beside it. A combo
    # that does nothing falls through to the loop. `outcome['google']` limits this to pages
    # containing the element.
    google = bool(outcome is not None and outcome.get('google'))
    _combo = await _drive_google_combo(page, deadline) if google else False
    if _combo:
        _record_proxy(outcome)
        # Record what the combo produced, so a working combo leaves evidence.
        if isinstance(_combo, str):
            _lg = [x for x in languages_in(_combo) if x != ENGLISH]
            if _lg:
                out.append((_lg[0], page.url, 'Google Translate menu',
                            _quote(_combo, _lg[0]) or _combo[:140]))
        return out, dead, stuck

    # PASS ONE, which works nothing: reading labels first gives the count that decides switcher vs
    # menu. <option>s past the 400-element window are added back, since an alphabetical combo can
    # put Spanish outside it.
    _late = []
    if len(els) > 400:
        try:
            _tags = await page.evaluate('els => els.map(e => e.tagName)', els)
            _late = [e for e, tg in zip(els[400:], _tags[400:]) if tg == 'OPTION'][:SELECT_OPTION_SCAN]
        except Exception:
            _late = []
    els = list(els[:400]) + _late
    # Every label in one round trip: the element's text, then its accessible name. An element the
    # batch cannot answer for is read on its own.
    try:
        _labels = await page.evaluate(_LABELS_JS, els)
        if not isinstance(_labels, list) or len(_labels) != len(els):
            _labels = None
    except Exception:
        _labels = None
    cands = []
    for _k, el in enumerate(els):
        if deadline is not None and _left(deadline) <= TIME_BUDGET_RESERVE:
            _cut()
            break
        try:
            _got = _labels[_k] if _labels is not None else None
            if isinstance(_got, list) and len(_got) == 4:
                label = (_got[0] or '').strip()
                if not label:
                    label = next((v.strip() for v in _got[1:] if (v or '').strip()), '')
            else:
                label = (await el.inner_text() or '').strip()
                if not label:
                    label = await _accessible_label(el)
        except Exception:
            continue
        if not _langlabel(label) and CODE_LABEL_RX.match(label.strip()):
            # A bare language code counts only when the control's aria-label/title says language
            # (`<button aria-label="Site language: ES">ES</button>`).
            try:
                _named = ' '.join(filter(None, [await el.get_attribute('aria-label'),
                                                await el.get_attribute('title')]))
            except Exception:
                _named = ''
            if re.search(r'\blanguage\b|\bidioma\b', _named, re.I):
                label = CODE_LABEL_NAMES[label.strip().lower()]
        if len(label) > 24 or not _langlabel(label):
            continue
        cands.append((el, label))

    # THE INNERMOST CANDIDATE IS THE CONTROL: a candidate containing another is a wrapper and
    # dropped (a click on the inner one still bubbles; a click on the wrapper can hit its padding).
    if len(cands) > 1:
        try:
            _wraps = await page.evaluate(
                'els => els.map((e, i) => els.some((o, j) => j !== i && o !== e && e.contains(o)))',
                [e for e, _lab in cands])
            # only an answer of the right shape is acted on; anything else leaves the list whole
            if (isinstance(_wraps, list) and len(_wraps) == len(cands)
                    and all(isinstance(w, bool) for w in _wraps) and not all(_wraps)):
                cands = [c for c, w in zip(cands, _wraps) if not w]
        except Exception:
            pass

    if len({lab.lower() for _e, lab in cands}) > MENU_SIZE:
        # A menu: one worked control decides it. Order: see `_menu_first`.
        cands = _menu_first(cands)[:SELECT_OPTION_CANDIDATES]

    # PASS TWO, which works them.
    tried = 0
    for el, label in cands:
        if tried >= limit:
            break
        if deadline is not None and _left(deadline) <= TIME_BUDGET_RESERVE:
            _cut()
            break
        tag = await _tag_of(el)
        # An <option> must resolve WHOLE against the switcher vocabulary: country dropdowns
        # (`Somalia`, `Russian Federation`) would otherwise change nothing and fire rule 16.
        if tag == 'option' and not _lookup_language(LANG_TOKEN, label):
            continue
        # and one select contributes at most SELECT_OPTION_CANDIDATES options (see there)
        if tag == 'option':
            share = await _select_share(el)
            if share > SELECT_OPTION_CANDIDATES:
                continue
        control, value = el, None
        if tag in ('option', 'select'):
            control, value = await _select_drive(el, tag)
            if control is None:
                continue
            try:
                # after the value, so an option already showing does not use up its select
                if await control.evaluate(_SELECT_USED_JS):
                    continue
            except Exception:
                pass
        _dom_click = False
        if not await _click_can_land(control):
            # a collapsed dropdown is opened rather than dropped
            if value is None and not await _open_collapsed(page, control) and await _rendered(control):
                # RENDERED, AND COVERED (consent banner, sticky header): clicked through the DOM,
                # as the visitor's click is once the banner is dismissed.
                _dom_click = True
            elif value is None and await _is_link(control):
                _dom_click = True       # see _HIDDEN_LINK_JS
            elif value is not None or not await _open_collapsed(page, control):
                # ABANDONED, and recorded so an unworkable switcher leaves a trace. English is not
                # recorded: it is not a route to anything this measure counts.
                if _lookup_language(LANG_TOKEN, label) != SWITCHER_ENGLISH:
                    stuck.append((label, page.url))
                continue
        tried += 1
        # A control may open a new tab or start a download and leave THIS page unchanged; that is
        # not a dead control. Catch both around the click and detach after the settle. A fake page
        # without a context or event bus leaves both unbound, which the unit tests rely on.
        _ctx = getattr(page, 'context', None)
        _popup = {'page': None}
        _downloaded = {'yes': False}

        def _catch_popup(p, _h=_popup):
            if _h['page'] is None:
                _h['page'] = p

        def _catch_download(_d, _h=_downloaded):
            _h['yes'] = True

        if _ctx is not None:
            try:
                _ctx.on('page', _catch_popup)
            except Exception:
                _ctx = None
        try:
            page.on('download', _catch_download)
            _dl_bound = True
        except Exception:
            _dl_bound = False

        def _detach():
            if _ctx is not None:
                try:
                    _ctx.remove_listener('page', _catch_popup)
                except Exception:
                    pass
            if _dl_bound:
                try:
                    page.remove_listener('download', _catch_download)
                except Exception:
                    pass

        # The finally detaches, on cancellation (a BaseException) and on `continue` too.
        try:
            try:
                await _wake_control(page, control, deadline)
                _before_url = page.url
                _was_translated = google and await _google_translated(page)
                if value is None:
                    if _dom_click:
                        await control.evaluate('e => e.click()')
                    else:
                        await control.click(timeout=3000)
                else:
                    await control.select_option(value=value, timeout=3000)
                await page.wait_for_timeout(2500)
                # A navigating control may still be loading at the settle: wait for the new
                # document.
                if page.url != _before_url:
                    try:
                        await page.wait_for_load_state(
                            'domcontentloaded',
                            timeout=_fetch_ms(deadline, 10000, keep=TIME_BUDGET_RESERVE))
                        await page.wait_for_timeout(1500)
                    except Exception:
                        pass
                # Hide the widget after the settle and before reading, as `_read` does, so its
                # autonym menu is not read as language and the text compares with `home_text`.
                await _hide_widget(page)
                whole = await page.inner_text('body')
                after = ' '.join(whole.split())
                if after[:400] == home_text[:400] and page.url == _before_url:
                    if value is not None:
                        try:
                            _btn = (await control.evaluate_handle(SELECT_SUBMIT_JS)).as_element()
                            if _btn is not None:
                                # through the DOM: a consent banner can intercept the pointer
                                await _btn.evaluate('b => b.click()')
                        except Exception:
                            pass
                        # `select_option` fires an untrusted change event, and some widgets act
                        # only on a person's input: choose again from the keyboard before calling
                        # the control dead
                        await _choose_by_keyboard(page, control, value)
                    # ONE more look before calling a control dead: a script that works before
                    # navigating, or a translation still rendering in place. Only dead controls pay
                    # this wait.
                    await page.wait_for_timeout(LATE_NAVIGATION_MS)
                    if page.url != _before_url:
                        try:
                            await page.wait_for_load_state(
                                'domcontentloaded',
                                timeout=_fetch_ms(deadline, 10000, keep=TIME_BUDGET_RESERVE))
                            await page.wait_for_timeout(1500)
                        except Exception:
                            pass
                    if page.url != _before_url or value is not None:
                        # read again where something could have moved: a navigation, or a select
                        # whose translation renders in place
                        await _hide_widget(page)
                        whole = await page.inner_text('body')
                        after = ' '.join(whole.split())
            except Exception:
                # A download or new tab before the throw is the control working: neither a reading
                # nor dead.
                if _downloaded['yes'] or _popup['page'] is not None:
                    if _popup['page'] is not None:
                        try:
                            await _popup['page'].close()
                        except Exception:
                            pass
                    await _show_widget(page)
                    continue
                # a click that threw is recorded like one that could not be attempted
                if _lookup_language(LANG_TOKEN, label) != SWITCHER_ENGLISH:
                    stuck.append((label, page.url))
                await _show_widget(page)
                continue
        finally:
            _detach()
        # A window.open switcher's result is in the new tab: read it, and do not record this page
        # as dead.
        if _popup['page'] is not None:
            pop = _popup['page']
            # Read the url AFTER load: window.open starts at about:blank, which would misrecord the
            # address and fail the same-site test.
            try:
                waiter = getattr(pop, 'wait_for_load_state', None)
                if waiter is not None:
                    await waiter('domcontentloaded',
                                 timeout=_fetch_ms(deadline, 8000, keep=TIME_BUDGET_RESERVE))
            except Exception:
                pass
            purl = getattr(pop, 'url', page.url)
            if _own_google_proxy(base, purl):
                _record_proxy(outcome)
            # Only the org's own host is its writing: an off-site tab is closed unrecorded, and
            # this page is not recorded as dead.
            if not _same_site(base, purl):
                try:
                    await pop.close()
                except Exception:
                    pass
                await _show_widget(page)
                continue
            ptext = ''
            try:
                await _hide_widget(pop)
                await _hide_feed(pop)
                pwhole = await pop.inner_text('body')
                pmain = await _main_text(pop)
                ptext = ' '.join((pwhole if pmain is None else pmain).split())
                await _show_feed(pop)
            except Exception:
                ptext = ''
            finally:
                try:
                    await pop.close()
                except Exception:
                    pass
            for lg in languages_in(ptext, exclude=exclude, script_words=True):
                if lg == ENGLISH:
                    continue
                out.append((lg, purl, label, _quote(ptext, lg)))
            await _show_widget(page)
            continue
        # A download and no page change is the control working on a document, not a dead control.
        if _downloaded['yes']:
            await _show_widget(page)
            continue
        if after[:400] == home_text[:400] and page.url != _before_url:
            # THE ADDRESS CHANGED AND THE FIRST 400 CHARACTERS DID NOT (a language version keeping
            # the header): the whole text decides, after a short wait for a late translation.
            for _ in range(3):
                if after != home_text:
                    break
                await page.wait_for_timeout(2000)
                try:
                    await _hide_widget(page)
                    whole = await page.inner_text('body')
                    after = ' '.join(whole.split())
                except Exception:
                    break
        # THE GOOGLE ELEMENT SAYS WHEN IT HAS TRANSLATED: `translated-ltr/rtl` on the root, set
        # while text may still be replacing.
        if (google and not _was_translated and after[:400] == home_text[:400]
                and not await _google_translated(page) and await _google_element_on(page)):
            await page.wait_for_timeout(LATE_NAVIGATION_MS)     # only where Google could still be working
        if google and not _was_translated and await _google_translated(page):
            try:
                _now = ' '.join((await page.inner_text('body')).split())
            except Exception:
                _now = after
            if _new_language(_now, home_text, exclude):
                _record_proxy(outcome)
                break
        if (after[:400] == home_text[:400] and (page.url == _before_url or after == home_text)
                and not _new_language(after, home_text, exclude)):
            # Nothing changed: restore the widget and RECORD the control as rule 16's observation.
            # A control labeled English by the vocabulary (`Inglés`, `英語`, `영어` too) is not
            # recorded. See ENGLISH_EXONYM.
            if _lookup_language(LANG_TOKEN, label) != SWITCHER_ENGLISH and _bare_langlabel(label):
                dead.append((label, page.url))
            await _show_widget(page)
            continue
        # Arriving at Google's proxy of THIS site (`*.translate.goog`) is the widget at work:
        # recorded as the widget, not read as writing; the crawl goes back.
        if _own_google_proxy(base, page.url):
            _record_proxy(outcome)
            try:
                await page.goto(base, wait_until='domcontentloaded',
                                timeout=_fetch_ms(deadline, 20000, keep=TIME_BUDGET_RESERVE))
                await page.wait_for_timeout(1000)
            except Exception:
                break
            continue
        # The crawl's two narrowings: compare and quote on the whole page, read language on the main
        # text.
        await _hide_feed(page)
        main = await _main_text(page)
        body = ' '.join((whole if main is None else main).split())
        await _show_feed(page)
        for lg in languages_in(body, exclude=exclude, script_words=True):
            # `language_control` evidence feeds the classification, so no English here; switcher
            # English is in `switcher_languages` and English content is read in `_reading`.
            if lg == ENGLISH:
                continue
            out.append((lg, page.url, label, _quote(after, lg)))
        try:
            await page.goto(base, wait_until='domcontentloaded',
                            timeout=_fetch_ms(deadline, 20000, keep=TIME_BUDGET_RESERVE))
            await page.wait_for_timeout(1000)
        except Exception:
            break
    return out, dead, stuck


async def _plain_fetch(ctx, url, timeout=15000, block_private_hosts=False):
    """Read one address with a plain HTTP client. Returns (html, collapsed text, raw text)."""
    kw = {'timeout': timeout, 'headers': {'User-Agent': UA}}
    if block_private_hosts:
        # This client bypasses the browser's host guard and would follow a redirect to a private
        # address, so follow none; a redirecting side fetch returns nothing (the lenient default).
        kw['max_redirects'] = 0
    resp = await ctx.request.get(url, **kw)
    if not 200 <= resp.status < 300:
        return '', '', ''
    # Check the FINAL address: redirects are followed silently, so a forward to a host or donation
    # processor would be recorded as the organization's own. No `url`: the address asked for.
    if not _same_site(url, getattr(resp, 'url', url)):
        return '', '', ''
    if block_private_hosts and _too_large(resp):
        return '', '', ''
    html = await resp.text()
    raw = _page_text(html)
    text = ' '.join(raw.split())
    # `is_wall`, not the ungated pattern: discarding this body can make a site unreachable.
    if len(text) < PLAIN_FETCH_MIN_TEXT or is_wall(text):
        return '', '', ''
    return html, text, raw


def _clock():
    """The loop's own clock, which is what a deadline is measured against."""
    try:
        return asyncio.get_running_loop().time()
    except RuntimeError:
        return 0.0


def _left(deadline):
    """Seconds left on the audit's clock, or None when the caller set no cap."""
    return None if deadline is None else deadline - _clock()


def _budget_ms(deadline, want, keep=0.0):
    """`want` milliseconds, cut to what is left of the clock once `keep` seconds are held back.

    Makes the deadline binding on each step. Returns 0 when no time is left; a caller that reads 0
    must not start the operation, since Playwright reads timeout=0 as no timeout.
    """
    left = _left(deadline)
    if left is None:
        return want
    return min(want, int(max(0.0, left - keep) * 1000))


def _is_timeout(exc):
    """Did this read run out of time, as opposed to failing for some other reason?

    Playwright's `TimeoutError` does not inherit from the builtin, so the name is tested too. Other
    failures (404, refused, bad certificate) count as `reads_failed`.
    """
    return isinstance(exc, (asyncio.TimeoutError, TimeoutError)) \
        or type(exc).__name__ == 'TimeoutError'


class _ClockExhausted(TimeoutError):
    """The audit's own clock ran out before a read could begin, unlike a page too slow to load.

    Subclasses TimeoutError so `_is_timeout` still counts it, but the crawl catches it to record
    clock exhaustion rather than reads_timed_out, which would flag the search as unsound."""


# Decisive authored-vs-widget test: client-side widgets (Google Translate, GTranslate, ConveyThis)
# cannot put text in the no-JavaScript server response. Server-side translators (WPML, Polylang,
# TranslatePress, Weglot proxy, translate.goog) can, so the claim is only "not widget output" and
# plugin or proxy pages are not confirmed (rule 11).
TRANSLATE_PROXY = re.compile(r'translate\.goog|_x_tr_sl=', re.I)


# What a worked control's record says when the click ended on a public reference work.
CONTROL_OFF_SITE_QUOTE = 'followed "%s" to a public reference site, which is not this site'
# A language name linked to an encyclopedia article about the language. Wikimedia's projects only:
# any other host a control opens may be the organization's own (see `_control_left_site`).
REFERENCE_HOST = re.compile(
    r'(?:^|\.)(?:wikipedia|wikimedia|wiktionary|wikidata)\.org$', re.I)


def _control_left_site(site, landed):
    """True when a worked language control ended on a reference work and not on the site.

    A language name linked to a Wikipedia article would otherwise record the article's language as
    the site's writing. Only Wikimedia's hosts are set aside: an organization's Spanish site on a
    domain of its own is still its writing.
    """
    if not landed or not str(landed).startswith('http'):
        return False
    got = _split(landed)
    if got is None or _same_site(site, landed):
        return False
    return bool(REFERENCE_HOST.search(_bare_host(got)))


async def _confirm_server_html(ctx, evidence, exclude=(), deadline=None, robots=None,
                               block_private_hosts=False, dns_cache=None, known=None):
    """Flag the evidence whose language is also in the document the server sent.

    One request per page with evidence, none otherwise. `known` maps URL to a server document
    already in hand (the plain-fetch home page), which is used instead of refetching.
    """
    by_url = collections.OrderedDict()
    for e in evidence:
        if _ev_lang(e) and _ev_url(e):
            by_url.setdefault(_ev_url(e), []).append(e)
    for u, es in by_url.items():
        if TRANSLATE_PROXY.search(u):
            continue                     # a proxy translates before the response leaves the host
        html = (known or {}).get(u)
        if html is None:
            if deadline is not None and deadline - _clock() <= SERVER_HTML_RESERVE:
                break
            if robots is not None and not await _robots_allowed(ctx, u, robots,
                                                                block_private_hosts, dns_cache,
                                                                deadline=deadline):
                continue
            try:
                if block_private_hosts and not await _host_is_public(
                        urlsplit(u).hostname or '', dns_cache if dns_cache is not None else {}):
                    continue
                _kw = {'timeout': _fetch_ms(deadline, 15000, keep=SERVER_HTML_RESERVE / 2),
                       'headers': {'User-Agent': UA}}
                if block_private_hosts:
                    _kw['max_redirects'] = 0     # this fetch bypasses the browser's host guard
                resp = await ctx.request.get(u, **_kw)
                if not 200 <= resp.status < 300 or (block_private_hosts and _too_large(resp)):
                    continue
                html = await resp.text()
            except Exception:
                continue
        if CMS_RX.search(html):
            # Server-side plugin (rule 11): withhold the flag, since the server document does not
            # decide authorship, and record why so `authorship_of` can report server_plugin.
            for e in es:
                if isinstance(e, dict):
                    e['server_plugin'] = True
                else:
                    e.server_plugin = True
            continue
        served = set(languages_in(' '.join(_page_text(html).split()),
                                  exclude=exclude, script_words=True))
        for e in es:
            if _ev_lang(e) in served:
                if isinstance(e, dict):
                    e['server_html'] = True
                else:
                    e.server_html = True


_STRIP_JS = 'sel => document.querySelectorAll(sel).forEach(n => n.remove())'


async def _strip_widget(page):
    """Take the translation widget's own furniture (its menu of autonyms) out before reading."""
    try:
        await page.evaluate(_STRIP_JS, WIDGET_SEL)
    except Exception:
        pass


async def _strip_feeds(page):
    """Take the embedded social feeds out of the page before reading it.

    Removed, not hidden; `FEED_SEL` and `_without_feeds` share one list, so live and stored reads
    match.
    """
    try:
        await page.evaluate(_STRIP_JS, FEED_SEL)
    except Exception:
        pass


# Browser half of the quoted-container reader. Handed `TESTIMONIAL_RX`'s source, not a selector,
# because CSS cannot express its boundary; `closest` takes a `<cite>`'s nearest figure, as the
# byte scanner's stack does.
_QUOTED_JS = '''([src, tags, child, never]) => {
  const rx = new RegExp(src);
  const names = tags.map(t => t.toUpperCase());
  const skip = never.map(t => t.toUpperCase());
  const gone = [];
  document.querySelectorAll('*').forEach(n => {
    if (names.indexOf(n.tagName) >= 0) { gone.push(n); return; }
    if (skip.indexOf(n.tagName) >= 0) return;
    const cls = (n.getAttribute('class') || '').toLowerCase();
    const id = (n.getAttribute('id') || '').toLowerCase();
    if (rx.test(cls) || rx.test(id)) gone.push(n);
  });
  document.querySelectorAll(child).forEach(c => {
    const f = c.closest('figure');
    if (f) gone.push(f);
  });
  gone.forEach(n => { if (n.parentNode) n.parentNode.removeChild(n); });
  return gone.length;
}'''


async def _lift_testimonials(page):
    """Take the quoted containers out of the page before its text is read.

    Out of the counted text only: `page.content()` is already taken, so `testimonial_evidence` reads
    them off the stored bytes. `getAttribute` is used because inline `<svg>` has no string
    `className`.
    """
    try:
        await page.evaluate(_QUOTED_JS, [TESTIMONIAL_RX.pattern, list(QUOTED_TAGS),
                                         QUOTED_FIGURE_CHILD, list(QUOTED_NEVER)])
    except Exception:
        pass


async def _strip_placeholders(page):
    """Take the site builder's own empty states out of the page, at the same moment as the feeds.

    `PLACEHOLDER_SEL` and `_without_placeholders` share the tuples, so live and stored reads match.
    """
    try:
        await page.evaluate(_STRIP_JS, PLACEHOLDER_SEL)
    except Exception:
        pass


# Single-page chrome removal, for a locale page that is all menu chrome where no cross-page test
# can fire. Hides HTML-labeled navigation and menu-like link lists; `_boilerplate` catches the
# rest. HIDDEN and restored, not removed: the switcher must remain for `_click_language_controls`,
# and `inner_text` needs layout for line breaks.
# Skip selectors are anchored to `a`: unanchored, `[id*="skip-link"]` matches WordPress's
# `<main id="wp--skip-link--target">` and hides whole pages. `a[href^="#"]` below catches unnamed
# skip links.
CHROME_SEL = ('nav, header, footer, [role="navigation"], [role="banner"], [role="contentinfo"], '
              'a[class*="skip-link"], a[class*="skip-to"], a[id*="skip-link"], a[id*="skip-to"]')
# A list of short link labels is a menu wherever it appears: three items at least (two links are a
# paragraph), four fifths links (real menus include an odd non-link item).
CHROME_LIST_MIN_ITEMS = 3
CHROME_LIST_SHARE = 0.8
CHROME_LABEL_MAX = 30
_CHROME_JS = '''([sel, minItems, share, labelMax]) => {
  const hidden = [];
  const hide = n => {
    if (!n || !n.style || n.dataset.laHidden) return;
    n.dataset.laHidden = '1';
    hidden.push([n, n.style.display]);
    n.style.display = 'none';
  };
  document.querySelectorAll(sel).forEach(hide);
  const SKIP = /^(skip to|skip navigation|passer au contenu|saltar al contenido|ir al contenido|pular para|zum inhalt)/i;
  document.querySelectorAll('a[href^="#"]').forEach(a => {
    const t = (a.textContent || '').trim();
    if (t.length <= 60 && SKIP.test(t)) hide(a);
  });
  document.querySelectorAll('ul, ol').forEach(list => {
    const items = Array.from(list.children).filter(c => c.tagName === 'LI');
    if (items.length < minItems) return;
    let linky = 0;
    for (const li of items) {
      const t = (li.textContent || '').trim();
      const a = li.querySelector('a');
      if (!a || t.length > labelMax) continue;
      const at = (a.textContent || '').trim();
      if (at.length >= t.length - 2) linky++;
    }
    if (linky >= share * items.length) hide(list);
  });
  const text = document.body ? document.body.innerText : '';
  hidden.forEach(([n, d]) => { n.style.display = d; delete n.dataset.laHidden; });
  return text;
}'''


async def _main_text(page):
    """The page's text with the furniture the markup names taken out of it.

    Returns None, not '', when the page could not answer: an unaskable page is read whole, while a
    page whose entire text is furniture has nothing to read and must not fall back to the furniture.
    Only `_click_language_controls` calls this; `_read` reads via `_page_text`.
    """
    try:
        got = await page.evaluate(_CHROME_JS, [CHROME_SEL, CHROME_LIST_MIN_ITEMS,
                                               CHROME_LIST_SHARE, CHROME_LABEL_MAX])
    except Exception:
        return None
    return got if isinstance(got, str) else None


async def _settle(page, cap_ms):
    """Wait until the body has stopped growing, and never longer than `cap_ms`.

    Uses document length, not the network: `networkidle` fires while a page is still writing.
    Waits the whole cap if the page will not answer.
    """
    if not SETTLE_BY_GROWTH:
        await page.wait_for_timeout(cap_ms)
        return
    import time as _t
    t0 = _t.time()
    last, stable = -1, 0
    while (_t.time() - t0) * 1000.0 < cap_ms:
        try:
            n = await page.evaluate('document.body ? document.body.innerText.length : 0')
        except Exception:
            left = cap_ms - (_t.time() - t0) * 1000.0
            if left > 0:
                await page.wait_for_timeout(int(left))
            return
        if not isinstance(n, int):
            # `evaluate` returning None (no body, every test fake) would spin the loop; wait out
            # the cap as on an exception.
            left = cap_ms - (_t.time() - t0) * 1000.0
            if left > 0:
                await page.wait_for_timeout(int(left))
            return
        if n and n == last:
            stable += 1
            if stable >= 2:
                return
        else:
            stable = 0
        last = n
        await page.wait_for_timeout(SETTLE_POLL_MS)


async def _read(page, url, timeout=35000, retry_empty=False, deadline=None, keep=None, strip=True,
                borrowed=False):
    """Read one page. `keep` is what the audit still needs after this read, in seconds.

    With `keep`, only the NAVIGATION is bounded by the remaining clock; settle waits are untouched,
    since they decide how much page there is. Only the interior crawl passes it; the home read is
    unbounded so a slow live site is not made `unreachable`.

    `strip` removes the translation widget's furniture and social feeds from the DOM at the end, so
    the BROWSER text compares like with like against the text after a control is clicked. It is
    false only for the read that positions the context for `_click_language_controls`, which needs
    the switcher still in the page.

    `borrowed` (a person's browser over CDP) brings the page to the front before the challenge poll,
    since background tabs are throttled.
    """
    if keep is not None and deadline is not None:
        timeout = _budget_ms(deadline, timeout, keep=keep)
        if timeout < READ_MIN_MS:
            raise _ClockExhausted('no time left on the audit clock for %s' % url)
    if PAGE_DELAY:
        await asyncio.sleep(PAGE_DELAY)
    resp = await page.goto(url, wait_until='domcontentloaded', timeout=timeout)
    await _settle(page, HOME_SETTLE_MS)
    if retry_empty and not (await page.inner_text('body')).strip():
        # an empty body is often a slow one
        await page.wait_for_timeout(6000)
    if borrowed:
        # bringing to front may be refused; not worth losing a read over
        try:
            await page.bring_to_front()
        except Exception:
            pass
    # A Cloudflare interstitial usually clears by itself for an ordinary-looking browser, so wait a
    # few seconds before calling the site unreadable, which is the costlier error.
    for _ in range(4):
        try:
            body = await page.inner_text('body')
        except Exception as e:
            # "Execution context was destroyed" is the challenge CLEARING by navigating away; only
            # that message is caught, any other error means the read did not happen.
            if 'execution context was destroyed' not in str(e).lower():
                raise
            if deadline is not None and deadline - _clock() <= TIME_BUDGET_RESERVE:
                break
            await page.wait_for_timeout(4000)
            continue
        if not WALL_RX.search(body[:600]):
            break
        # stop waiting on a challenge once the budget is nearly gone
        if deadline is not None and deadline - _clock() <= TIME_BUDGET_RESERVE:
            break
        await page.wait_for_timeout(4000)
    try:
        await page.mouse.wheel(0, 5000)
        await _settle(page, SCROLL_SETTLE_MS)
    except Exception:
        pass
    html = await page.content()          # kept whole: the widget marker is read out of it
    if strip:
        await _strip_widget(page)
        # After `page.content()`, so the store keeps these for `_without_feeds`; these strips
        # govern only the browser text the click comparison uses.
        await _strip_feeds(page)
        await _strip_placeholders(page)
        await _lift_testimonials(page)   # these go back on the record as `testimonial` evidence
    # Collapsed browser text feeds the wall, parked, empty-body and same-page tests; raw keeps line
    # breaks. THE READING is `_page_text` of the stored bytes, as in `rejudge`, so the two cannot
    # disagree. It includes text not laid out (hidden spans, carousel slides).
    raw = await page.inner_text('body')
    text = ' '.join(raw.split())
    return (resp.status if resp else 0), html, text, raw, _page_text(html)


# Seconds a name gets to resolve before the answer is unknown; real answers take milliseconds.
DNS_PROBE_TIMEOUT = 2.0


async def _resolves(host, cache, timeout=DNS_PROBE_TIMEOUT):
    """Does this host name exist? None when the resolver did not say either way in time.

    Asked of candidates this package invented (e.g. the locale subdomains), so a nonexistent address
    costs one lookup instead of a robots fetch and a navigation. None, not False, on timeout or
    other failure, and the caller keeps the candidate: dropping a real mirror costs more.
    """
    if host in cache:
        return cache[host]
    got = None
    try:
        await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo(host, None), timeout)
        got = True
    except (asyncio.TimeoutError, TimeoutError):
        got = None
    except Exception as e:
        # gaierror means both no-such-name (an answer) and resolver failure; errno separates them
        got = False if getattr(e, 'errno', None) in _DNS_NO_SUCH_HOST else None
    cache[host] = got
    return got


class BrowserUnavailable(RuntimeError):
    """No browser could be started, so nothing was read and nothing on this machine can be.

    Kept apart from site errors, which are a RESULT (`unreachable`, recorded, run continues):
    recording every address `unreachable` would claim the sites were checked. Subclasses
    RuntimeError so existing handlers still catch it. Raised where a browser is started
    (`_playwright`, `_launch`); a browser dying mid-batch is the AUDIT_BATCH watchdog's case.
    """


def _playwright():
    """The Playwright entry point, behind a function so a test can stand in for it.

    Imported at call time so `from langaccess import audit` stays cheap; a missing library is an
    infrastructure failure, not a property of the address, and is raised as one.
    """
    try:
        from playwright.async_api import async_playwright
    except ImportError as e:
        raise BrowserUnavailable(
            'langaccess needs Playwright and this machine has not installed it. Run:\n'
            '    pip install playwright\n'
            '    python -m playwright install chromium\n'
            f'(the import reported: {e})') from e
    return async_playwright()


async def _launch(pw):
    """Start Chromium, real Chrome where the channel is installed.

    Its fingerprint clears challenges that bare chromium fails, so the channel is tried first and
    the bundled build is the fallback. A batch launches once and hands the browser to every site.
    """
    # Chrome's HTTPS-First mode upgrades an http:// address and, when the https host refuses, ends
    # the load with ERR_BLOCKED_BY_CLIENT instead of falling back. A visitor's Chrome offers
    # "Continue to site" there, so the audit reads the http address as that visitor reaches it.
    args = ['--disable-blink-features=AutomationControlled',
            '--disable-features=HttpsUpgrades,HttpsFirstBalancedModeAutoEnable,'
            'HttpsFirstModeV2ForTypicallySecureUsers,HttpsFirstBalancedMode']
    b = last = None
    for kwargs in ({'channel': 'chrome'}, {}):
        try:
            b = await pw.chromium.launch(headless=True, args=args, **kwargs)
            break
        except Exception as e:
            last = e
    if b is None:
        # BrowserUnavailable, so the CLI does not record every address `unreachable` and exit 0.
        raise BrowserUnavailable(
            'langaccess needs a browser and Playwright has none installed. Run:\n'
            '    python -m playwright install chromium\n'
            f'(the launcher reported: {type(last).__name__})') from last
    return b


async def audit_async(url, max_pages=6, deep=False, timeout=None, keep_pages=False, *,
                      block_private_hosts=False, respect_robots=True, store=None,
                      escalate=True, entry_only=False):
    """Read a site and judge its language access.

    `deep` turns on slower routes (language word paths, a second look at empty pages); the default
    is the configuration every published figure used.

    `timeout` caps the whole audit in seconds; set it for any multi-site run. The crawl stops
    queueing before the cap and judges what it read, so a long site returns a reading with a note.

    `block_private_hosts` refuses requests whose host resolves off the public internet (one DNS
    lookup per host); off by default.

    `respect_robots` (ON) skips disallowed addresses; a disallowed home page is a site not read.
    False is an OVERRIDE for a researcher with the owner's permission.

    `store` appends one JSON line per site (classification, evidence, HTML of every page read); `.gz` is
    compressed. Off by default.

    `escalate` (ON) asks `read_quality` before returning `english_only` and, if the search is
    insufficient and budget remains, reads further and judges again.
    False measures what escalation costs; it changes no rule.
    """
    # Set for this call and reset after it, so the next audit in the same task is not entry-only.
    token = _ENTRY_ONLY.set(True) if entry_only else None
    try:
        call = _audit_async(url, max_pages, deep, keep_pages or bool(store), block_private_hosts,
                            **_audit_extras(timeout, respect_robots, escalate))
        r = await (asyncio.wait_for(call, timeout) if timeout else call)
    finally:
        if token is not None:
            _ENTRY_ONLY.reset(token)
    if store:
        _store_result(store, r)
        if not keep_pages:
            r.pages = {}
    return r


async def _audit_async(url, max_pages=6, deep=False, keep_pages=False, block_private_hosts=False,
                       browser=None, deadline=None, respect_robots=True, escalate=True,
                       borrowed_browser=False):
    """The audit itself. `browser`, when given, is a Chromium a caller already launched.

    `borrowed_browser` means a PERSON'S browser over CDP: no context may override its user agent,
    since its value is its own fingerprint. A shared batch browser is not borrowed.

    Isolation between sites is per CONTEXT (cookies, cache, storage, widget language memory), opened
    fresh per site. A browser handed in is not closed here; the contexts opened here are.
    """
    # every context this audit opens shares these; a borrowed browser keeps its own UA
    _ctx_kw = dict(ignore_https_errors=True, locale='en-US',
                   viewport={'width': 1366, 'height': 1100})
    if not borrowed_browser:
        _ctx_kw['user_agent'] = UA
    given = url                                     # before the scheme, before any redirect
    if not url.startswith('http'):
        url = 'https://' + url
    r = Result(url=url, requested_url=given)
    r.audited_at = r.judged_at = _utc_now()
    r.tool_version = r.judged_version = _tool_version()
    r.tool_build = r.judged_build = build_id()
    advertised = 0
    # Any page read had a control this package cannot name. A fact about the site, so declared
    # here: the crawl runs twice on an escalation.
    control_unnamed = False
    # What every page read showed about whether the named widget can be operated.
    widget_signs = _SiteWidgetSigns()
    dns_cache = {}
    resolve_cache = {}
    # The batch's robots cache when a batch set one, so each shared origin is asked once per run.
    _shared = _BATCH_ROBOTS.get()
    robots = (_shared if _shared is not None else {}) if respect_robots else None
    entry_only = bool(_ENTRY_ONLY.get())
    if entry_only:
        escalate = False                # the reach is the construct; see `_ENTRY_ONLY`
    if deep:
        max_pages = max(max_pages, 14)
    # Stop before a browser starts: an organization is not judged on a page it does not run.
    if _directory_profile(url):
        r.note = "a third-party directory profile, not the organization's own website"
        return r

    # The site's English, kept off the Result: it is evidence a classification may NOT read.
    # `_report_english` writes it to `languages` and `by_language` after the class is decided.
    english_ev = []

    async def _crawl(b, own):
        """Read the site with this browser. True when the crawl ran to the end, False when it
        stopped early with the site unread, which is the `unreachable` classification already on r."""
        nonlocal advertised, control_unnamed
        ctx = None
        robots_blocked_home = False
        home_is_server_html = False
        cut_short = False
        # Under a finally, so a crash or a timeout= cancellation never leaves Chrome running.
        try:
            ctx = await b.new_context(**_ctx_kw)
            if block_private_hosts:
                await _install_host_guard(ctx, dns_cache)
            await ctx.add_init_script("Object.defineProperty(navigator,'webdriver',{get:()=>undefined});")
            async def _read_home(pg, c):
                """Every address the site might answer at, until one of them answers with a page."""
                nonlocal robots_blocked_home, home_is_server_html
                last_html = last_text = last_raw = last_main = ''
                plain_tried = False
                for n, cand in enumerate(_variants(url)):
                    # No new address variant once inside the time reserve. A read already begun
                    # is not bounded, and the first address is always tried.
                    if n and deadline is not None and _left(deadline) <= TIME_BUDGET_RESERVE:
                        break
                    if robots is not None and not await _robots_allowed(
                            c, cand, robots, block_private_hosts, dns_cache, deadline=deadline):
                        robots_blocked_home = True
                        continue
                    try:
                        st, h1, t1, w1, m1 = await _read(pg, cand, retry_empty=deep,
                                                         deadline=deadline,
                                                         borrowed=borrowed_browser)
                        # A server refusal (a short "403 Forbidden" body) is not English.
                        if st and st >= 400 and len(t1) < HTTP_ERROR_MAX_BODY:
                            r.note = f'HTTP {st} on the home page, {len(t1)}-character body'
                            # A security service's block page is a bot wall, not a dead host;
                            # naming it lets `failure_kind` file the site as not measured.
                            if SECURITY_BLOCK_RX.search(t1[:600]):
                                r.note = f'bot wall: security-service block page (HTTP {st})'
                            last_html, last_text, last_raw, last_main = h1, '', '', ''
                            # Some sites refuse Chromium but serve a plain client with the same
                            # UA. Once per audit, home page only.
                            if not plain_tried:
                                plain_tried = True
                                ph = pt = pw = ''
                                try:
                                    if not block_private_hosts or await _host_is_public(
                                            urlsplit(cand).hostname or '', dns_cache):
                                        ph, pt, pw = await _plain_fetch(
                                            c, cand, _fetch_ms(deadline, 15000),
                                            block_private_hosts=block_private_hosts)
                                except Exception:
                                    ph = pt = pw = ''
                                if pt:
                                    r.url = cand
                                    home_is_server_html = True
                                    r.note += ' (home page read with a plain HTTP fetch)'
                                    # no renderer, so the whole text is read
                                    return ph, pt, pw, pw
                            continue
                        last_html, last_text, last_raw, last_main = h1, t1, w1, m1
                        if t1 and not WALL_RX.search(t1[:600]):
                            r.url = pg.url
                            return last_html, last_text, last_raw, last_main
                        r.note = ('bot wall' if WALL_RX.search(t1[:600])
                                  else f'empty body (HTTP {st})')
                    except Exception as e:
                        r.note = _error_note(e)
                return last_html, last_text, last_raw, last_main

            page = await ctx.new_page()
            home_html, home_text, home_raw, home_main = await _read_home(page, ctx)
            if not home_text and robots_blocked_home:
                # Nothing was read, so nothing is claimed.
                r.note = "robots.txt disallowed the home page, so the site was not read"
                return False
            if not home_text:
                # One retry of the home read, in a fresh context without the first one's cookies
                # or challenge state; skipped inside the time reserve.
                spare = spare_page = None
                h2 = t2 = w2 = m2 = ''
                try:
                    if deadline is not None and _left(deadline) <= TIME_BUDGET_RESERVE:
                        raise TimeoutError('no time left for the home retry')
                    await asyncio.sleep(4)
                    spare = await b.new_context(**_ctx_kw)
                    if block_private_hosts:
                        await _install_host_guard(spare, dns_cache)
                    await spare.add_init_script(
                        "Object.defineProperty(navigator,'webdriver',{get:()=>undefined});")
                    spare_page = await spare.new_page()
                    h2, t2, w2, m2 = await _read_home(spare_page, spare)
                except Exception as e:
                    r.note = _error_note(e)
                r.note = (r.note + ' ' if r.note else '') + '(home read retried once)'
                if t2:
                    home_html, home_text, home_raw, home_main = h2, t2, w2, m2
                    stale, ctx, page = ctx, spare, spare_page
                    try:
                        await stale.close()
                    except BaseException:
                        pass
                elif spare is not None:
                    try:
                        await spare.close()
                    except BaseException:
                        pass
            # `_bare_host`, not the raw netloc: SOCIAL_HOST is anchored, so `facebook.com:443`
            # would match nothing.
            if SOCIAL_HOST.match(_bare_host(urlsplit(r.url))):
                r.note = "a social media page, not the organization's own website"
                r.rules = [1]
                return False
            if _directory_profile(r.url):
                # checked again on the final address, since the recorded one may have redirected
                r.note = "a third-party directory profile, not the organization's own website"
                return False
            # The address it redirected to, before the text: a lapsed domain forwards to a registrar
            # marketplace host. Same rule 2 and note as the text test.
            if _parked_host(r.url):
                r.note = "a parked or expired domain, not the organization's own website"
                r.rules = [2]
                return False
            # The whole home text, not a slice: each test cuts its own window but gates on the
            # full length.
            if home_text and is_parked(home_text):
                r.note = "a parked or expired domain, not the organization's own website"
                r.rules = [2]
                return False
            # A home page of advertising is a taken-over or lapsed domain. An interior page with
            # advertising is read for English only (INJECTED_NOTE).
            if _injected(home_main) or _injected(home_text):
                r.note = HIJACKED_NOTE
                r.rules = [2]
                return False
            if not home_text or is_wall(home_text):
                # A host the resolver says does not exist is a lapsed domain, a finding about the
                # organization; any other failure is ours. `failure_kind` separates them; both are
                # classed `unreachable`.
                if not home_text and not is_wall(home_text) and not _reached_the_host(r.note):
                    # only an outright False from `_resolves` is written down
                    try:
                        _h = urlsplit(r.url).hostname or ''
                        if _h and await _resolves(_h, dns_cache) is False:
                            r.note = ((r.note + ' ') if r.note else '') + NO_DNS_NOTE
                    except Exception:
                        pass
                return False    # unreachable: the site was not read, which is not the same as English only
            # A home address that redirects to another domain is NOT refused (interior links are):
            # it is usually a rebrand. `_read_home` sets `r.url` to the final address.
            r.pages_read = 1
            if keep_pages:
                r.pages[r.url] = home_html
            # The declared page language, from the document in hand (no request); recorded even
            # without `keep_pages`, so it can be asked later.
            r.lang_declared[r.url] = page_language(home_html)

            # Home first, so it names the widget on sites marked in both places; other pages are
            # scanned below. `r.url` goes along: two address fingerprints ask whether Google is
            # handed a page the site controls.
            r.machine_translation = widget_name(home_html, r.url, also=(r.requested_url,))
            control_unnamed = control_unnamed or unnamed_control(home_html)
            widget_signs.see(home_html, served=home_is_server_html)

            # Switcher languages from `home_html`, taken before `_strip_widget` so the menu is still
            # in it (no request).
            r.switcher_languages, r.switcher_unresolved = switcher_languages(home_html)
            # The platform declaration's ADDRESSES: a JS-drawn menu publishes no href, so this is
            # the only source naming the locale root. Where they point is recorded too; see
            # `declared_languages`.
            _declared_roots = declared_languages(home_html, r.url)
            r.declared_off_site = dict(_declared_roots[3])
            _declared_roots = _declared_roots[2]

            # The site's own name, for rule 8, read from the home page and from nowhere else: an
            # interior <h1> is that page's heading, not the organization's name.
            site_names = _site_names(home_html)
            # Every page kept whole: the language reading runs after the crawl, since furniture is a
            # segment on most pages. `main` is `_page_text`, the reader `rejudge` uses, taken as is;
            # an empty one is not backed off to browser text. Browser text serves only the wall,
            # parked and click tests.
            read_pages = [{'url': r.url, 'main': home_main, 'home': True, 'sm': False}]
            # The home page's quoted containers (already lifted from the text), recorded at rung 1
            # from the pre-strip document; kept apart so they join `r.evidence` last and a sitewide
            # slider counts once.
            quoted_ev, quoted_seen = [], set()
            _collect_testimonials(quoted_ev, quoted_seen, r.url, home_html, exclude=site_names)
            plugin_seen = CMS_RX.search(home_html)
            if plugin_seen:
                r.evidence.append(Evidence('translation_plugin', r.url,
                                           plugin_seen.group(0)[:40], rules=[11]))

            # A language control with no link behind it, clicked in a throwaway context: clicking
            # leaves the widget ON (cookie and URL fragment), which would make later pages read
            # widget output as the organization's writing. The read is bounded by the audit clock,
            # so the audit's own timeout cannot cancel a site whose home page was already read.
            # Opened inside the try, so a context whose setup fails is still closed.
            cctx = None
            try:
                if deadline is not None and _left(deadline) <= TIME_BUDGET_RESERVE + READ_TAIL_RESERVE:
                    raise _ClockExhausted('no time left on the audit clock for the control scan')
                cctx = await b.new_context(**_ctx_kw)
                if block_private_hosts:
                    await _install_host_guard(cctx, dns_cache)
                cpage = await cctx.new_page()
                # `strip=False`, only here: the strip deletes WIDGET_SEL, which on Google Translate
                # / GTranslate is the switcher itself. The return value is discarded.
                await _read(cpage, r.url, strip=False, borrowed=borrowed_browser, deadline=deadline,
                            keep=TIME_BUDGET_RESERVE + READ_TAIL_RESERVE)
                control_scan = {'google': bool(re.search(GOOGLE_ELEMENT_RX + '|' + GOOGLE_RUNTIME_RX,
                                                         home_html or '', re.I))}
                worked, dead, stuck = await _click_language_controls(
                    cpage, home_text, r.url, exclude=site_names, deadline=deadline,
                    outcome=control_scan)
                for lg, u, label, q in worked:
                    if _control_left_site(r.url, u):
                        r.evidence.append(Evidence('language_control', u,
                                                   CONTROL_OFF_SITE_QUOTE % label, ''))
                        continue
                    r.evidence.append(Evidence('language_control', u, q, lg,
                                               rules=_evidence_rules(lg, 'language_control')))
                if control_scan.get('google_proxy') and not r.machine_translation:
                    r.machine_translation = 'Google Translate'
                    if GOOGLE_PROXY_NOTE not in r.note:
                        r.note = (r.note + '; ' if r.note else '') + GOOGLE_PROXY_NOTE
                # A control worked that changed nothing is rule 16's observation: an evidence entry
                # with no language (never counted, visible on the record) plus the note rule 16 is
                # read off. A control that produced a language elsewhere keeps rule 16 quiet
                # (`produced` in classification_for).
                for label, u in dead:
                    r.evidence.append(Evidence('language_control', u,
                                               'clicked "%s"; the page did not change' % label,
                                               '', rules=[16]))
                # A control that rendered and could not be worked: no language and no rule, so
                # never counted, but on the record as a route the reading skipped.
                for label, u in stuck:
                    r.evidence.append(Evidence('language_control', u,
                                               'found "%s"; the control could not be '
                                               'operated' % label, ''))
                if dead and not any(_ev_lang(e) for e in r.evidence
                                    if _ev_mech(e) in ('language_control', 'translated_page')):
                    r.note = (r.note + '; ' if r.note else '') + CONTROL_DEAD_NOTE
                    # Note an unfinished scan too; moves no classification (see CONTROL_SCAN_CUT_NOTE).
                    if control_scan.get('cut_short'):
                        r.note = r.note + '; ' + CONTROL_SCAN_CUT_NOTE
            except (TypeError, NameError):
                # NOT swallowed: neither a browser nor a network raises these, so they are defects
                # in this file, and swallowing them would silently skip the control step.
                # AttributeError is still swallowed: pages are duck-typed, so a missing method is a
                # degradation to absorb.
                raise
            except Exception:
                pass
            finally:
                if cctx is not None:
                    try:
                        await cctx.close()
                    except Exception:
                        pass

            # Routes to a second language: declared, linked, named, or tried; two clicks from home,
            # as the codebook counts. Site links are queued BEFORE guesses, so guesses cannot use up
            # the budget.
            guessed = set()
            # What the SITE published (linked or declared), kept apart from `guessed`: `/pt` can be
            # both a home link and a TRY_PATHS guess.
            published = set()
            _home_guesses = set()
            _all = _routes(home_html, r.url, deep=deep, guessed=_home_guesses)
            published.update(u.rstrip('/').lower() for u in _all
                             if u.rstrip('/').lower() not in _home_guesses)
            published.update(u.rstrip('/').lower() for u in _declared_roots)
            guessed.update(_home_guesses)
            advertised = len({u.rstrip('/').lower() for u in _all
                              if u.rstrip('/').lower() not in guessed and LOCALE_ROOT.search(u)})
            # Subdomain locale mirrors (es.<host> with no hreflang), queued as guesses. Each name is
            # resolved once and dropped only on an outright False (losing a real mirror is the
            # expensive direction). Acted on only when the context has an HTTP client and the
            # site's own host resolves; otherwise something besides public DNS serves it.
            _all_keys = {u.rstrip('/').lower() for u in _all}
            _sub = ([] if entry_only else
                    [u for u in _subdomain_probes(r.url) if u.rstrip('/').lower() not in _all_keys])
            if (_sub and getattr(ctx, 'request', None) is not None
                    and await _resolves(urlsplit(r.url).hostname or '', resolve_cache)):
                _got = await asyncio.gather(*[_resolves(urlsplit(u).hostname or '', resolve_cache)
                                              for u in _sub])
                _sub = [u for u, ok in zip(_sub, _got) if ok is not False]
            guessed.update(u.rstrip('/').lower() for u in _sub)
            # The site root, when the address on file has a path ("/" matches no keyword).
            _root = None if entry_only else _site_root(r.url)
            # The sitemap is not read by default: a page a visitor reaches only through sitemap.xml
            # is, for that visitor, not there. Rule 2 counts what the home page and its menus and
            # footer link to.
            _sm = [] if (entry_only or not READ_SITEMAP) else await _sitemap_pages(
                ctx, r.url, block_private_hosts=block_private_hosts, dns_cache=dns_cache,
                deadline=deadline)
            _sm_keys = {x.rstrip('/').lower() for x in _sm}
            _seen_q = set()
            queue = []
            # A sitemap address enters at depth 2 (distance unknown; rule 4 bounds it at two), so it
            # spawns no hop. A DECLARED root goes ahead of every guess and never into `guessed`; it
            # is not a LINK, so rule 17 does not count it (see `classification_for`).
            _home_interior = ([] if entry_only else
                              [u for u in _interior(home_html, r.url)
                               if READ_SITEMAP or not INDEX_PAGE_RX.search(u)]
                              + _iframes(home_html, r.url))
            # Home links and sitemap addresses are site-published; subdomain probes and path guesses
            # are not.
            published.update(u.rstrip('/').lower() for u in _home_interior)
            published.update(_sm_keys)
            for u, d in ([(x, 1) for x in _all if x.rstrip('/').lower() not in guessed]
                         + [(x, 1) for x in _declared_roots]
                         + [(x, 1) for x in ([_root] if _root else [])]
                         + [(x, 1) for x in _home_interior]
                         + [(x, 2) for x in _sm]
                         + [(x, 1) for x in _all if x.rstrip('/').lower() in guessed
                            and not entry_only]
                         + [(x, 1) for x in _sub]):
                k = u.rstrip('/').lower()
                if k not in _seen_q:
                    _seen_q.add(k)
                    queue.append((u, d))
            seen = {r.url.rstrip('/').lower()}
            budget = (max_pages + PAGE_BUDGET_EXTRA) if not deep else (max_pages + 16)
            timed_out = failed = 0
            # Every address in a locale tree the SITE advertises that the crawl has SEEN, as
            # `{key: (address, hops from the home page)}`, kept apart from the queue (see
            # `_note_locale_links`).
            locale_found = {}

            def _is_locale_link(u):
                """An address in a locale tree the SITE advertises, as opposed to one this tool made
                up. A guess is excluded, or every site would look as though it advertised every
                guessed locale tree."""
                return (bool(LOCALE_ROUTE.search(u)) and not _ENGLISH_ROUTE.search(u)
                        and u.rstrip('/').lower() in published)

            def _note_locale_links(html, base, hops):
                """Record every declared locale address on a page the crawl read.

                Not the queue: per-page slices and the two-hop gate keep most links out of it.
                `hops` is clicks from home, used only by escalation to keep within codebook rule 4.

                Filters: same site as the HOME PAGE (not the page the link was on, so a host
                platform's own switcher is not credited), and fragments dropped. Reads
                `_interior_candidates` plus hreflang alternates, not `_routes`, whose bare-`href=`
                rules collect machinery (wp-json, oembed, feeds).
                """
                cand = [u2 for _s, _i, u2 in _interior_candidates(html, base)]
                for m in re.finditer(r'<link\b[^>]*>', html, re.I):
                    tag = m.group(0)
                    hl = re.search(r'hreflang=["\']([a-zA-Z\-]{2,7})["\']', tag, re.I)
                    hr = re.search(r'href=["\']([^"\']+)["\']', tag, re.I)
                    if hl and hr and not hl.group(1).lower().startswith('en') \
                            and hl.group(1).lower() != 'x-default':
                        cand.append(_join(base, _html.unescape(hr.group(1))))
                for u2 in cand:
                    u2 = u2.split('#')[0]
                    k2 = u2.rstrip('/').lower()
                    if k2 in locale_found or not LOCALE_ROUTE.search(u2):
                        continue
                    if not _same_site(r.url, u2) or _ENGLISH_ROUTE.search(u2):
                        continue
                    locale_found[k2] = (u2, hops)

            def _queue_locale_first(items):
                """Put newly found locale-tree addresses ahead of the ordinary pages waiting.

                The queue is FIFO, so without this a strong second-hop link could never beat a weak
                first-hop one. Placed ahead of ordinary pages but behind locale addresses already
                queued.
                """
                at = 0
                while at < len(queue) and _is_locale_link(queue[at][0]):
                    at += 1
                queue[at:at] = items

            async def _drain(deeper):
                """Read what is queued, until the budget, the clock or the queue runs out.

                Escalation runs it again over an extended queue with the same `seen`, `read_pages`
                and budget. `deeper` is `deep` on the first pass and always true on an escalated
                one. Returns why it stopped, as (cut_short, budget_exhausted).
                """
                nonlocal plugin_seen, timed_out, failed, control_unnamed
                cut = False
                while queue and r.pages_read <= budget:
                    # Stop queueing while there is still time to judge what was read. The minimum
                    # is one read's real cost (navigation, tail, reserve).
                    if (deadline is not None
                            and _budget_ms(deadline, 25000,
                                           keep=TIME_BUDGET_RESERVE + READ_TAIL_RESERVE)
                            < READ_MIN_MS):
                        cut = True
                        break
                    u, depth = queue.pop(0)
                    k = u.rstrip('/').lower()
                    if k in seen:
                        continue
                    seen.add(k)
                    if robots is not None and not await _robots_allowed(
                            ctx, u, robots, block_private_hosts, dns_cache, deadline=deadline):
                        continue    # one address the host asked not to be fetched, not the site
                    try:
                        # `keep` applies the same minimum to the read itself, not only the queue.
                        st, ih, it, iw, im = await _read(
                            page, u, 25000, retry_empty=deeper, deadline=deadline,
                            keep=TIME_BUDGET_RESERVE + READ_TAIL_RESERVE,
                            borrowed=borrowed_browser)
                    except _ClockExhausted:
                        # recorded as cut short, not as reads_timed_out
                        cut = True
                        break
                    except Exception as e:
                        # Counted: `read_quality` treats pages that would not load in time as a site
                        # not searched.
                        if _is_timeout(e):
                            timed_out += 1
                        else:
                            failed += 1
                        continue
                    # A refusal is not a page read. Gated on body size as on the home read: some WAF
                    # sites serve a full page under a 403.
                    if st and not 200 <= st < 300 and len(it) < HTTP_ERROR_MAX_BODY:
                        continue
                    # Same-site test on the address the browser ended at: a Donate link
                    # forwarding to a payment processor would record its checkout as the
                    # organization's own writing.
                    if not _same_site(r.url, page.url):
                        if 'a link redirected off the site' not in r.note:
                            r.note = (r.note + ' ' if r.note else '') + 'a link redirected off the site'
                        continue
                    # A widget-advertised route returning the English page verbatim is rule 15's
                    # proof that it translates nothing (english_only, not machine_translate).
                    # Detected before the dedup, which would swallow a route that 302s back home.
                    # The English route is expected to be English and proves nothing.
                    if ((not it or it == home_text)
                            and LOCALE_ROUTE.search(u) and not _ENGLISH_ROUTE.search(u)
                            and ROUTE_WIDGET.search(home_html or '')
                            and u.rstrip('/').lower() not in guessed
                            and ROUTE_ENGLISH_NOTE not in r.note):
                        r.note = (r.note + ' ' if r.note else '') + ROUTE_ENGLISH_NOTE
                    # Dedup on the final address too, or two links 302ing to one address (or #a /
                    # #b) count twice and `_drop_boilerplate` cuts the shared text as furniture.
                    k2 = page.url.split('#')[0].rstrip('/').lower()
                    if k2 != k:
                        if k2 in seen:
                            continue
                        seen.add(k2)
                    # Compared whole: a long shared header can make every page match on the first
                    # 400 chars.
                    if not it or it == home_text:
                        continue
                    r.pages_read += 1
                    if keep_pages:
                        r.pages[page.url] = ih
                    r.lang_declared[page.url] = page_language(ih)
                    read_pages.append({'url': page.url, 'main': im, 'home': False,
                                       'sm': k in _sm_keys})
                    # Widget scan on every page read, not just home. A home marker wins; otherwise
                    # the first interior page in crawl order.
                    if not r.machine_translation and not _other_unit_host(r.url, page.url):
                        r.machine_translation = widget_name(ih, r.url, also=(r.requested_url,))
                    control_unnamed = control_unnamed or unnamed_control(ih)
                    widget_signs.see(ih)
                    _collect_testimonials(quoted_ev, quoted_seen, page.url, ih,
                                          exclude=site_names)
                    if not plugin_seen:
                        plugin_seen = CMS_RX.search(ih)
                        if plugin_seen:
                            r.evidence.append(Evidence('translation_plugin', page.url,
                                                       plugin_seen.group(0)[:40], rules=[11]))
                    # The locale record is taken from every page at any depth; the queue is bounded
                    # by rule 4 (two clicks), so recording and reading are kept separate.
                    _note_locale_links(ih, page.url, depth + 1)
                    if depth < 2 and not entry_only:
                        # the second hop, taken only from pages actually reached, and only for links
                        # whose own text or address names a language
                        _pg_guesses = set()
                        _pg_routes = _routes(ih, page.url, deep=deeper, guessed=_pg_guesses)
                        published.update(u2.rstrip('/').lower() for u2 in _pg_routes
                                         if u2.rstrip('/').lower() not in _pg_guesses)
                        _pg_interior = _interior(ih, page.url) + _iframes(ih, page.url)
                        published.update(u2.rstrip('/').lower() for u2 in _pg_interior)
                        guessed.update(_pg_guesses)
                        found = [(u2, depth + 1) for u2 in
                                 (_pg_routes[:4] + _pg_interior)
                                 if u2.rstrip('/').lower() not in seen]
                        # Advertised locale links go to the front (see `_queue_locale_first`). A
                        # page whose declared lang is neither English nor the home page's is in the
                        # other-language tree, so its same-site links go first too (`/servicios`
                        # under `/home-ES`, which LOCALE_ROUTE cannot recognize).
                        _pl = (r.lang_declared.get(page.url) or {}).get('html', '')[:2].lower()
                        _hl = (r.lang_declared.get(r.url) or {}).get('html', '')[:2].lower()
                        _tree = bool(_pl) and _pl != 'en' and _pl != _hl
                        _queue_locale_first([p for p in found if _is_locale_link(p[0])
                                             or (_tree and _same_site(r.url, p[0]))])
                        queue.extend(p for p in found if not _is_locale_link(p[0])
                                     and not (_tree and _same_site(r.url, p[0])))
                # The queue outlived the budget: recorded, not a reason to read more
                # (`read_quality_of`).
                return cut, bool(queue) and not cut

            def _unread():
                """How many queued addresses have not been read."""
                return len({u.rstrip('/').lower() for u, _d in queue} - seen)

            def _unread_locale():
                """The locale addresses the SITE advertises that the crawl found and did not read.

                `{key: address}`: the union of `locale_found` and the queue scan (which covers
                sitemap and `_declared_roots` addresses).
                """
                out = {}
                for k, (u, _hops) in locale_found.items():
                    if k not in seen:
                        out[k] = u
                for u, _d in queue:
                    k = u.rstrip('/').lower()
                    if k in seen or k in out or not _is_locale_link(u):
                        continue
                    out[k] = u
                return out

            def _reading():
                """The language reading over every page in hand.

                Pure and repeatable: `_boilerplate` is recomputed over all pages, so a second call
                is a fresh reading, not an increment.

                Returns (home evidence, interior evidence, English evidence, sitemap-only count,
                other count). English evidence is reported only on `languages`/`by_language` and
                feeds no judgment, counter or note.
                """
                boiler = _boilerplate([p['main'] for p in read_pages])
                home_ev, rest_ev, eng_ev = [], [], []
                n_sitemap = n_elsewhere = 0
                for p in read_pages:
                    body = _drop_boilerplate(p['main'], boiler, p['url'], home=p['home'])
                    if not body:
                        continue
                    spam = _injected(p['main'])          # see INJECT_TERMS
                    if spam and INJECTED_NOTE not in r.note:
                        r.note = (r.note + '; ' if r.note else '') + INJECTED_NOTE
                    for lg in languages_in(body, exclude=site_names, script_words=True):
                        if lg == ENGLISH:
                            eng_ev.append(_english_evidence(
                                p['url'], body, language_coverage(body, lg), home=p['home']))
                            continue
                        if spam or _injected_quote(body, lg):
                            if INJECTED_NOTE not in r.note:
                                r.note = (r.note + '; ' if r.note else '') + INJECTED_NOTE
                            continue
                        if p['home']:
                            # Home keeps mechanism `inline_text` (as stored rows call it) but its
                            # rung uses the interior coverage cut, so a home page written in the
                            # language counts as a page.
                            hc = language_coverage(body, lg)
                            hq = _quote(body, lg)
                            home_ev.append(Evidence(
                                'inline_text', p['url'], hq, lg,
                                sufficiency=(SUFF_PAGE if _is_page(body, hc, lg)
                                             else SUFF_NOTICE),
                                rules=_evidence_rules(lg, 'inline_text', home=True),
                                reach=reach_of(body, hq)))
                        else:
                            # Rule 10 asks what kind of finding it is: a language spanning the page
                            # is a page, a passage in an English page is a fragment. Unmeasurable
                            # coverage counts as a page.
                            cov = language_coverage(body, lg)
                            kind = ('translated_page' if _is_page(body, cov, lg)
                                    else 'inline_text')
                            rq = _quote(body, lg)
                            rest_ev.append(Evidence(
                                kind, p['url'], rq, lg,
                                sufficiency=(SUFF_PAGE if kind == 'translated_page'
                                             else SUFF_NOTICE),
                                rules=_evidence_rules(lg, kind, home=False),
                                reach=reach_of(body, rq)))
                        if p['home'] or not p['sm']:
                            n_elsewhere += 1
                        else:
                            n_sitemap += 1
                return home_ev, rest_ev, eng_ev, n_sitemap, n_elsewhere

            def _would_be_english_only(home_ev, rest_ev):
                """Is this reading about to assert an absence?

                Asked on the same `classification_for` the audit ends with. The `server_html` and
                `server_plugin` flags missing at this point cannot change the class, so the answer
                is exact.
                """
                return classification_for(
                    home_ev + r.evidence + rest_ev, r.machine_translation,
                    route_was_english=ROUTE_ENGLISH_NOTE in r.note,
                    control_dead=CONTROL_DEAD_NOTE in r.note,
                    advertised_roots=advertised) == 'english_only'

            # The home document's own locale tree, before a single interior page is read. One click
            # from the front door, which is where a language switcher puts its addresses.
            _note_locale_links(home_html, r.url, 1)
            for _u in _declared_roots:
                _k = _u.rstrip('/').lower()
                if _k not in locale_found and LOCALE_ROUTE.search(_u):
                    locale_found[_k] = (_u, 1)

            cut_short, budget_spent = await _drain(deep)
            home_ev, rest_ev, eng_ev, from_sitemap, from_elsewhere = _reading()
            english_ev[:] = eng_ev
            r.read_quality = read_quality_of(r.pages_read, unread=_unread(), lid_absent=_FT_WARNED,
                                             budget_exhausted=budget_spent,
                                             clock_exhausted=cut_short,
                                             reads_timed_out=timed_out, reads_failed=failed,
                                             unread_locale_links=len(_unread_locale()))

            # ESCALATION. Only an absence claim needs it; other classes depend on something found.
            # An insufficient read means more reading under the same rules. The pass adds
            # DEEP_PATHS, one-page-navigation fragments, an empty-page retry and ESCALATE_PAGES of
            # budget, once. It can end english_only, true_multilingual or machine_translate, never
            # `unreachable` (pages_read only grows). Second trigger: an advertised locale tree left
            # unread, even when `sufficient` holds.
            _locale_pending = _unread_locale()
            if (escalate and (not r.read_quality['sufficient'] or _locale_pending)
                    and (deadline is None
                         or _left(deadline) > TIME_BUDGET_RESERVE + ESCALATE_RESERVE)
                    and _would_be_english_only(home_ev, rest_ev)):
                budget += ESCALATE_PAGES
                more = set()
                _deep = _routes(home_html, r.url, deep=True, guessed=more)
                for u in _deep + _fragment_targets(home_html, r.url):
                    k = u.rstrip('/').lower()
                    if k not in seen and k not in _seen_q:
                        _seen_q.add(k)
                        queue.append((u, 1))
                guessed.update(more)
                # Advertised locale addresses go first, ahead of new guesses and leftovers;
                # recomputed since `_routes(deep=True)` may have queued new ones. Recorded locale
                # addresses outside the queue (the first pass keeps only INTERIOR_LIMIT links per
                # page) are added too. Bounded by LOCALE_ESCALATE_LIMIT and ESCALATE_PAGES; only
                # addresses within rule 4's two clicks are queued.
                _locale_pending = _unread_locale()
                if _locale_pending:
                    _in_q = {u.rstrip('/').lower() for u, _d in queue}
                    _add = [(u, 2) for k, (u, hops) in locale_found.items()
                            if k in _locale_pending and k not in _in_q and hops <= 2
                            ][:LOCALE_ESCALATE_LIMIT]
                    for _u, _d in _add:
                        _seen_q.add(_u.rstrip('/').lower())
                    _first = [(u, d) for u, d in queue
                              if u.rstrip('/').lower() in _locale_pending]
                    _rest = [(u, d) for u, d in queue
                             if u.rstrip('/').lower() not in _locale_pending]
                    queue[:] = _first + _add + _rest
                cut_short, budget_spent = await _drain(True)
                home_ev, rest_ev, eng_ev, from_sitemap, from_elsewhere = _reading()
                english_ev[:] = eng_ev
                r.read_quality = read_quality_of(r.pages_read, unread=_unread(), lid_absent=_FT_WARNED,
                                                 budget_exhausted=budget_spent,
                                                 clock_exhausted=cut_short,
                                                 reads_timed_out=timed_out, reads_failed=failed,
                                                 escalated=True,
                                                 unread_locale_links=len(_unread_locale()))

            # One light request per page with evidence: was the language in the server document
            # before JS ran (see `_confirm_server_html`). Run on every site, widget or not: the same
            # fetch answers rule 11's server-side plugin marker.
            await _confirm_server_html(ctx, home_ev + rest_ev, exclude=site_names,
                                       deadline=deadline, robots=robots,
                                       block_private_hosts=block_private_hosts,
                                       dns_cache=dns_cache,
                                       known={r.url: home_html} if home_is_server_html else None)
            # The home page's own plugin marker, which `_confirm_server_html` sees only if it
            # fetched home. WPML / Polylang text may be plugin-written: recorded as `server_plugin`;
            # rule 11 weighs it.
            if CMS_RX.search(home_html):
                for e in home_ev:
                    e.server_plugin = True
            # evidence in the order found (home writing, plugin and control rows, interior pages),
            # then the quotations no class counts
            r.evidence = home_ev + r.evidence + rest_ev + quoted_ev
            if from_sitemap and not from_elsewhere:
                r.note = ((r.note + ' ' if r.note else '')
                          + 'evidence only from sitemap-sourced pages')
            if cut_short:
                r.note = ((r.note + ' ' if r.note else '')
                          + f'crawl cut short by the time budget after {r.pages_read} pages')
            return True
        finally:
            if own:
                try:
                    await b.close()
                except BaseException:
                    pass      # already closed, or closing while the audit is being canceled
            elif ctx is not None:
                # a shared browser outlives this site, so its context is closed here
                try:
                    await ctx.close()
                except BaseException:
                    pass

    if browser is not None:
        ok = await _crawl(browser, own=False)
    else:
        async with _playwright() as pw:
            ok = await _crawl(await _launch(pw), own=True)
    # Every site gets read_quality, including those that ended before the crawl (wall, parked,
    # directory, social, robots), so "nothing was read" is visible, not inferred from a missing key.
    if not r.read_quality:
        r.read_quality = read_quality_of(r.pages_read, lid_absent=_FT_WARNED)
    if not ok:
        return r
    widget_signs.settle(r)
    # The locale-route signal is the server's answer and keeps english_only; the dead-control
    # signal is this client's and goes to MT_ERROR.
    route_was_english = ROUTE_ENGLISH_NOTE in r.note
    control_dead = CONTROL_DEAD_NOTE in r.note
    r.classification = classification_for(r.evidence, r.machine_translation,
                            route_was_english=route_was_english, control_dead=control_dead,
                            advertised_roots=advertised)
    # and which rules decided it, on the same inputs
    r.rules = classification_rules(r.evidence, r.machine_translation,
                            route_was_english=route_was_english, control_dead=control_dead,
                            advertised_roots=advertised)
    r.criteria = criteria_for(r)
    # Languages of the COUNTED evidence only (rule 17 rejects mirrored front doors); rejected ones
    # remain in evidence.
    r.languages = sorted({_ev_lang(e) for e in counted_evidence(r.evidence, r.machine_translation)
                          if _ev_lang(e)})
    # The two axes, derived once and stored, so a stored row holds the reading and cannot be
    # re-derived differently after the site changes.
    for e in r.evidence:
        e.authorship = authorship_of(e, r.machine_translation)
        e.sufficiency = sufficiency_of(e)
    r.authorship = authorship_summary(r.evidence, r.machine_translation,
                                      control_unnamed=control_unnamed)
    r.sufficiency = sufficiency_summary(counted_evidence(r.evidence, r.machine_translation),
                                        advertised)
    r.by_language = language_summary(r.evidence, r.machine_translation)
    # LAST, after every field a class depends on: English is reported, nothing is derived from it.
    _report_english(r, english_ev)
    return r


#
# Families that say nothing about the site: the driver died, the connection dropped, or the clock
# ran out under load. HTTP families, bot walls, robots, no_dns, parked and directory rows are the
# site answering or established facts; not retried. `no_page_any_driver` is excluded: a fourth
# driver past AUDIT_MAX_ATTEMPTS would break the run's own stop rule (tests/test_engineering.py).
RETRY_PASS_KINDS = ('connection_closed', 'protocol_error', 'timeout')
# Two, not the run's concurrency: rereading at the load that caused the failure reproduces it.
RETRY_PASS_CONCURRENCY = 2
# Written onto every row the pass touched, so a store shows which rows were offered it.
RETRY_PASS_NOTE = 'retried on a fresh browser'
# Timed-out rows are reread on a doubled clock; the run's own clock recovers almost none.
# `connection_closed` and `protocol_error` fail in seconds and keep the run's clock.
RETRY_PASS_SLOW_KINDS = ('timeout',)
RETRY_PASS_CLOCK_FACTOR = 2
# Capped at 600 s, the single-site ceiling past which a site is gone.
RETRY_PASS_CLOCK_CAP = 600.0


# ---------------------------------------------------------- storing a reading and judging it again


def _audit_extras(timeout, respect_robots, escalate=True):
    """The arguments `_audit_async` only needs when they are not at their default.

    Passed only when non-default, so an ordinary call keeps the original five arguments.
    """
    extra = {}
    if not respect_robots:
        extra['respect_robots'] = False
    if not escalate:
        extra['escalate'] = False
    if timeout:
        # Set BACK from the caller's cancel so the audit can judge and return what it read.
        extra['deadline'] = _clock() + timeout - min(AUDIT_GRACE, timeout / 4.0)
    return extra


# Optional capture store, one appended JSON line per site (gzip by path), so killed runs keep work
# and a site that later changes can be re-judged as it was. Off by default.
class StoreWriteFailed(OSError):
    """The capture store could not be written. An infrastructure failure and never a classification, so
    a full disk does not turn every remaining site into an `unreachable` row."""


def probe_store(path):
    """Open the store for append once, before any browser starts, so a path that cannot take
    the run fails at once."""
    try:
        opener = (lambda: gzip.open(path, 'at', encoding='utf-8')) if str(path).endswith('.gz') \
            else (lambda: open(path, 'a', encoding='utf-8'))
        with opener():
            pass
    except OSError as e:
        raise StoreWriteFailed('the store path %s cannot be written: %s' % (path, e)) from e


def _store_result(path, r):
    """Append one JSON line recording this audit and every page it read."""
    line = json.dumps(r.to_dict(with_pages=True), ensure_ascii=False)
    opener = (lambda: gzip.open(path, 'at', encoding='utf-8')) if str(path).endswith('.gz') \
        else (lambda: open(path, 'a', encoding='utf-8'))
    try:
        with opener() as fh:
            fh.write(line + '\n')
    except OSError as e:
        raise StoreWriteFailed('the store stopped taking writes at %s: %s' % (path, e)) from e


#
# `rejudge` re-runs the Judgment over stored pages offline with the same functions as the live
# audit (`languages_in`, `_boilerplate`, `counted_evidence`, `classification_for`, ...); a second
# copy of a rule could give a different answer. Unreproducible steps are named in `unreproducible`.
# Older rows may have `browser_rendered_text`, which is ignored (both sides read `_page_text`).
REJUDGE_SERVER_CONFIRMATION = 'server_html_confirmation'
REJUDGE_CLICKED_CONTROLS = 'clicked_language_controls'
REJUDGE_ROUTE_PROBE = 'locale_route_probe'
REJUDGE_PAGE_ORIGIN = 'page_origin'
REJUDGE_ESCALATION = 'escalation'
REJUDGE_NO_PAGES = 'no_pages_stored'
REJUDGE_LIMITS = {
    REJUDGE_SERVER_CONFIRMATION: (
        'The decisive authored-against-widget test fetches the same address with no JavaScript and '
        "asks whether the language is in the server's response. A stored page is the RENDERED DOM, "
        "which a client-side widget has already written into, so the test cannot be re-run from it. "
        '`server_html` and `server_plugin` are carried forward from the stored evidence for the '
        'same address and language, and are not re-derived.'),
    REJUDGE_CLICKED_CONTROLS: (
        'A control with no href is found by clicking it in a browser and reading what the page says '
        'afterwards. Nothing about that is in a stored document. Rule 16 is re-derived from the '
        'stored note, where the live audit recorded it. Any `language_control` evidence in '
        'the record is carried forward unchanged, and a control the live crawl did not reach cannot '
        'be found here.'),
    REJUDGE_ROUTE_PROBE: (
        'Rule 15 asks whether a route the site advertises comes back in English, and the crawl does '
        'not store a page that came back identical to the home page, so the answer is not in the '
        'capture. It is taken from the stored note, which is where the live audit recorded it.'),
    REJUDGE_PAGE_ORIGIN: (
        'Whether a page came from the sitemap or from a link is not stored, so the '
        '"evidence only from sitemap-sourced pages" note cannot be re-derived. It changes no class.'),
    REJUDGE_ESCALATION: (
        'A live audit about to assert an absence on a thin read keeps reading: it takes the routes '
        'a first pass skips and judges again. The pages that pass would fetch are not in the '
        'capture, because the crawl that wrote it did not fetch them, so no re-judge of a stored '
        'record can escalate. `read_quality` is carried forward from the record rather than '
        're-derived, and a re-judged `english_only` therefore rests on exactly the search the '
        'original run made and on no more.'),
    REJUDGE_NO_PAGES: (
        'The record holds no page HTML, so there was nothing to re-read. The stored classification and '
        'rules are carried forward; this is what an unreachable site looks like in a store.'),
}


# Stores written before 0.3.0 name these fields with the older word; they read under the current names.
_OLD_FIELD_NAMES = {'verdict': 'classification', 'human_verdict': 'human_classification',
                    'machine_verdict': 'machine_classification',
                    'clean_room_verdict': 'clean_room_classification'}


def _current_keys(rec):
    """A stored record with any older field name renamed to the current one."""
    if isinstance(rec, dict):
        for old, new in _OLD_FIELD_NAMES.items():
            if old in rec and new not in rec:
                rec[new] = rec.pop(old)
    return rec


def read_store(path):
    """Every record in a store file, in the order it was written. A path ending .gz is read
    compressed, the same way `_store_result` writes it.

    A store is written one line per site and a hard kill cuts the last line mid-write, so the
    one unparseable line this tolerates is the FINAL one, with a warning naming it; the same
    goes for a gzip member the kill cut short. A bad line with good lines after it is
    corruption, not a kill, and still raises.
    """
    opener = (lambda: gzip.open(path, 'rt', encoding='utf-8')) if str(path).endswith('.gz') \
        else (lambda: open(path, 'r', encoding='utf-8'))
    pending = None                     # the previous line, held one step so the tail is known
    pending_no = 0
    n = 0
    truncated = False
    with opener() as fh:
        while True:
            try:
                line = fh.readline()
            except (EOFError, OSError):
                if pending is None:
                    raise              # nothing whole was read; this is not a cut store
                truncated = True       # a gzip member the kill cut short
                line = ""
            if not line:
                break
            n += 1
            line = line.strip()
            if not line:
                continue
            if pending is not None:
                yield _current_keys(json.loads(pending))
            pending, pending_no = line, n
    if pending is not None:
        try:
            yield _current_keys(json.loads(pending))
        except ValueError:
            if pending_no == 1:
                raise              # a file whose only line is unparseable is not a cut store
            truncated = True
    if truncated:
        warnings.warn(
            "the store's last record was cut off mid-write, which is what a hard kill leaves; "
            "every whole record before it was read. Re-run the address of the missing record "
            "or resume the run that wrote it.", RuntimeWarning, stacklevel=2)


def _stored_record(path, url=None):
    """One record out of a store file: the one for `url`, or the only one there is.

    The LAST matching row: the store appends, so a site audited twice has its latest reading last.
    """
    want = ((url if url.startswith('http') else 'https://' + url).rstrip('/').lower()
            if url else None)
    count = 0
    hit = first = None
    for rec in read_store(path):
        count += 1
        if want:
            if str(rec.get('url', '')).rstrip('/').lower() == want:
                hit = rec
        elif count == 1:
            first = rec
        else:
            first = None
    if want:
        if hit is None:
            raise KeyError(f'{url} is not in {path} ({count} records)')
        return hit
    if count != 1:
        raise ValueError(f'{path} holds {count} records, so a url is needed to choose one')
    return first


def _without_notes(note, drop):
    """A note with the given generated sentences taken out, separators tidied."""
    for n in drop:
        note = note.replace('; ' + n, '').replace(n + '; ', '').replace(' ' + n, '').replace(n, '')
    return note.strip(' ;')


def rejudge(record, url=None):
    """Judge a stored capture again, over the pages it holds, without touching the network.

    `record` is a stored record (dict) or a store-file path, with `url` naming the record. Returns a
    Result shaped like a live audit's; `unreproducible` lists live steps a capture cannot carry (see
    REJUDGE_LIMITS). Uses the same detection and judgment as the live audit, so a rule change can
    be evaluated over a stored run in seconds.

        from langaccess import rejudge
        r = rejudge('run.jsonl', 'https://example.org/')
    """
    rec = record if isinstance(record, dict) else _stored_record(record, url)
    pages = dict(rec.get('pages') or {})
    stored_ev = list(rec.get('evidence') or [])
    # Copied from the record: the address the run was given belongs to the capture and the join
    # needs it. Empty on captures predating the field.
    r = Result(url=str(rec.get('url', '')), requested_url=str(rec.get('requested_url', '')))
    # Capturing build copied, judging build recorded; see `judged_at` / `judged_version` on
    # `Result`.
    r.audited_at = rec.get('audited_at', '')
    r.tool_version = rec.get('tool_version', '')
    r.tool_build = str(rec.get('tool_build', '') or '')
    r.judged_at = _utc_now()
    r.judged_version = _tool_version()
    r.judged_build = build_id()
    r.note = rec.get('note', '')
    r.pages_read = int(rec.get('pages_read') or 0)
    # Copied, not re-derived: the search cannot be repeated from bytes. Older records take the
    # clock flag from the note.
    r.read_quality = dict(rec.get('read_quality') or {}) or read_quality_of(
        r.pages_read, clock_exhausted='cut short by the time budget' in r.note)
    r.unreproducible = [REJUDGE_SERVER_CONFIRMATION, REJUDGE_CLICKED_CONTROLS,
                        REJUDGE_ROUTE_PROBE, REJUDGE_PAGE_ORIGIN, REJUDGE_ESCALATION]

    r.sector = str(rec.get('sector', '') or '')
    if not pages:
        # Nothing read, nothing to re-read: copy the stored classification and rules.
        r.classification = rec.get('classification', 'unreachable')
        r.rules = list(rec.get('rules') or [])
        r.machine_translation = rec.get('machine_translation', '')
        r.unreproducible = [REJUDGE_NO_PAGES]
        return r
    # Notes this re-judge computes again are taken off first, so a note an older build wrote and the
    # current rules would not write does not survive.
    r.note = _without_notes(r.note, (INJECTED_NOTE, WEGLOT_GONE_NOTE, GOOGLE_RUNTIME_ONLY_NOTE,
                                     GOOGLE_META_ONLY_NOTE))

    home_key = r.url.rstrip('/').lower()
    home_url = home_html = None
    for u, h in pages.items():
        if u.rstrip('/').lower() == home_key:
            home_url, home_html = u, h
            break
    if home_html is None:
        # record's address not among stored pages: the first page written is the home read
        home_url, home_html = next(iter(pages.items()))
        home_key = home_url.rstrip('/').lower()

    # Scan every stored page, home first, as the live crawl does.
    r.machine_translation = widget_name(home_html, r.url, also=(r.requested_url,))
    if not r.machine_translation:
        for u, h in pages.items():
            if u.rstrip('/').lower() == home_key:
                continue
            if _other_unit_host(r.url, u):
                continue
            r.machine_translation = widget_name(h, r.url, also=(r.requested_url,))
            if r.machine_translation:
                break
    # Ownership fingerprints test the site's front-door address on every page, so a subdomain
    # interior answers as the door does.
    control_unnamed = any(unnamed_control(h) for h in pages.values())
    # `page.content()` is what the live audit read the menu off, so this reproduces exactly.
    r.switcher_languages, r.switcher_unresolved = switcher_languages(home_html)
    # Declared page language is in the stored bytes, so it reproduces exactly; taken on every
    # page because the other-language page is usually not the front door.
    r.lang_declared = {u: page_language(h) for u, h in pages.items()}
    # Re-read, not copied, and not unreproducible: alternates are in the markup and
    # `_same_site` needs only them and the record's address.
    r.declared_off_site = dict(declared_languages(home_html, r.url)[3])
    site_names = _site_names(home_html)

    read_pages = []
    quoted_ev, quoted_seen = [], set()
    for u, h in pages.items():
        feedless = _without_feeds(h)
        main_txt = _page_text(h, feedless=feedless)
        read_pages.append({'url': u, 'main': main_txt,
                           'home': u.rstrip('/').lower() == home_key})
        _collect_testimonials(quoted_ev, quoted_seen, u, h, exclude=site_names,
                              page_text=main_txt, feedless=feedless)
    boiler = _boilerplate([p['main'] for p in read_pages])
    home_ev, rest_ev, eng_ev = [], [], []
    injected = False
    for p in read_pages:
        body = _drop_boilerplate(p['main'], boiler, p['url'], home=p['home'])
        if not body:
            continue
        spam = _injected(p['main'])          # see INJECT_TERMS
        injected = injected or spam
        for lg in languages_in(body, exclude=site_names, script_words=True):
            cov = language_coverage(body, lg)
            if lg == ENGLISH:
                eng_ev.append(_english_evidence(p['url'], body, cov, home=p['home']))
            elif spam or _injected_quote(body, lg):
                injected = True
                continue
            elif p['home']:
                q = _quote(body, lg)
                home_ev.append(Evidence(
                    'inline_text', p['url'], q, lg,
                    sufficiency=(SUFF_PAGE if _is_page(body, cov, lg) else SUFF_NOTICE),
                    rules=_evidence_rules(lg, 'inline_text', home=True),
                    reach=reach_of(body, q)))
            else:
                kind = 'translated_page' if _is_page(body, cov, lg) else 'inline_text'
                q = _quote(body, lg)
                rest_ev.append(Evidence(
                    kind, p['url'], q, lg,
                    sufficiency=(SUFF_PAGE if kind == 'translated_page' else SUFF_NOTICE),
                    rules=_evidence_rules(lg, kind, home=False),
                    reach=reach_of(body, q)))

    # Copy server confirmation from the stored evidence, keyed on (address, language).
    prior = {}
    for e in stored_ev:
        prior.setdefault((_ev_url(e).rstrip('/').lower(), _ev_lang(e)), e)
    for e in home_ev + rest_ev:
        was = prior.get((e.url.rstrip('/').lower(), e.language))
        if was is not None:
            e.server_html = _ev_server(was)
            e.server_plugin = _ev_plugin(was)
    if CMS_RX.search(home_html):
        for e in home_ev:
            e.server_plugin = True

    # plugin marker and clicked controls go after home-page writing, before interior pages
    mid = []
    plugin = CMS_RX.search(home_html)
    plugin_url = home_url
    if not plugin:
        # a stored interior page with the marker counts too
        for u, h in pages.items():
            if u.rstrip('/').lower() == home_key:
                continue
            plugin = CMS_RX.search(h)
            if plugin:
                plugin_url = u
                break
    if plugin:
        mid.append(Evidence('translation_plugin', plugin_url, plugin.group(0)[:40], rules=[11]))
    for e in stored_ev:
        if _ev_mech(e) != 'language_control':
            continue
        lg = _ev_lang(e)
        if lg and _control_left_site(home_url, _ev_url(e)):
            # an older capture that did not set this aside: same reading, same words as live
            mid.append(Evidence('language_control', _ev_url(e),
                                CONTROL_OFF_SITE_QUOTE % 'a language control', ''))
            continue
        # The fallback derives rules from the LANGUAGE, so only for entries naming one.
        mid.append(Evidence('language_control', _ev_url(e), _ev_quote(e), lg,
                            server_html=_ev_server(e), server_plugin=_ev_plugin(e),
                            rules=list(_ev_recorded(e, 'rules') or
                                       (_evidence_rules(lg, 'language_control') if lg else []))))
    # Quoted containers of every stored page, counted by nothing. Last, because the hand-coding
    # queue prints the first three rows and an uncounted quotation must not displace a finding.
    r.evidence = home_ev + mid + rest_ev + quoted_ev
    if injected and INJECTED_NOTE not in r.note:
        r.note = (r.note + '; ' if r.note else '') + INJECTED_NOTE
    if r.machine_translation in ('Weglot', 'Google Translate'):
        widget_signs = _SiteWidgetSigns()
        for h in pages.values():
            widget_signs.see(h, served='read with a plain HTTP fetch' in r.note)
        widget_signs.settle(r)
    # A control that led to Google's proxy named Google in the live audit, and nothing in the
    # stored pages says so; the live audit's note does.
    if not r.machine_translation and GOOGLE_PROXY_NOTE in r.note:
        r.machine_translation = 'Google Translate'

    # Routes the site ADVERTISES, from the stored home page; guesses never count, so deep=False.
    guessed = set()
    routes = _routes(home_html, home_url, deep=False, guessed=guessed)
    advertised = len({u.rstrip('/').lower() for u in routes
                      if u.rstrip('/').lower() not in guessed and LOCALE_ROOT.search(u)})
    route_was_english = ROUTE_ENGLISH_NOTE in r.note
    control_dead = CONTROL_DEAD_NOTE in r.note

    r.classification = classification_for(r.evidence, r.machine_translation,
                            route_was_english=route_was_english, control_dead=control_dead,
                            advertised_roots=advertised)
    r.rules = classification_rules(r.evidence, r.machine_translation,
                            route_was_english=route_was_english, control_dead=control_dead,
                            advertised_roots=advertised)
    r.criteria = criteria_for(r)
    r.languages = sorted({_ev_lang(e) for e in counted_evidence(r.evidence, r.machine_translation)
                          if _ev_lang(e)})
    for e in r.evidence:
        e.authorship = authorship_of(e, r.machine_translation)
        e.sufficiency = sufficiency_of(e)
    r.authorship = authorship_summary(r.evidence, r.machine_translation,
                                      control_unnamed=control_unnamed)
    r.sufficiency = sufficiency_summary(counted_evidence(r.evidence, r.machine_translation),
                                        advertised)
    r.by_language = language_summary(r.evidence, r.machine_translation)
    _report_english(r, eng_ev)
    return r


def rejudge_store(path, urls=None):
    """Every record in a store file, judged again. `urls`, when given, selects which.

    A site is selected by the address it was given as or the one it redirected to, since a
    redirected site was never found by its own name. A resumed run can write a site twice; its last
    row is the one judged, once.
    """
    def key(u):
        u = str(u or '').strip().lower()
        return (u if u.startswith('http') else 'https://' + u).rstrip('/')

    want = {key(u) for u in urls} if urls else None
    order, pos, last_idx = [], {}, {}
    for idx, rec in enumerate(read_store(path)):
        if not isinstance(rec, dict):
            continue
        names = {key(rec.get('url')), key(rec.get('requested_url'))} - {key('')}
        if want is not None and not names & want:
            continue
        k = key(rec.get('requested_url') or rec.get('url')) or f'\x00{idx}'
        if k not in pos:
            pos[k] = len(order)
            order.append(k)
        last_idx[k] = idx
    if not order:
        return []
    slot_for_idx = {last_idx[k]: pos[k] for k in order}
    out = [None] * len(order)
    for idx, rec in enumerate(read_store(path)):
        slot = slot_for_idx.get(idx)
        if slot is not None:
            out[slot] = rejudge(rec)
    return out


# ---------------------------------------------------------------- batches, failures and acceptance


#
# A failed read's note includes the exception message, not just its class: Playwright raises one
# class for every network condition. Trimmed of the `Page.goto: ` call prefix and the
# ` at <address>` suffix, and bounded, because notes are read in terminals and table cells.
ERROR_NOTE_CHARS = 80
# The API call prefix (`Page.goto: `): where the read was, not what went wrong.
_PW_CALL_RX = re.compile(r'^[A-Za-z][A-Za-z0-9]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+:\s*')
# A Chromium network code, and the address it was reported for, which is the address being audited.
_NET_ERR_RX = re.compile(r'^(net::[A-Z0-9_]+)\b')


def _error_note(exc, limit=ERROR_NOTE_CHARS):
    """What an exception is called on a Result: `Error: net::ERR_HTTP2_PROTOCOL_ERROR`.

    The class comes first, matching earlier notes in stored captures; an exception with no
    message answers with the class alone.
    """
    first = str(exc or '').strip().splitlines()
    msg = _PW_CALL_RX.sub('', first[0].strip()) if first else ''
    code = _NET_ERR_RX.match(msg)
    if code:
        msg = code.group(1)
    msg = msg[:limit].strip()
    return f'{type(exc).__name__}: {msg}' if msg else type(exc).__name__


def audit(url, max_pages=6, deep=False, timeout=None, keep_pages=False, *,
          block_private_hosts=False, respect_robots=True, store=None, escalate=True):
    """The blocking form of `audit_async`, for a script or a notebook.

    When an event loop is already running (a notebook), the audit runs in a helper thread with its
    own loop, since `asyncio.run` would raise there.
    """
    args = (url, max_pages, deep, timeout, keep_pages)
    kw = {'block_private_hosts': block_private_hosts, 'respect_robots': respect_robots,
          'store': store, 'escalate': escalate}
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(audit_async(*args, **kw))
    import concurrent.futures
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(lambda: asyncio.run(audit_async(*args, **kw))).result()


def _failed(url, note):
    """A site that could not be audited is a result, not a hole in the batch."""
    # Kept long enough that a written-off note's prefix does not push out the cause
    # `failure_kind` reads.
    r = Result(url=url, requested_url=url, note=note[:600])
    r.read_quality = read_quality_of(0, clock_exhausted=note.startswith('timed out'))
    r.audited_at = r.judged_at = _utc_now()
    r.tool_version = r.judged_version = _tool_version()
    r.tool_build = r.judged_build = build_id()
    return r


# Why a site was not read, in a closed vocabulary. The note interpolates details, so one failure
# appears as many strings. Derived from the note, not stored, so it works on old captures; no rule
# reads it. Not a severity scale. `robots_disallow` and `directory_profile` say nothing about the
# site and must never be folded into `english_only` (LIMITATIONS.md). `no_page_any_driver` is where
# site and crawler cannot be separated, so it is tested before the inherited text.
# `protocol_error` and `connection_closed` are transport failures below HTTP, not `bot_wall` or
# `empty_body`; a fresh browser answers them.
FAILURE_KINDS = ('no_dns', 'robots_disallow', 'directory_profile', 'parked_domain',
                 'hijacked_domain', 'bot_wall',
                 'http_403', 'http_404', 'http_status', 'timeout', 'protocol_error',
                 'connection_closed', 'empty_body', 'malformed_address', 'no_page_any_driver',
                 'unspecified_error', 'other')

# The fragment `written_off` writes into the note, named once so the note and the pattern that reads
# it cannot drift apart.
DEAD_DRIVER_NOTE = 'attempts across as many browser drivers'

# Written where the resolver says the host does not exist: a fact about the organization, not the
# crawl.
NO_DNS_NOTE = 'the domain does not resolve'

# Ordered: the first match wins, so named mechanisms precede catch-alls. `unspecified_error` is
# near last because `Error (home read retried once)` would swallow every entry above it.
_FAILURE_PATTERNS = (
    # FIRST, and before `no_page_any_driver`: a dead domain is also read by every driver and
    # would otherwise be classed by the driver note it has beside this one.
    ('no_dns', re.compile(re.escape(NO_DNS_NOTE), re.I)),
    ('no_page_any_driver', re.compile(re.escape(DEAD_DRIVER_NOTE), re.I)),
    ('robots_disallow', re.compile(r'robots\.txt', re.I)),
    ('directory_profile', re.compile(r'directory profile|social media page', re.I)),
    # With `directory_profile`: the address was never the organization's website (rule 2).
    ('parked_domain', re.compile(r'parked or expired domain', re.I)),
    ('hijacked_domain', re.compile(r'home page of gambling or pharmacy advertising', re.I)),
    ('bot_wall', re.compile(r'bot wall|captcha|cloudflare|challenge page', re.I)),
    ('malformed_address', re.compile(r'invalid\s+\S*\s*url|malformed', re.I)),
    ('empty_body', re.compile(r'empty body', re.I)),
    # Transport failures, tested before `unspecified_error`, since they also contain `Error`.
    # net::ERR_NAME_NOT_RESOLVED is NOT `no_dns`: that needs the resolver's own answer
    # (`_resolves`, NO_DNS_NOTE).
    ('protocol_error', re.compile(r'net::ERR_(?:HTTP2_PROTOCOL_ERROR|EMPTY_RESPONSE)\b', re.I)),
    ('connection_closed', re.compile(r'net::ERR_CONNECTION_CLOSED\b|\bconnection closed\b', re.I)),
    # `timed[ _]out` and not `timed out`: Chromium spells it net::ERR_CONNECTION_TIMED_OUT.
    ('timeout', re.compile(r'\btimeout|timed[ _]out\b', re.I)),
    ('http_403', re.compile(r'\bHTTP 403\b')),
    ('http_404', re.compile(r'\bHTTP 404\b')),
    ('http_status', re.compile(r'\bHTTP [1-5]\d\d\b')),
    ('unspecified_error', re.compile(r'\bError\b|Error\s*\(')),
)


# A note proving the host answered (HTTP status, bot wall, robots.txt), so the DNS question is moot.
_REACHED_RX = re.compile(r'HTTP\s+\d{3}|bot wall|captcha|cloudflare|challenge page|robots\.txt',
                         re.I)


def _reached_the_host(note):
    return bool(_REACHED_RX.search(str(note or '')))


def failure_kind(result):
    """Which of `FAILURE_KINDS` says why this site was not read, or '' where it WAS read.

    Takes a `Result`, a stored record dict, or the note string. '' is not a kind, so a read site
    never falls into a failure family.
    """
    if isinstance(result, str):
        classification, note = 'unreachable', result
    elif isinstance(result, dict):
        classification, note = result.get('classification') or '', result.get('note') or ''
    else:
        classification, note = getattr(result, 'classification', '') or '', getattr(result, 'note', '') or ''
    if classification and classification != 'unreachable':
        return ''
    for kind, rx in _FAILURE_PATTERNS:
        if rx.search(note):
            return kind
    return 'other'


#
# What dies in a long run is the pipe to the Playwright node driver, and relaunching Chromium
# through that dead connection cannot repair it: every later site reads empty in under a second.
# So the list is read in BATCHES, each in its own `async_playwright()`, and a WATCHDOG tears a
# batch down on a run of no-page results faster than a read can be taken (timed per site, not as
# the gap between results).
AUDIT_BATCH = 40
# Watchdog: no page, under DEAD_SECONDS, DEAD_STREAK times in a row. Six, because a run of dead
# domains produces this shape too and a false teardown loses the sites in flight.
DEAD_SECONDS = 2.0
DEAD_STREAK = 6
# No streak for zero-page timeouts: it would fire on clustered slow but live sites; the next batch
# boundary repairs a hanging driver.
# Drivers a site is offered before it is written off; also barren torn batches in a row that end
# the run (three drivers reading nothing is a broken machine).
AUDIT_MAX_ATTEMPTS = 3
# Notes of a pre-crawl stop by rule: fast and empty like a dead driver, so excluded from the
# streak, since a sorted input list can cluster directory, social and parked hosts.
_PRE_CRAWL_STOP = ("not the organization's own website",
                   'robots.txt disallowed the home page')


def _stopped_before_crawl(r):
    """A site the audit stopped on by rule before it read any page: a social profile, a
    third-party directory listing, a parked, expired or hijacked domain (rules 1 and 2, which leave
    a rule on the Result), or a home the host's robots.txt put off limits (which leaves a note)."""
    return bool(getattr(r, 'rules', None)) or any(m in (r.note or '') for m in _PRE_CRAWL_STOP)


#
# Compares a run's depth with a quiet machine's, so a contended run flags itself instead of reading
# as an accuracy drop. The share of sites on an insufficient search catches partial degradation.
CAPTURE_MIN_MEDIAN_PAGES = 4
CAPTURE_MAX_THIN_SHARE = 0.25

# Seconds before every page fetch; zero by default. Paid from the site's clock, so raise --timeout
# by about the delay times the page budget (the CLI warns).
PAGE_DELAY = 0.0
# The minimum delay the CLI applies when a run is told to fetch what robots.txt disallows, so the
# override does not also load the host heavily.
IGNORE_ROBOTS_MIN_DELAY = 1.0


def set_page_delay(seconds):
    """Set the pause before each page fetch, in seconds. Returns what it was."""
    global PAGE_DELAY
    was, PAGE_DELAY = PAGE_DELAY, max(0.0, float(seconds or 0))
    return was


def set_acceptance(min_median_pages=None, max_thin_share=None):
    """Move the run-level acceptance thresholds. Returns what they were.

    `capture_acceptance` reports the values it applied, so a relaxed gate shows in the result.
    """
    global CAPTURE_MIN_MEDIAN_PAGES, CAPTURE_MAX_THIN_SHARE
    was = (CAPTURE_MIN_MEDIAN_PAGES, CAPTURE_MAX_THIN_SHARE)
    if min_median_pages is not None:
        CAPTURE_MIN_MEDIAN_PAGES = int(min_median_pages)
    if max_thin_share is not None:
        CAPTURE_MAX_THIN_SHARE = float(max_thin_share)
    return was


def capture_acceptance(results):
    """Is this run's reading good enough to compare with another run's?

    Measured over sites that produced a reading. `accepted` is False when the median site read fewer
    than CAPTURE_MIN_MEDIAN_PAGES pages or more than CAPTURE_MAX_THIN_SHARE depend on a search
    `read_quality_of` calls insufficient. A statement about the RUN, not any one site.
    """
    got = [dict(r.read_quality or {}) if not isinstance(r, dict) else dict(r.get('read_quality') or {})
           for r in results]
    pages = [int(q.get('pages_read') or 0) for q in got]
    read = [q for q, p in zip(got, pages) if p > 0]
    n = len(read)
    if not n:
        return {'sites': len(got), 'read': 0, 'median_pages': 0, 'thin': 0, 'thin_share': 0.0,
                'accepted': False, 'why': 'no site in this run produced a reading',
                'min_median_pages': CAPTURE_MIN_MEDIAN_PAGES,
                'max_thin_share': CAPTURE_MAX_THIN_SHARE}
    depths = sorted(int(q.get('pages_read') or 0) for q in read)
    median = depths[n // 2] if n % 2 else (depths[n // 2 - 1] + depths[n // 2]) / 2.0
    thin = sum(1 for q in read if not q.get('sufficient', True))
    share = float(thin) / n
    why = []
    if median < CAPTURE_MIN_MEDIAN_PAGES:
        why.append('the median site read %g pages, under the floor of %d'
                   % (median, CAPTURE_MIN_MEDIAN_PAGES))
    if share > CAPTURE_MAX_THIN_SHARE:
        why.append('%.1f%% of the sites that were read rest on a search too thin to support an '
                   'absence claim, over the ceiling of %.0f%%'
                   % (100.0 * share, 100.0 * CAPTURE_MAX_THIN_SHARE))
    return {'sites': len(got), 'read': n, 'median_pages': median, 'thin': thin,
            'thin_share': share, 'accepted': not why,
            # the thresholds applied, so a pass on a lowered gate is legible in the result
            'min_median_pages': CAPTURE_MIN_MEDIAN_PAGES,
            'max_thin_share': CAPTURE_MAX_THIN_SHARE,
            'why': '; '.join(why) or 'the reading is as deep as this code gives on a quiet machine'}


def _retry_pass_eligible(result):
    """Whether this reading is one the end-of-batch pass reads again. See `RETRY_PASS_KINDS`."""
    return failure_kind(result) in RETRY_PASS_KINDS


def _retry_pass_clock(result, timeout):
    """The clock the pass gives this row: the run's own, doubled and capped for a timed-out site.

    `timeout` of None is a run with no per-site bound, and there is nothing to double.
    """
    if not timeout or failure_kind(result) not in RETRY_PASS_SLOW_KINDS:
        return timeout
    return min(timeout * RETRY_PASS_CLOCK_FACTOR, RETRY_PASS_CLOCK_CAP)


def _with_retry_pass_note(r):
    """The same Result, with `RETRY_PASS_NOTE` appended once."""
    note = r.note or ''
    if RETRY_PASS_NOTE not in note:
        r.note = (note + ' ' if note else '') + f'({RETRY_PASS_NOTE})'
    return r


# An error that names the browser, a page or a target going away: the shared browser is replaced
# for these, and not for a fault in one site's own content.
_BROWSER_GONE_RX = re.compile(r'TargetClosed|closed|disconnect|crash|went away|BrowserUnavailable', re.I)


async def audit_many_async(urls, concurrency=4, max_pages=6, deep=False, timeout=None,
                           keep_pages=False, *, block_private_hosts=False, respect_robots=True,
                           store=None, on_result=None, escalate=True, retain=True, sectors=None,
                           retry_pass=True, entry_only=False):
    """Audit a list of sites in batches, and return the results in the order given.

    Launches one Chromium per batch of `AUDIT_BATCH` sites, with a fresh context per site so
    cookies, storage and widget state never cross sites. `timeout` caps each site; a site that times
    out or raises comes back as a Result with the cause in its note. A pageless result faster than a
    read is held and retried on the next batch's driver, and after `AUDIT_MAX_ATTEMPTS` drivers is
    recorded as a FAILURE carrying its last note.

    `respect_robots`, `store` and `escalate` (ON) mean what they mean on `audit_async`; `store` gets
    a line for every attempted site, failures included. `on_result(index, result)` fires once per
    site as it settles. `retain=False` frees each reading after `store`/`on_result` and returns [].
    `retry_pass` (ON) rereads rows whose failure is in `RETRY_PASS_KINDS` once, on a fresh browser
    (clock doubled up to `RETRY_PASS_CLOCK_CAP` for timeouts); the reread replaces a row only if it
    read a page, and the row says `RETRY_PASS_NOTE` either way. A run failing `capture_acceptance`
    warns rather than raises, since its results are still real.
    """
    urls = list(urls)
    # Caller sectors, one per url, copied onto each Result; a short list leaves the sector empty.
    # `is not None`: a pandas Series or numpy array raises on a bare boolean test.
    sectors = list(sectors) if sectors is not None else None
    results = [None] * len(urls)
    attempts = [0] * len(urls)
    # Marker for a settled site whose Result was freed (retain=False).
    _settled = object()
    # Light per-site quality tally, kept whatever `retain` is, for the run-degradation warning.
    quality = []
    # One robots.txt per origin for the whole run. Set before the first task is created, so every
    # audit launched below inherits it; see `_BATCH_ROBOTS`.
    _robots_token = _BATCH_ROBOTS.set(_ROBOTS_CACHE)
    # and the reach (see `_ENTRY_ONLY`). Both are reset when the run returns.
    _entry_token = _ENTRY_ONLY.set(True) if entry_only else None

    def _reset_run_vars():
        _BATCH_ROBOTS.reset(_robots_token)
        if _entry_token is not None:
            _ENTRY_ONLY.reset(_entry_token)

    def settle(i, r):
        """Record one site's reading. Called exactly once per site, whatever produced the Result."""
        if sectors is not None and i < len(sectors):
            r.sector = sectors[i]
        if store:
            _store_result(store, r)
            if not keep_pages:
                r.pages = {}
        if on_result is not None:
            on_result(i, r)
        quality.append((r.classification, r.pages_read, r.read_quality))
        results[i] = r if retain else _settled

    def _finish():
        """The run's return value and its degradation warning. Without `retain` the warning is
        rebuilt from the quality tally and the list returned is empty."""
        _reset_run_vars()
        if retain:
            _warn_if_thin(results)
            return results
        _warn_if_thin([Result(url='', classification=v, pages_read=p, read_quality=q)
                       for v, p, q in quality])
        return []

    def written_off(i, r):
        """The Result for a site that answered nothing, too fast, on every driver it was offered.

        A failure, since a refusing site and a dead driver look the same by now; the last note is
        kept.
        """
        note = (f'no page, and back in under {DEAD_SECONDS:g}s, on {attempts[i]} '
                f'{DEAD_DRIVER_NOTE}: a site that answers nothing and a dead driver look the same '
                f'from here')
        if r is not None and r.note:
            note += f'. last attempt: {r.note}'
        return _failed(urls[i], note)

    async def read_again(rows):
        """One more reading of `rows` (index -> the batch's result), on a browser of their own.

        Opens its own `_playwright()`, so it repairs a dead driver, which `_fresh` cannot. Same
        pages and rules; only a timed-out row gets a longer clock (`_retry_pass_clock`). Returns
        index -> the reread where it read a page, else the batch's own; if no browser starts, the
        rows come back untouched.
        """
        out = dict(rows)
        try:
            async with _playwright() as pw:
                b = await _launch(pw)
                sem2 = asyncio.Semaphore(max(1, RETRY_PASS_CONCURRENCY))

                async def again(i):
                    async with sem2:
                        clock = _retry_pass_clock(rows[i], timeout)
                        try:
                            call = _audit_async(urls[i], max_pages, deep,
                                                keep_pages or bool(store), block_private_hosts,
                                                browser=b,
                                                **_audit_extras(clock, respect_robots,
                                                                escalate))
                            return i, await (asyncio.wait_for(call, clock) if clock else call)
                        except asyncio.TimeoutError:
                            return i, _failed(urls[i], f'timed out after {clock}s')
                        except Exception as e:
                            return i, _failed(urls[i], _error_note(e))

                tasks2 = [asyncio.ensure_future(again(i)) for i in sorted(rows)]
                try:
                    # `return_exceptions` keeps one raising site from affecting the rest
                    for got in await asyncio.gather(*tasks2, return_exceptions=True):
                        if isinstance(got, BaseException):
                            continue
                        i, r2 = got
                        if r2.pages_read > 0:
                            out[i] = r2
                finally:
                    for t in tasks2:
                        if not t.done():
                            t.cancel()
                    await asyncio.gather(*tasks2, return_exceptions=True)
                    try:
                        await b.close()
                    except BaseException:
                        pass
        except BrowserUnavailable:
            return dict(rows)
        return {i: _with_retry_pass_note(r) for i, r in out.items()}

    async def run_batch(chunk):
        """Read one chunk of indices inside ONE `async_playwright()`.

        Returns (indices to read again, was the batch torn down, how many sites it settled).
        """
        sem = asyncio.Semaphore(max(1, concurrency))
        held = {}                # index -> a result too fast and too empty to be believed yet
        later = {}               # index -> a failure the end-of-batch pass reads again
        settled = 0
        streak = 0
        torn = False

        def record(i, r):
            """Settle this reading now, or hold it for the end-of-batch pass.

            Held rather than settled twice, so `store` and `on_result` see one row per site.
            """
            if retry_pass and _retry_pass_eligible(r):
                later[i] = r
                return 0
            settle(i, r)
            return 1

        async with _playwright() as pw:
            state = {'b': await _launch(pw)}
            relaunching = asyncio.Lock()

            async def _fresh(dead):
                """Replace the shared browser, once, however many sites saw it die.

                Repairs a crashed browser but not a dead driver; the batch boundary repairs the
                driver.
                """
                async with relaunching:
                    if state['b'] is dead:
                        try:
                            await dead.close()
                        except BaseException:
                            pass
                        state['b'] = await _launch(pw)
                    return state['b']

            async def one(i):
                u = urls[i]
                async with sem:
                    attempts[i] += 1
                    began = _clock()
                    last = None
                    for attempt in (0, 1):
                        b = state['b']
                        try:
                            try:
                                alive = b.is_connected()
                            except Exception:
                                alive = False
                            if not alive:
                                b = await _fresh(b)
                            call = _audit_async(u, max_pages, deep, keep_pages or bool(store),
                                                block_private_hosts, browser=b,
                                                **_audit_extras(timeout, respect_robots,
                                                                escalate))
                            r = await (asyncio.wait_for(call, timeout) if timeout else call)
                            return i, r, (_clock() - began) < DEAD_SECONDS
                        except asyncio.TimeoutError:
                            return i, _failed(u, f'timed out after {timeout}s'), False
                        except Exception as e:
                            last = e
                            if attempt == 0:
                                # The browser is shared by every site here, so a failure that is its
                                # death gets one relaunch and one retry. Only its death: a fault in
                                # one site's content must not close the browser under the others.
                                try:
                                    gone = not b.is_connected()
                                except Exception:
                                    gone = True
                                gone = gone or bool(_BROWSER_GONE_RX.search(
                                    '%s %s' % (type(e).__name__, e)))
                                if gone:
                                    try:
                                        await _fresh(b)
                                    except Exception:
                                        pass
                                continue
                    return (i, _failed(u, f'{type(last).__name__}: {last}'),
                            (_clock() - began) < DEAD_SECONDS)

            tasks = [asyncio.ensure_future(one(i)) for i in chunk]
            try:
                # not `as_completed`, because the watchdog leaves the loop early and that would
                # abandon its wrapper coroutines unawaited
                pending = set(tasks)
                while pending and not torn:
                    done, pending = await asyncio.wait(pending,
                                                       return_when=asyncio.FIRST_COMPLETED)
                    for fut in done:
                        if fut.cancelled() or fut.exception() is not None:
                            continue          # never settled, so the run loop offers it again
                        i, r, quick = fut.result()
                        if r.pages_read == 0 and quick and not _stopped_before_crawl(r):
                            if attempts[i] < AUDIT_MAX_ATTEMPTS:
                                held[i] = r
                                streak += 1
                                if streak >= DEAD_STREAK:
                                    # the collapse: nothing read, and nothing slow enough to have
                                    # been read. Torn after the rest of `done` is recorded, so a
                                    # reading that finished in the same wake-up is kept.
                                    torn = True
                                continue
                            r = written_off(i, r)
                        streak = 0
                        settled += record(i, r)
            finally:
                for t in tasks:
                    if not t.done():
                        t.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                try:
                    await state['b'].close()
                except BaseException:
                    pass
        if not torn:
            # the batch ran to the end, so the held results were slow machinery and not a dead one
            for i in sorted(held):
                r = held[i] if attempts[i] < AUDIT_MAX_ATTEMPTS else written_off(i, held[i])
                settled += record(i, r)
            # Failures that say nothing about the site get one reading on a fresh browser. A torn
            # batch skips this: the machine was just shown to be broken.
            if later:
                for i, r in sorted((await read_again(later)).items()):
                    settle(i, r)
                    settled += 1
        elif later:
            # Settled as they stand, so a torn batch means the same for these rows as for the rest.
            for i, r in sorted(later.items()):
                settle(i, r)
                settled += 1
        return [i for i in chunk if results[i] is None], torn, settled

    queue = list(range(len(urls)))
    barren = 0
    while queue:
        chunk, queue = queue[:max(1, AUDIT_BATCH)], queue[max(1, AUDIT_BATCH):]
        again, torn, settled = await run_batch(chunk)
        # A site that has been through every driver it gets is written down here, so no site is
        # offered a batch forever.
        still = []
        for i in again:
            if attempts[i] >= AUDIT_MAX_ATTEMPTS:
                settle(i, _failed(
                    urls[i], f'not read: {attempts[i]} browser drivers were started for this site '
                             f'and none of them returned a reading'))
            else:
                still.append(i)
        again = still
        # Three barren torn batches in a row is a machine that cannot run a browser: record a
        # failure per remaining site and stop.
        barren = barren + 1 if (torn and not settled) else 0
        if barren >= AUDIT_MAX_ATTEMPTS:
            for i in again + queue:
                settle(i, _failed(
                    urls[i],
                    f'not read: {barren} browser drivers in a row read nothing at all, so the run '
                    f'was stopped here rather than recorded as empty readings'))
            return _finish()
        queue = again + queue
    return _finish()


def _warn_if_thin(results):
    """Warn when the run's reading is not deep enough to compare with another run's.

    Called when the run finishes, early returns included. See `capture_acceptance`.
    """
    got = capture_acceptance([r for r in results if r is not None])
    if not got['accepted']:
        warnings.warn(
            "this run's reading is not deep enough to be compared with another run's: %s. "
            '%d of %d sites produced a reading, median %g pages, %d of them on a search too thin '
            'to support an absence claim. See capture_acceptance and read_quality on each Result.'
            % (got['why'], got['read'], got['sites'], got['median_pages'], got['thin']),
            RuntimeWarning, stacklevel=2)
    return got


def audit_many(urls, concurrency=4, max_pages=6, deep=False, timeout=None, keep_pages=False, *,
               block_private_hosts=False, respect_robots=True, store=None, on_result=None,
               escalate=True, retain=True, sectors=None, retry_pass=True):
    """The blocking form of `audit_many_async`, for a script or a notebook.

    Same helper-thread fallback as `audit`. `on_result`, `retain` and `retry_pass` (ON) mean what
    they mean on `audit_many_async`.
    """
    def go():
        return asyncio.run(audit_many_async(urls, concurrency, max_pages, deep, timeout,
                                            keep_pages, block_private_hosts=block_private_hosts,
                                            respect_robots=respect_robots, store=store,
                                            on_result=on_result, escalate=escalate, retain=retain,
                                            sectors=sectors, retry_pass=retry_pass))
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return go()
    import concurrent.futures
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(go).result()


# Attached outside the class bodies so the deprecation is one deletable block. Read-only: writing
# the old name would set an attribute the audit never reads.
Result.provenance = property(_deprecated_provenance)
Evidence.provenance = property(_deprecated_provenance)
