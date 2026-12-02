# -*- coding: utf-8 -*-
"""Known-answer cases for widget readings on United States local government pages.

Each excerpt is stored page HTML cut to the element that decides the case. Positive cases are
paired with the negative they must not become, because a structural reading is only as good as the
case it refuses.
"""
from langaccess import core as LA


# --------------------------------------------------------------- the googtrans fragment link

# header language links, attributes on their own lines as served
CA_GOV = '''<a
          href="#googtrans(en|es)"
          lang="es"
          hreflang="es"
          translate="no"
          rel="alternate"
          class="underline cursor-pointer"
          >Español</a
        >
        <a
          href="#googtrans(en|ko)"
          lang="ko"
          hreflang="ko"
          translate="no"
          rel="alternate"
          class="underline cursor-pointer"
          >한국어</a
        >'''


def test_a_googtrans_fragment_link_names_the_google_element():
    assert LA.widget_name(CA_GOV, 'https://www.ca.gov/') == 'Google Translate'


def test_a_googtrans_link_back_to_english_offers_nothing():
    only_english = '<a href="#googtrans(en|en)">English</a>'
    assert LA.widget_name(only_english, 'https://www.ca.gov/') == ''


# --------------------------------------------------------------- the OpenCities language toolbar

FRESNO = ('<div class="toolbar-item toolbar-language notranslate toolbar-display-dropdown">'
          '<div class="no-js-element"> <ul> <li id="toolbar-language-option-en-us-noscript">'
          '<a href="https://www.fresnocountyca.gov/Home?oc_lang=en-US" class="lang-item lang-en-us" '
          'data-translate-to="en-us" lang="en-US">English</a></li>'
          '<li id="toolbar-language-option-es"><a href="https://www.fresnocountyca.gov/Home?oc_lang=es" '
          'class="lang-item lang-es" data-translate-to="es" lang="es">Español</a></li></ul></div></div>')


def test_the_opencities_toolbar_with_a_second_language_is_a_machine_translation():
    assert LA.widget_name(FRESNO, 'https://www.fresnocountyca.gov/Home') == 'OpenCities Translate'
    assert LA.WIDGET_KIND['OpenCities Translate'][0] == 'machine_translate'


def test_an_opencities_toolbar_listing_english_alone_offers_nothing():
    english_only = FRESNO.split('<li id="toolbar-language-option-es">')[0] + '</ul></div></div>'
    assert LA.widget_name(english_only, 'https://www.fresnocountyca.gov/Home') == ''


def test_oc_lang_without_the_toolbar_is_not_enough():
    # a query string anyone can write, outside the toolbar
    loose = '<a href="https://example.gov/page?oc_lang=es">Spanish</a>'
    assert LA.widget_name(loose, 'https://example.gov/') == ''


# --------------------------------------------------------------- the Google Language Translator plugin

OCEANA = ("<li id='switch_en'><a class='notranslate flag en united-states'>English</a></li>"
          "<li id='switch_es'><a class='notranslate flag es ESPAÑOL'>ESPAÑOL</a></li>"
          '<div id="google_language_translator"></div>')


def test_the_google_language_translator_mount_names_google_translate():
    assert LA.widget_name(OCEANA, 'https://oceana.mi.us/') == 'Google Translate'
    assert LA.MT_RX.search(OCEANA)


# --------------------------------------------------------------- the link written for an old domain

# WordPress writes the ampersand as &#038;
PANOLA = ('<a target="_blank" href="https://translate.google.com/translate?sl=en&#038;tl=es&#038;'
          'u=https://panolacoms.com">🌐En Español</a>')
# the template hands Google the site's former .org address
BANDERA = ('<a href="https://translate.google.com/translate?hl=en&amp;sl=auto&amp;tl=es&amp;'
           'u=http%3A%2F%2Fwww.banderacounty.org%2F"><span class="fa fa-arrow-right"></span>')


def test_an_entity_written_ampersand_does_not_hide_the_target():
    assert LA.widget_name(PANOLA, 'https://panolacoms.com/') == 'Google Translate'


def test_the_same_name_under_another_suffix_is_the_site_itself():
    assert LA.widget_name(BANDERA, 'https://www.banderacounty.gov/') == 'Google Translate'


def test_a_different_name_is_still_somebody_else():
    assert LA.widget_name(BANDERA, 'https://www.kerrcounty.gov/') == ''
    # three labels on either side is never compared by name
    assert not LA._same_name_other_suffix('https://co.bandera.tx.us/', 'https://bandera.org/')
    # a short name is too easy to share
    assert not LA._same_name_other_suffix('https://abc.gov/', 'https://abc.org/')


