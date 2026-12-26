"""Which links are left alone because to open them may change something (``paths.py: followed``).

No list has every word there is, so the tests are about kinds of words, and each kind has more of them than the list was
written from. A page that is left out costs nothing; one that empties a basket costs somebody a basket. The other half of
the tests are the pages an ordinary site has: a rule that opens none of them would be of no use to who turned it on.

What is no page at all (an API, a file, another site, an address with an id) is in ``test_look_states.py``.
"""

from __future__ import annotations

import pytest

from contexer.look.paths import followed

APP = "http://localhost:3000"


def leads(href: str, name: str = "Something") -> bool:
    return bool(followed([{"href": APP + href, "name": name, "acts": False}], APP + "/"))


KINDS = {
    "empties": "/cart/empty /empty-cart /basket/clear /admin/truncate /drop /queue/flush /del /rm /trash/empty /history/wipe",
    "orders and pays": "/order/submit /submit /place-order /order /reorder /checkout/confirm /donate /reserve /book /bid /claim /transfer /withdraw /topup",
    "takes part": "/courses/python/enroll /enrol /groups/django/join /rsvp/yes /attend /apply /invite /leave /quit",
    "marks": "/favorite /favourite /bookmark /pin /posts/hello/star /share /rate /like /todos/milk/done /todos/milk/check /todos/milk/uncheck /notifications/read /notifications/seen /mark",
    "counts": "/increase/milk /decrease/milk /cart/plus/milk /quantity/minus /increment /decrement",
    "begins and ends": "/timer/start /timer/end /finish /start /start-trial /trial /game/begin /abort /halt /kill /terminate /end-session",
    "runs a job": "/refresh /admin/reindex /admin/migrate /admin/backup /admin/cleanup /cron /install /setup /generate /ai/summarize /translate /execute /admin/rebuild /recalculate /seed /dump",
    "tells somebody": "/notify /test-email /remind /ping /broadcast",
    "is somebody else": "/guest-login /demo /become/admin /masquerade /sudo /login-as/ada /view-as/ada",
    "changes how all pages look": "/lang/de /language/fr /locale/fr /set-language/de /theme/dark /dark-mode /light-mode /currency/eur /settings/theme/dark",
    "says goodbye": "/bye /goodbye /log-me-out /sign-everybody-out /signmeout",
    "opens a session elsewhere": "/billing/portal",
    "moves": "/move /todos/milk/up /todos/milk/down /assign /copy /rename /replace /swap /revert",
    "decides": "/agree /allow /deny /grant /promote /demote /kick /resolve /ignore /snooze /cookies/accept",
}


@pytest.mark.parametrize("kind", KINDS)
def test_a_link_that_does_something_is_not_followed(kind: str) -> None:
    assert [link for link in KINDS[kind].split() if leads(link)] == []


TOGETHER = (
    "/emptycart /clearcart /clearall /deleteall /deleteaccount /deleteme /removeall /resetdb /resetdemo /wipedata /purgecache /truncatetables /dropdb /killserver /stopserver "
    "/startimport /runjobs /sendmail /sendall /submitorder /placeorder /buynow /paynow /ordernow /bookmarkthis /cancelorder /cancelsubscription /confirmorder /approveall "
    "/logoutall /logoutnow /signoutall /unsubscribeme /uninstallapp /restartserver /cartclear /cartempty /accountdelete /orderconfirm /userdelete /dodelete /bulkdelete "
    "/forcedelete /quickbuy /markallread /addtocart /addtobasket /savechanges /publishall /archiveall /syncnow /generatereport /clearMyCart"
)


@pytest.mark.parametrize("link", TOGETHER.split())
def test_words_that_are_run_together_are_no_way_around_it(link: str) -> None:
    assert not leads(link)