# --------------------------------------------------------------- a selector that is not the site's

# The OneTap accessibility plugin's language selector changes only the plugin's own panel, so it is
# not a language option.
ONETAP = ('<div role="button" aria-haspopup="listbox" class="onetap-languages" '
          'aria-label="Select language"> <div class="onetap-icon">')


def test_an_accessibility_panel_language_selector_is_not_a_widget():
    assert LA.widget_name(ONETAP, 'https://cubanm.gov/') == ''


# --------------------------------------------------------------- three more Google installs

# a municipal template's select and Google's own configuration tag
BERGMAN = ('<meta name="google-translate-customization" content="901b67349773adc7-6ebe3646a2b1f271-'
           'g72f83e31d94102b1-17">'
           '<select name="language" id="google_translate_languages" class="notranslate form-select '
           'form-select-sm w-auto mw-100" aria-label="Choose Language"><option value="" '
           'selected="selected">Choose Language...</option><option value="en">English</option>')
# the Drupal Google Translator module's switch
GEORGIA = ('<a id="block-ga-bloom-googletranslator" href="#" class="notranslate google-translator-switch '
           'header-utility-wide__language-selector" data-once="google-translate-disclaimer-init">')


def test_the_municipal_template_select_names_google_translate():
    assert LA.widget_name(BERGMAN, 'https://www.townofbergman.com/') == 'Google Translate'
    # either half alone is enough
    assert LA.widget_name(BERGMAN.split('<select')[0]) == 'Google Translate'
    assert LA.widget_name('<select' + BERGMAN.split('<select')[1]) == 'Google Translate'


def test_the_drupal_google_translator_switch_names_google_translate():
    assert LA.widget_name(GEORGIA, 'https://georgia.gov/') == 'Google Translate'


# --------------------------------------------------------------- OpenCities, the list loaded on open

# the button alone; the list loads when it is opened
GLENDORA = ('<div class="toolbar-item toolbar-language notranslate toolbar-display-dropdown">'
            '<button type="button" role="combobox" aria-controls="toolbar-language-drop-down" '
            'aria-expanded="false" class="toolbar-button toolbar-button-language js-element">'
            '<span id="toolbar-language-label" class="current-language">English</span></button>')


def test_the_opencities_button_without_its_list_is_still_the_toolbar():
    assert LA.widget_name(GLENDORA, 'https://www.cityofglendora.gov/Home') == 'OpenCities Translate'


def test_the_button_class_outside_the_toolbar_is_not_enough():
    assert LA.widget_name('<button class="toolbar-button-language">EN</button>') == ''


# --------------------------------------------------------------- the address that was requested

# the template hands Google the requested address, which redirects to the final one
COTTLE = ('<a href="https://translate.google.com/translate?sl=auto&amp;tl=es&amp;js=y&amp;prev=_t&amp;'
          'hl=en&amp;ie=UTF-8&amp;u=http%3A%2F%2Fwww.co.cottle.tx.us%2F&amp;edit-text=&amp;act=url">'
          'TRANSLATE</a>')


def test_a_link_to_the_requested_address_is_the_site_itself():
    assert LA.widget_name(COTTLE, 'https://www.cottlecountytx.gov/') == ''
    assert LA.widget_name(COTTLE, 'https://www.cottlecountytx.gov/',
                          also=('http://www.co.cottle.tx.us/',)) == 'Google Translate'


def test_the_rejudge_tests_the_requested_address_too():
    v = LA.rejudge({'url': 'https://www.cottlecountytx.gov/', 'requested_url': 'http://www.co.cottle.tx.us/',
                    'pages': {'https://www.cottlecountytx.gov/': '<html><body>' + COTTLE + '</body></html>'},
                    'pages_read': 1, 'sector': 'government'})
    assert v.machine_translation == 'Google Translate'


# --------------------------------------------------------------- the entry-point reading

def test_entry_only_is_a_parameter_of_both_audits_and_off_by_default():
    import inspect
    for fn in (LA.audit_async, LA.audit_many_async):
        assert inspect.signature(fn).parameters['entry_only'].default is False
    assert LA._ENTRY_ONLY.get() is False


# --------------------------------------------------------------- Recite Me, and its PDF tool

# the toolbar's loader, written inline
EUSTIS_LOADER = ' var serviceUrl = "//uswestapi.reciteme.com/asset/js?key="; var options = {};'
# the toolbar opened from the site's own link
DUTCHESS = "Recite.load({ enableButton: '.reciteme' });"
# the company's document remediation tool, which is not a toolbar
REMEDIATOR = '<script src="https://us.document-remediator.reciteme.com/fm/embed/0e499c7f.js"></script>'


def test_the_recite_me_toolbar_is_a_machine_translation():
    assert LA.widget_name(EUSTIS_LOADER) == 'Recite Me'
    assert LA.widget_name(DUTCHESS) == 'Recite Me'
    assert LA.WIDGET_KIND['Recite Me'][0] == 'machine_translate'


def test_the_recite_me_pdf_tool_is_not_the_toolbar():
    assert LA.widget_name(REMEDIATOR) == ''
    assert not LA.MT_RX.search(REMEDIATOR)


# --------------------------------------------------------------- the clicker

def test_the_opener_prefers_the_toggle_a_menu_declares():
    assert 'data-bs-toggle="dropdown"' in LA.OPENER_TOGGLE_SEL
    assert 'TOGGLE_SEL' not in LA._OPENER_JS


def test_a_landing_on_google_proxy_of_this_site_is_recognised():
    assert LA._own_google_proxy('https://chicoca.gov/',
                                'https://chicoca-gov.translate.goog/?_x_tr_sl=en&_x_tr_tl=es')
    assert not LA._own_google_proxy('https://chicoca.gov/',
                                    'https://www-example-org.translate.goog/?_x_tr_tl=es')


# --------------------------------------------------------------- an empty GTranslate wrapper

# a template's wrapper, never filled
TOWNWEB_EMPTY = '<div class="gtranslate_wrapper"></div>'
TOWNWEB_ROLE = '<div class="gtranslate_wrapper" role="region" aria-label="Language translator"></div>'


def test_an_empty_template_wrapper_is_not_a_gtranslate_install():
    assert LA.widget_name(TOWNWEB_EMPTY, 'https://kohlervillagewi.gov/') == ''
    assert LA.widget_name(TOWNWEB_ROLE, 'https://townofgoodman.com/') == ''


def test_a_real_install_leaves_more_than_the_wrapper():
    for h in (TOWNWEB_EMPTY + '<script src="https://cdn.gtranslate.net/widgets/latest/dropdown.js"></script>',
              '<link href="/wp-content/plugins/gtranslate/x.css">' + TOWNWEB_EMPTY,
              '<script>window.gtranslateSettings = {"default_language":"en"}</script>' + TOWNWEB_EMPTY,
              '<div id="block-gtranslate" class="block-gtranslate-block">' + TOWNWEB_EMPTY,
              '<div class="gtranslate_wrapper" id="gt-wrapper-1"><select class="gt_selector notranslate">',
              '<select onchange="doGTranslate(this);">'):
        assert LA.widget_name(h, 'https://example.gov/') == 'GTranslate', h


def test_an_unrendered_shortcode_is_not_an_install():
    assert LA.widget_name('<label>[gtranslate]</label>', 'https://example.gov/') == ''


# --------------------------------------------------------------- a stylesheet, and UserWay's module

# an accessibility toolbar's own stylesheet names the Google widget
AIOA_STYLE = ('<style>html[data-site=skynettechnologies].invert_colors .header-links '
              '#google_translate_element .goog-te-gadget .goog-te-combo{filter:none!important}</style>')
# Google's runtime assets, loaded by UserWay, with no Google element
LADUE = ('<link type="text/css" rel="stylesheet" href="https://www.gstatic.com/_/translate_http/_/ss/'
         'k=translate_http.tr.x/m=el_main_css"><script src="https://cdn.userway.org/widget.js"></script>')


def test_a_stylesheet_that_names_a_widget_is_not_the_widget():
    assert LA.widget_name(AIOA_STYLE, 'https://princetontownshipmn.us/') == ''
    # a stylesheet link from the vendor's own path still counts
    assert LA.widget_name('<link href="/wp-content/plugins/gtranslate/x.css">', 'https://x.gov/') == 'GTranslate'


def test_google_runtime_beside_userway_needs_the_element():
    assert LA.widget_name(LADUE, 'https://cityofladue-mo.gov/') == ''
    assert LA.widget_name(LADUE + '<div id="google_translate_element"></div>',
                          'https://cityofladue-mo.gov/') == 'Google Translate'
    # without UserWay the runtime alone names Google
    assert LA.widget_name(LADUE.split('<script')[0], 'https://x.gov/') == 'Google Translate'