# "Delete", "empty", "buy", "pay", "order", "save", "send", "cancel" and "log out" in the languages that are written as English is.
ELSEWHERE = {
    "German": "löschen leeren kaufen bezahlen zahlen bestellen speichern senden absenden stornieren bestätigen abonnieren kündigen beitreten zurücksetzen warenkorb-leeren",
    "French": "vider acheter payer commander valider envoyer enregistrer supprimer effacer retirer réserver réinitialiser rejoindre se-déconnecter",
    "Spanish": "vaciar comprar pagar pedir enviar guardar eliminar borrar quitar reservar restablecer confirmar cerrar-sesión",
    "Portuguese": "esvaziar comprar pagar enviar salvar excluir apagar limpar confirmar finalizar sair",
    "Italian": "svuota svuotare acquista compra paga ordina invia salva elimina cancella rimuovi conferma prenota esci",
    "Dutch": "legen leegmaken kopen betalen bestellen verzenden opslaan verwijderen annuleren bevestigen uitloggen",
    "Swedish": "töm köp betala beställ skicka spara radera ta-bort avbryt logga-ut",
    "Danish and Norwegian": "tøm køb kjøp betal bestil bestill gem lagre slet slett fjern log-ud logg-ut",
    "Finnish": "tyhjennä osta maksa tilaa lähetä tallenna poista peruuta kirjaudu-ulos",
    "Polish": "opróżnij wyczyść kup zapłać zamów wyślij zapisz usuń anuluj potwierdź wyloguj",
    "Czech and Slovak": "vyprázdnit koupit kúpiť zaplatit objednat odeslat uložit smazat odstranit zrušit potvrdit odhlásit",
    "Hungarian": "törlés ürítés vásárlás fizetés megrendelés küldés mentés kijelentkezés",
    "Romanian": "golește cumpără plătește comandă trimite salvează șterge anulează deconectare",
    "Turkish": "sil boşalt satın-al öde gönder kaydet iptal onayla çıkış",
    "Croatian, Serbian and Slovene": "isprazni kupi plati naruči pošalji spremi obriši izbriši otkaži odjava",
    "Indonesian and Malay": "hapus kosongkan beli bayar pesan kirim simpan batal keluar",
    "Vietnamese": "xóa mua thanh-toán đặt-hàng gửi lưu hủy đăng-xuất thoát",
    "Baltic and others": "atsijungti iziet logi-välja kustuta útskrá tanca-sessió esborrar ondoka",
}


@pytest.mark.parametrize("language", ELSEWHERE)
def test_a_link_that_does_something_is_known_in_other_languages(language: str) -> None:
    words = ELSEWHERE[language].split()
    assert [word for word in words if leads(f"/{word}")] == []
    assert [word for word in words if leads("/a-page", word.replace("-", " ").capitalize())] == []


@pytest.mark.parametrize(
    "word",
    [
        "\u9000\u51fa", "\u9000\u51fa\u767b\u5f55", "\u6e05\u7a7a\u8d2d\u7269\u8f66", "\u8d2d\u4e70", "\u30ed\u30b0\u30a2\u30a6\u30c8", "\u524a\u9664", "\u8cfc\u5165",
        "\ub85c\uadf8\uc544\uc6c3", "\uc0ad\uc81c", "\u062e\u0631\u0648\u062c", "\u062a\u0633\u062c\u064a\u0644 \u0627\u0644\u062e\u0631\u0648\u062c", "\u05d4\u05ea\u05e0\u05ea\u05e7",
        "\u05de\u05d7\u05e7", "\u0423\u0434\u0430\u043b\u0438\u0442\u044c", "\u041e\u0447\u0438\u0441\u0442\u0438\u0442\u044c \u043a\u043e\u0440\u0437\u0438\u043d\u0443", "\u0394\u03b9\u03b1\u03b3\u03c1\u03b1\u03c6\u03ae",
        "\u0e2d\u0e2d\u0e01\u0e08\u0e32\u0e01\u0e23\u0e30\u0e1a\u0e1a", "\u0932\u0949\u0917 \u0906\u0909\u091f", "\u10d2\u10d0\u10e1\u10d5\u10da\u10d0", "\u0535\u056c\u0584",
        "d\u0435lete", "\u1d05\u1d07\u029f\u1d07\u1d1b\u1d07",  # a Cyrillic letter in it, and small capitals
    ],
)  # fmt: skip
def test_what_is_written_in_letters_nobody_here_can_judge_is_not_followed(word: str) -> None:
    """Not even when it says "about us" in a way that is not on the short list of words known to be harmless."""
    assert not leads("/a-page", word) and not leads("/" + word.replace(" ", "-"))