# --------------------------------------------------------------- the dead-control test

def test_a_new_language_beyond_the_first_400_characters_is_a_change():
    head = 'Home Government Departments Community Contact ' * 12
    en = head + ' Welcome to the county. The commissioners meet on the second Monday of every month. ' * 6
    es = head + (' El condado ofrece servicios a todos los residentes. Para más información sobre los '
                 'programas, comuníquese con la oficina del condado durante el horario de atención. Los '
                 'formularios están disponibles en línea y en persona. ' * 4)
    assert LA._new_language(es, en)
    assert not LA._new_language(en, en)
    assert not LA._new_language(en + ' Updated 3 minutes ago.', en)


def test_a_select_submit_button_is_found_in_its_container():
    assert 'setLanguage' not in LA.SELECT_SUBMIT_JS            # found by its label, not by template
    assert 'translate( (this )?(website|site|page))?|go|submit' in LA.SELECT_SUBMIT_JS


# --------------------------------------------------------------- GPTranslate, and the runtime alone

# the Joomla module's floating switcher
ISLIP = ('<div class="gpt_float_switcher notranslate" style="opacity: 1;"><div class="gt-selected">'
         '<div class="gpt-current-lang"><img src="https://islipny.gov/media/mod_gptranslate/flags/32/en-us.png"'
         ' alt="en" class="gptranslate-flag"> <span class="gt-lang-code">en</span></div></div>')
# Google's runtime assets in the rendered page, no mount and no control
SODA = ('<link type="text/css" rel="stylesheet" href="https://www.gstatic.com/_/translate_http/_/ss/k=x/m=el_main_css">'
        '<script src="https://translate.googleapis.com/_/translate_http/_/js/k=x/m=el_main"></script>')


def test_the_gptranslate_switcher_is_a_machine_translation():
    assert LA.widget_name(ISLIP, 'https://islipny.gov/') == 'GPTranslate'
    assert LA.WIDGET_KIND['GPTranslate'][0] == 'machine_translate'


def test_google_runtime_alone_still_names_google_without_userway():
    # a known residual: no control, but still named
    assert LA.widget_name(SODA, 'https://www.sodaspringsid.com/') == 'Google Translate'


def test_the_google_combo_step_is_bounded():
    assert LA.GOOGLE_COMBO_POLLS <= 15 and LA.GOOGLE_COMBO_WAIT <= 10



# --------------------------------------------------------------- UserWay, codes, translation pages

# UserWay's Live Site Translator switched on; when off, the icon is hidden
UW_ON = ('<div class="ulsti userway_dark" id="userwayLstIcon" aria-label="Translations Menu" '
         'role="button" tabindex="0" aria-haspopup="dialog" title="Translations Menu">')
UW_OFF = UW_ON.replace('ulsti userway_dark', 'ulsti hidden userway_dark')


def test_a_userway_translator_that_is_shown_is_a_machine_translation():
    assert LA.widget_name(UW_ON, 'https://raleighnc.gov/') == 'UserWay Translate'
    assert LA.widget_name(UW_OFF, 'https://raleighnc.gov/') == ''
    assert LA.WIDGET_KIND['UserWay Translate'][0] == 'machine_translate'


def test_a_bare_language_code_is_a_candidate_only_with_its_accessible_name():
    assert LA.CODE_LABEL_RX.match('ES') and LA.CODE_LABEL_RX.match('es')
    assert not LA.CODE_LABEL_RX.match('EN')          # English offers nothing this measure counts
    assert LA.CODE_LABEL_NAMES['es'] == 'Español'


def test_a_page_of_the_site_about_translating_it_is_a_route():
    # a globe icon linking the site's own translation page
    html = ('<a href="https://www.oxfordms.net/translate-oxford-ms-net-website" '
            'title="Translate to your desired language"><i class="uk-icon-globe"></i></a>')
    routes = LA._routes(html, 'https://www.oxfordms.net/')
    assert 'https://www.oxfordms.net/translate-oxford-ms-net-website' in routes
    # somebody else's translation page is not the site's route
    assert not [u for u in LA._routes('<a href="https://translate.google.com/translate">x</a>',
                                      'https://www.oxfordms.net/') if 'google' in u]


def test_the_recite_me_launcher_is_the_toolbar():
    assert LA.widget_name('<script src="https://cdn.reciteme.com/reciteme_toolbar_launcher.min.js"></script>') == 'Recite Me'



# --------------------------------------------------------------- installs that operate nothing

def test_a_google_install_inside_a_comment_is_not_on_the_page():
    # an install commented out in the header
    html = ('<div id="top_nav"><a href="/faq">FAQ</a> <!--<div id="google_translate_element" '
            'style="display: none;"></div> <a href="javascript:void" onclick="changeLanguageByButtonClick();">'
            'Translate</a> <script src="https://translate.google.com/translate_a/element.js'
            '?cb=googleTranslateElementInit"></script> --></div>')
    assert LA.widget_name(html, 'https://www.thatcher.az.gov/') == ''
    assert LA.widget_name(html.replace('<!--', '').replace('-->', ''), 'https://www.thatcher.az.gov/') == 'Google Translate'


def test_a_script_that_hides_itself_in_a_comment_still_runs():
    html = ('<script type="text/javascript"><!--\nfunction googleTranslateElementInit() {}\n//--></script>'
            '<div id="google_translate_element"></div>'
            '<script src="//translate.google.com/translate_a/element.js?cb=googleTranslateElementInit">'
            '</script>')
    assert LA.widget_name(html) == 'Google Translate'


def test_motionpoint_signs_its_mirror_in_a_comment():
    html = "<html><!--Processed by MotionPoint's TransMotion (r) translation engine v1--><body>Hola</body></html>"
    assert LA.widget_name(html) == 'MotionPoint'


IWT = ("<script>load_tlib:function() { if (!window.iwt_translate_script) { window.iwt_translate_script = "
       "document.createElement('script'); iwt_translate_script.src = "
       "'https://translate.google.com/translate_a/element.js?cb=googleTranslateElementInit2'; "
       "document.body.appendChild(iwt_translate_script); } }</script>")


def test_a_consent_gated_loader_without_its_switcher_is_no_widget():
    # the module is in the template, the switcher is not
    assert LA.widget_name(IWT, 'https://www.cityofomer.com/') == ''
    with_switcher = '<div class="iwt_switcher_wrapper notranslate"></div>' + IWT
    assert LA.widget_name(with_switcher, 'https://www.cityofomer.com/') == 'Google Translate'



SQS = ('<script src="https://cdn.weglot.com/weglot_squarespace-10.min.js?api_key=wg_x"></script>'
       '<div aria-label="language picker" class="language-picker" role="listbox"></div>'
       '<div class="language-picker-content" id="language-picker-menu">{}</div>')


def test_a_squarespace_picker_offers_only_the_languages_listed_in_it():
    full = SQS.format('<div class="language-item"><a href="#" role="option"><span>Español</span></a></div>')
    assert LA.widget_name(full, 'https://ruidoso-nm.gov/') == 'Weglot'
    # the picker opens on nothing
    assert LA.widget_name(SQS.format(' '), 'https://www.pondcreekok.com/') == ''
    # Weglot outside Squarespace is unaffected
    assert LA.widget_name('<script src="https://cdn.weglot.com/weglot.min.js"></script>') == 'Weglot'


# --------------------------------------------------------------- OneLink and Smartling

def test_onelink_names_new_york_city_and_an_app_link_names_nothing():
    # the loader, and the class on every language label
    loader = ('<script>script.src = \'https://www.onelink-edge.com/moxie.min.js\';'
              "script.setAttribute('data-oljs', 'P59EA-5FF6-B99B-308D');</script>")
    label = '<span class="language GlobalLinkNoTx notranslate" lang="es">Español</span>'
    assert LA.widget_name(loader) == 'OneLink'
    assert LA.widget_name(label) == 'OneLink'
    assert LA.WIDGET_KIND['OneLink'] == ('machine_translate', 'ambiguous')
    # AppsFlyer's deep link is not a translation
    assert LA.widget_name('<a href="https://nycgo.onelink.me/abc">Get the app</a>') == ''


def test_smartling_is_named_on_the_english_door_of_its_proxy():
    # the language menu, before any language is chosen
    menu = ('<div id="bbarTranslate-menu" class="notranslate sl_norewrite"><ul><li>'
            '<button data-translate-code="hi">हिंदी</button></li></ul></div>')
    assert LA.widget_name(menu) == 'Smartling'
    # an identifier in a script is not the class
    assert LA.widget_name('<script>var sl_norewrite = 1;</script>') == ''