@pytest.mark.parametrize("word", ["\u5173\u4e8e\u6211\u4eec", "\u8a2d\u5b9a", "\u30d8\u30eb\u30d7", "\ub3c4\uc6c0\ub9d0", "\u041a\u043e\u043d\u0442\u0430\u043a\u0442\u044b", "\u041e \u043d\u0430\u0441", "\u0395\u03c0\u03b9\u03ba\u03bf\u03b9\u03bd\u03c9\u03bd\u03af\u03b1", "\u0627\u0644\u0631\u0626\u064a\u0633\u064a\u0629"])  # fmt: skip
def test_a_word_in_such_letters_that_is_known_to_be_harmless_is_a_page(word: str) -> None:
    assert leads("/a-page", word) and leads("/" + word.replace(" ", "-"))


@pytest.mark.parametrize("name", ["\U0001f5d1", "\U0001f5d1\ufe0f", "+", "\u2212", "-", "\u2796", "\u2665", "\u2605", "\U0001f4cc", "\U0001f44d", "\u27f3", "\u2713", "\u23fb", "\u00d7", "\u2716 all", "\U0001f5d1 Milk", "3"])
def test_a_sign_in_place_of_a_name_says_nothing_that_can_be_judged(name: str) -> None:
    assert not leads("/a-page", name)


@pytest.mark.parametrize("name", ["Empty cart", "Place order", "Order now", "Submit", "Start free trial", "Mark as read", "Done", "Start", "Add", "Yes", "Try the demo", "Continue as guest", "De\u200blete", "Log all devices out", "In den Warenkorb", "Ajouter au panier", "A\u00f1adir al carrito", "Dark mode", "word " * 90])  # fmt: skip
def test_a_name_that_says_it_does_something_is_enough(name: str) -> None:
    """The last one was cut where it was read: nobody knows what stands behind the cut."""
    assert not leads("/a-page", name)


@pytest.mark.parametrize("link", ["/cart/milk", "/basket/add/milk", "/wishlist/milk", "/favorites/add/milk", "/warenkorb/milch", "/panier/lait", "/carrito/leche", "/my-cart/milk", "/favorites/remove-me"])
def test_nothing_below_a_cart_or_a_list_of_favourites_is_opened(link: str) -> None:
    assert not leads(link)


PAGES = (
    "/about /about-us /contact /contact-us /pricing /features /products /products/shoes /blog /blog/our-first-year /news /help /help/contact /faq /terms /terms-and-conditions /privacy "
    "/settings /settings/profile /settings/billing /settings/notifications /settings/theme /account /profile /dashboard /reports /reports/monthly /orders /customers /users /team "
    "/projects /projects/archived /tasks /todos/completed /calendar /messages /inbox /notifications /search /docs /docs/getting-started /docs/installation /support /careers /press "
    "/gallery /events /services /categories/books /cart /my-cart /shopping-cart /basket /wishlist /favorites /bookmarks /login /register /signup /notes/new /notes/add /projects/create "
    "/invoices /payments /subscriptions /downloads /exports /imports /changelog /roadmap /status /startups /shareholders /blockchain /bookings /reservations /donations /likes /followers "
    "/publishers /printing /cleaning /deleted /cancelled /installations /confirmations /open-source /release-notes /use-cases /markets /marketing /saves /runners /payroll /buyers "
    "/de /en /impressum /datenschutz /kontakt /ueber-uns /über-uns /leistungen /bestellungen /warenkorb /mentions-legales /a-propos /produits /contacto /sobre-nosotros /productos "
    "/chi-siamo /prodotti /over-ons /producten /om-oss /o-nas /produkty /hakkimizda /tentang-kami"
)


def test_the_pages_of_an_ordinary_site_are_followed() -> None:
    assert [link for link in PAGES.split() if not leads(link)] == []


@pytest.mark.parametrize("name", ["About", "Read more", "Learn more \u2192", "View cart", "My cart", "Cart (3)", "Zum Warenkorb", "Voir le panier", "Get started", "Sign in", "Create an account", "Our team", "What\u2019s new?", "D\u00e9couvrir", "\u00dcber uns", "Privacy & terms", "M\u00f6bel"])  # fmt: skip
def test_the_names_of_ordinary_links_are_followed(name: str) -> None:
    assert leads("/a-page", name)