def test_a_protocol_relative_translate_link_to_the_site_itself_names_google():
    # a header link, and the same form on a Granicus city template
    norfolk = ('<li class="divider translate"><a href="//translate.google.com/translate?tl=es&amp;'
               'sl=auto&amp;u=https://norfolkne.gov/"><i class="fa fa-comments"></i> Translate</a></li>')
    vista = ('<a href="//translate.google.com/translate?js=y&prev=_t&hl=en&ie=UTF-8&layout=1&eotf=1'
             '&sl=en&tl=es&u=https%3a%2f%2fwww.vista.gov%2f">Translate</a>')
    assert LA.widget_name(norfolk, 'https://norfolkne.gov/') == 'Google Translate'
    assert LA.widget_name(vista, 'https://www.vista.gov/') == 'Google Translate'
    # the same link handing Google another site's page is not this site's widget
    assert LA.widget_name(norfolk, 'https://www.lincoln.ne.gov/') == ''


def test_a_cyrillic_finding_is_quoted_from_the_cyrillic():
    # English prose with `take` in it, then Ukrainian news
    page = ('security, and prosperity we too often take for granted. That is something we must '
            'never forget. Цьогорічний парад став урочистим святкуванням 35-річчя незалежності')
    q = LA._quote(page, 'Ukrainian')
    assert q.startswith('Цьогорічний') or 'парад' in q[:40]
    # with no Cyrillic on the page, the romanized window is still what is quoted
    assert 'shcho' in LA._quote('Tse nasha hromada, i shcho vy mozhete zrobyty dlia nas', 'Ukrainian')


def test_only_a_bare_language_label_is_a_dead_control():
    # a link about a language that changes nothing is not a dead language control (rule 16)
    for label in ('The Arizona German Guide', 'United Khmer Krom', 'NJEIS Spanish:',
                  'German School of Atlanta', 'Spanish Fork City, UT', 'SPANISH CRISIS LINE'):
        assert not LA._bare_langlabel(label), label
    for label in ('Español', 'En Español', 'ESPAÑOL', '中文版', 'Español Translate',
                  'Chinese (Simplified)', 'Tiếng Việt', 'Kreyòl Ayisyen', '한국어'):
        assert LA._bare_langlabel(label), label


def test_a_google_install_that_never_loads_names_nothing():
    # the element and its callback, no loader, no control a visitor can click
    dewey = ('<div id="google_translate_element"></div><script> function googleTranslateElementInit()'
             ' { new google.translate.TranslateElement({pageLanguage: "en"}, '
             '"google_translate_element"); } </script>')
    assert LA.widget_name(dewey, 'https://www.townofdeweybeach.gov/') == ''
    # a Tailwind transform class is not a trigger
    lake = '<a class="-translate-x-1 group-hover:translate-x-0">News</a><div id="google_translate_element"></div>'
    assert LA.widget_name(lake, 'https://lakeworthbeachfl.gov/') == ''
    # a control that loads it on demand still names it
    redfield = '<i class="fa-language" id="share-translate"></i><div id="google_translate_element"></div>'
    assert LA.widget_name(redfield, 'https://www.redfield-sd.com/') == 'Google Translate'
    livingston = ('<select><option value="en">English</option><option value="es">Español (Spanish)'
                  '</option><option value="pa">ਪੰਜਾਬੀ (Punjabi)</option></select>'
                  '<div id="google_translate_element"></div>')
    assert LA.widget_name(livingston, 'https://www.cityoflivingston.org/') == 'Google Translate'
    # the loader on the page names it
    assert LA.widget_name(dewey + '<script src="//translate.google.com/translate_a/element.js?cb='
                          'googleTranslateElementInit"></script>') == 'Google Translate'


def test_the_evo_translate_menu_names_google():
    # Google's element loads only when an option is chosen
    cassia = ('<button type="button" role="menuitemradio" class="evo_v2_translate_option" '
              'data-evo-tr-lang="es" lang="es"><span>Español</span></button>')
    assert LA.widget_name(cassia, 'https://www.cassia.gov/') == 'Google Translate'


def test_a_translate_menu_toggle_is_pressed_before_the_candidates_are_read():
    # some sites build their language links only when `Translate` is pressed
    for label in ('Translate', 'Language', 'Select Language', 'Idioma'):
        assert LA.MENU_TOGGLE_RX.match(label), label
    for label in ('Translate this page into Spanish', 'Menu', 'Search', 'Español'):
        assert not LA.MENU_TOGGLE_RX.match(label), label


def test_injected_advertising_is_not_read_for_other_languages():
    # Finnish casino text injected into a front page
    spam = ('Welcome to the town. Vaikka menestys ei olekaan taattu, nettikasinot tarjoavat '
            'talletusbonus ja ilmaiskierroksia; kasino on avoinna.')
    assert LA._injected(spam)
    # one or two terms in an event listing are not an injection
    assert not LA._injected('Casino night fundraiser: roulette and blackjack tables at the hall.')
    assert not LA._injected('Noche de casino a beneficio del parque, con ruleta.')
    # one term, but inside the Spanish passage the classification would quote
    ad = ('Holla! Comprar Cialis Generico En Linea puede ser un proceso simple y comodo. Sin embargo, '
          'es esencial asegurarse de que esta comprando de una fuente confiable y segura para usted.')
    assert not LA._injected(ad) and LA._injected_quote(ad, 'Spanish')
    assert not LA._injected_quote('El parque abre a las ocho de la mañana todos los días del año, '
                                  'y la biblioteca tiene libros para niños y adultos.', 'Spanish')


def test_the_google_runtime_with_no_control_names_no_widget():
    # a template script loads the runtime and binds it to a menu the page lacks
    runtime = ('<link rel="stylesheet" href="https://www.gstatic.com/_/translate_http/_/ss/k=x/m=el_main_css">'
               '<script src="https://translate.googleapis.com/_/translate_http/_/js/k=x/m=el_main"></script>')
    body = '<p>' + 'Village board minutes and permits for residents. ' * 20 + '</p>'
    page = ('<html><head>' + runtime + '</head><body>' + body
            + '<div class="skiptranslate"><iframe class="VIpgJd-ZVi9od-ORHb-OEVmcd skiptranslate">'
              '</iframe></div></body></html>')
    rec = {'url': 'https://www.newlondonwi.org/', 'machine_translation': 'Google Translate',
           'pages_read': 1, 'evidence': [], 'pages': {'https://www.newlondonwi.org/': page}}
    r = LA.rejudge(rec)
    assert r.machine_translation == '' and r.classification == 'english_only'
    assert LA.GOOGLE_RUNTIME_ONLY_NOTE in r.note
    # the same runtime with the "EN" menu it is bound to
    menu = '<button type="button" id="translate-button" aria-label="translate website">EN</button>'
    kept = LA.rejudge(dict(rec, pages={rec['url']: page.replace('</body>', menu + '</body>')}))
    assert kept.machine_translation == 'Google Translate'
    # the element itself, on another page of the site, is enough
    other = '<html><body><div id="google_translate_element"></div>' + body + '</body></html>'
    kept = LA.rejudge(dict(rec, pages={rec['url']: page, 'https://www.newlondonwi.org/a': other}))
    assert kept.machine_translation == 'Google Translate'


def test_a_weglot_script_that_draws_nothing_names_no_widget():
    # the script loads, the project's settings come back 403, nothing is drawn
    gone = ('<html><head><script src="https://cdn.weglot.com/weglot.min.js"></script></head>'
            '<body><p>' + 'Town hall hours and permits for residents. ' * 20 + '</p></body></html>')
    rec = {'url': 'https://www.townofwinchester.org/', 'machine_translation': 'Weglot',
           'pages_read': 1, 'evidence': [], 'pages': {'https://www.townofwinchester.org/': gone}}
    r = LA.rejudge(rec)
    assert r.machine_translation == '' and r.classification == 'english_only'
    assert LA.WEGLOT_GONE_NOTE in r.note
    # a live project draws its switcher and loads its stylesheet
    for drawn in ('<aside class="weglot-container wg-default"></aside>',
                  '<link rel="stylesheet" href="https://cdn.weglot.com/weglot.min.css?v=11">'):
        live = LA.rejudge(dict(rec, pages={rec['url']: gone.replace('</body>', drawn + '</body>')}))
        assert live.machine_translation == 'Weglot', drawn
    # alternates can outlive a deleted project, so an alternate alone is not a sign
    alt = gone.replace('</body>', '<link rel="alternate" hreflang="es" href="https://x.org/es/">'
                       '</body>')
    assert LA.rejudge(dict(rec, pages={rec['url']: alt})).machine_translation == ''
    # an English alternate is not a sign, and a front page read with a plain client is not asked
    eng = gone.replace('</body>', '<link rel="alternate" hreflang="en-us" href="https://x.org/">'
                       '</body>')
    assert LA.rejudge(dict(rec, pages={rec['url']: eng})).machine_translation == ''
    served = LA.rejudge(dict(rec, note='(home page read with a plain HTTP fetch)'))
    assert served.machine_translation == 'Weglot'


def test_a_hosting_refusal_page_is_a_wall():
    # served alone under HTTP 200
    assert LA.is_wall('Error. Page cannot be displayed. Please contact your service provider '
                      'for more details.')


def test_the_control_step_points_at_a_control_and_follows_a_hidden_link():
    # the GTranslate loader waits for a pointer or focus on its own wrapper
    assert '.gt_selector' in LA.LAZY_GT_SEL and LA.GT_LAZY_MS >= 5000
    # an anchor with an address is a route; a fragment, a script call or a phone number is not
    js = LA._HIDDEN_LINK_JS
    assert "tagName === 'A'" in js and 'javascript:' in js and '#' in js


# --------------------------------------------------------------- the translator talking about itself

def test_a_translation_disclaimer_is_not_the_site_writing_in_that_language():
    help_ = [
        # Google's disclaimer in Spanish, Chinese and Korean
        'Para la comodidad de los usuarios, este sitio web del Condado de Orange utiliza el servicio '
        'gratuito de traducción de idiomas de Google.',
        '為方便使用者使用，本橙縣網站採用了 Google (谷歌) 免費語言翻譯服務。',
        '정확성을 보장하기 위해 모든 노력을 기울였습니다. 그러나, 완벽한 전산화 또는 자동 번역은 없습니다.',
        'Cualquier página del sitio web de la ciudad de Poulsbo se puede traducir al español, haciendo '
        'clic en el menú desplegable de idioma en la parte superior de la pantalla y eligiendo español.',
        # a prompt beside a widget
        'Traduire le site de la ville en français.',
        # Somali steps for Safari
        'Safari waxay si toos ah ugu turjumi kartaa browserka haddii Macagu uu ku shaqeeyo Mojave',
    ]
    for s in help_:
        assert LA._translation_help(s), s
    # a long disclaimer is still one when it opens on its subject
    assert LA._translation_help(help_[0] + ' ' + 'Al hacer clic usted acepta. ' * 60)


def test_a_person_offering_to_translate_is_still_the_site_writing():
    keep = [
        'Para solicitar la traducción de un documento o un intérprete gratuito, llame al (555) 123-4567.',
        # Vietnamese `dịch vụ` is "service"
        'Chúng tôi cung cấp dịch vụ thông dịch miễn phí qua điện thoại cho cư dân.',
        # a translation request form in Korean
        '형식으로 요청하려면 아래 양식을 작성하십시오. 시 직원이 요청을 검토하고 시는 7일 이내에 번역 또는 대체 '
        '형식을 제공하기 위해 합당한 노력을 기울일 것입니다',
        # Spanish content on a help page, beside a heading that is dropped
        'LOS MENSAJES DE TEXTO A partir de ahora usted podrá recibir actualizaciones con las últimas '
        'noticias nuestras directamente en su teléfono celular.',
    ]
    for s in keep:
        assert not LA._translation_help(s), s
    # a long block of content that mentions the translator in its middle stays
    long_ = 'El concejo municipal aprobó el presupuesto anual para parques y bibliotecas. ' * 10
    assert not LA._translation_help(long_ + 'Puede usar Google para traducir el sitio web. ' + long_)


def test_a_page_about_the_translator_goes_whole_and_only_by_its_address():
    raw = '\n'.join([
        'En Safari, vaya a la página web que desea traducir.',
        'Haga clic en el botón Traducir, luego elija un idioma.',
        'Seleccione el menú Apple > Preferencias del sistema y luego haga clic en Idioma y región.',
    ])
    assert LA._drop_boilerplate(raw, set(), 'https://ohio.gov/translation') == ''
    # the same steps at an ordinary address lose only the segments that name the translator
    left = LA._drop_boilerplate(raw, set(), 'https://ohio.gov/help')
    assert left == 'Seleccione el menú Apple > Preferencias del sistema y luego haga clic en Idioma y región.'
    # a translation request page whose address is romanized Korean is not read as one
    assert not LA.TRANSLATION_PAGE_RX.search('https://bellevuewa.gov/ko/beonyeog-yocheong')
