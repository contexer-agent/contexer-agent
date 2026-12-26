"""The path of a page, and which links of a page lead to one more page of the app. No browser in here.

An address comes from the page: it is data. A path is masked where it is read, and one that could let its reader in (a
token, an invitation) is never kept.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from functools import lru_cache
from typing import Any
from unicodedata import category, normalize
from urllib.parse import unquote, urlsplit

from contexer.observer.network import site, without_tokens
from contexer.verification.checks import mask_here

_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
_HEX = re.compile(r"(?=[a-f]*\d)[0-9a-f]{8,}", re.IGNORECASE)
_WORD_AND_NUMBER = re.compile(r"[a-z]+\d{1,4}", re.IGNORECASE)
MAX_PATH = 200  # it is a title in the report and a key to find the same page by, and longer ones are made up


def page_of(url: str) -> str:
    """The page an address is of: its path with each id as ``:id``, no query and no fragment but a route (``#/settings``).

    Two addresses of one page must read alike, because a look after a change is compared with the look of the same page
    before it. What an address can carry besides the page (a token, a mail address) is left out or masked.
    """
    parts = urlsplit(url)
    if parts.scheme and parts.scheme not in ("http", "https"):
        return url[:MAX_PATH] if parts.scheme == "about" else f"{parts.scheme}:"
    path = _without_ids(parts.path)
    route = re.match(r"!?/", parts.fragment)
    if route:
        path += f"#{route.group().rstrip('/')}{_without_ids(re.split('[?&#]', parts.fragment[route.end() - 1:])[0])}"
    return path[:MAX_PATH]


def _without_ids(path: str) -> str:
    # Masked first, and whole: an id of a secret is no secret, and a piece of one still is.
    written = re.sub(r"[\x00-\x20\x7f]+", " ", mask_here()(unquote(path)))
    # `app;jsessionid=...` and `access_token=...`: what stands behind the name says who asked, not which page it is.
    segments = [_segment(re.split("[;=]", one)[0]) for one in written.strip("/").split("/")]
    return "/" + "/".join(segments)


def _segment(segment: str) -> str:
    if "@" in segment or _is_id(segment) or _UUID.fullmatch(segment):
        return ":id"
    if len(segment) >= 16 and re.fullmatch(r"[\w-]+", segment) and re.search("[a-z]", segment) and re.search("[A-Z]", segment) and re.search(r"\d", segment):
        return ":id"  # one that has dashes of its own, such as a nanoid
    segment = _UUID.sub(":id", segment)
    return "".join(":id" if _is_id(part) and len(part) > 2 else part for part in re.split(r"([-_.~])", segment))


def _is_id(part: str) -> bool:
    if part.isdigit() or _HEX.fullmatch(part):
        return True
    return len(part) >= 10 and part.isalnum() and len(re.findall(r"\d", part)) >= 2 and bool(re.search("[A-Za-z]", part)) and not _WORD_AND_NUMBER.fullmatch(part)


def of_one_thing(page: str) -> bool:
    """Whether ``page`` (:func:`page_of`) is that of one of many things: with an id in it, or any number, which may be one."""
    return ":id" in page or bool(re.search(r"\d", page))


# -- where a page leads --------------------------------------------------------------------------------------------

MOST_LINKS = 40  # more than anybody opens of them: measure.py keeps them, and graph/look.py takes a few

# To open a page is a GET, which should change nothing, and many apps change something with one: "/todos/3/complete",
# "/cart/empty", "/bye". Nobody can list them all, so this leans one way: a page less is no loss, and a cart that was
# emptied is one. The shape of an address comes first: a link is followed when its path is a few plain words, with nothing
# in it that says which thing it is about. The page of one order is lost with that, and nobody's order is changed.
MOST_SEGMENTS = 3
# Words of letters, one or more with a dash between them. Long ones and those with capitals inside are tokens.
_PLAIN = re.compile(r"[^\W\d_]{1,30}(?:[-_][^\W\d_]{1,30})*")
# An answer for a script, or a step of signing in or out: nothing with one of these anywhere in its path is opened, ...
_NO_PAGES = frozenset(
    "api apis rest rpc trpc graphql webhook webhooks cgi ajax auth oauth oidc openid sso saml callback session sessions token tokens connect".split()
)
# ... and nothing below one of these, which are pages themselves: "/login/github" leads to GitHub, ...
_NO_PAGES_BELOW = frozenset({"login", "signin", "logon", "signup", "register"})
# ... "/cart/milk" and "/favorites/add/milk" put something in or take it out, ...
_LISTS = frozenset(
    "cart carts basket bag wishlist favorites favourites watchlist warenkorb einkaufswagen merkliste panier carrito cesta carrinho carrello "
    "winkelwagen winkelmand winkelmandje koszyk kosik kundvagn varukorg kurv handlekurv indkobskurv ostoskori kosar sepet kosarica korpa "
    "keranjang".split()
)
# ... and "/lang/de" or "/theme/dark" changes how every page after it looks.
_FOR_ALL_PAGES = frozenset("lang language locale theme currency sprache langue idioma lingua taal jezyk dil".split())
# What may stand beside the name of a cart that is only shown: "Your cart", "Zum Warenkorb". Not "Add to cart", "Au panier".
_SHOWS_IT = frozenset("my your our the view see show open go shopping page mein dein ihr zum ansehen anzeigen mon votre voir le mi tu ver el meu carrello il vedi".split())

# The second line: a link with one of these words in its path or its name is not followed. Whole words, so "orders" and
# "resets" are pages. Not in it are words that mostly lead to a form, which changes nothing until it is sent: new, add, edit,
# create, update, import.
_WORDS_THAT_ACT = (
    # the session, and another one instead of it
    "logout logoff signout signoff meout endsession exit quit bye goodbye byebye farewell disconnect impersonate masquerade switch become sudo "
    "su guest demo autologin actas viewas loginas "
    # what is there afterwards
    "delete del remove rm destroy erase purge prune wipe trash discard clear empty reset revoke undo redo revert restore archive unarchive save "
    "addto cartadd truncate drop flush expire overwrite replace swap move rename copy duplicate clone merge split convert detach unlink assign "
    "unassign enable disable activate deactivate suspend resume pause unpause freeze unfreeze close reopen lock unlock toggle publish unpublish "
    "approve disapprove reject accept decline deny forbid allow grant promote demote kick ban unban confirm acknowledge resolve unresolve ignore "
    "snooze cancel submit complete finish void dismiss mark unmark uncheck tick untick readall markread markall markas increase decrease "
    "increment decrement plus minus "
    # what runs then
    "start stop restart retry rerun run execute exec trigger abort halt kill terminate deploy undeploy rollback sync resync refresh reload "
    "rebuild reindex recalculate recompute regenerate generate summarize summarise translate transcribe migrate backup cleanup clean seed reseed "
    "populate initialize initialise init reboot shutdown poweroff install uninstall reinstall setup cron scrape crawl requeue enqueue dispatch "
    "optimize vacuum dump rotate "
    # money, and what others see of it
    "checkout checkin order reorder preorder place buy pay purchase book reserve bid claim donate subscribe unsubscribe refund renew upgrade "
    "downgrade redeem withdraw transfer deposit charge payout topup trial portal send resend share invite notify remind nudge ping broadcast "
    "escalate testemail testmail like unlike dislike follow unfollow unwatch favorite favourite unfavorite unfavourite bookmark unbookmark pin "
    "unpin star unstar rate react hide unhide vote unvote upvote downvote flag unflag block unblock mute unmute join enroll enrol attend rsvp "
    "apply leave verify agree disagree consent optout optin darkmode lightmode nightmode "
    # a file, or what is no page
    "download export print raw attachment "
)
# The same in other languages that are written in Latin letters, as far as buttons and links have them: to delete, empty, save,
# buy, pay, order, book, send, confirm and cancel, and the end of the session. Without their accents: `_words` takes those off.
_WORDS_THAT_ACT_ELSEWHERE = (
    # German, Dutch
    "löschen loeschen entfernen leeren zurücksetzen zuruecksetzen speichern abbrechen kündigen kuendigen stornieren kaufen bezahlen zahlen "
    "bestellen buchen reservieren einlösen spenden kasse senden absenden abschicken bestätigen bestaetigen abonnieren abbestellen beitreten "
    "austreten verlassen starten beenden aktivieren deaktivieren sperren entsperren freigeben veröffentlichen wiederherstellen ausführen "
    "zustimmen annehmen ablehnen genehmigen teilen merken folgen herunterladen abmelden abmeldung ausloggen verwijderen legen leegmaken opslaan "
    "annuleren kopen koop betalen afrekenen verzenden versturen bevestigen delen volgen doneren uitloggen afmelden loguit "
    # French, Spanish and Catalan, Portuguese, Italian, Romanian
    "supprimer effacer retirer vider réinitialiser enregistrer sauvegarder annuler acheter payer commander réserver valider envoyer confirmer "
    "rejoindre quitter partager suivre activer désactiver publier restaurer démarrer arrêter terminer lancer générer actualiser abonner "
    "désabonner accepter refuser approuver télécharger déconnexion déconnecter eliminar borrar quitar vaciar restablecer guardar cancelar "
    "comprar pagar pedir reservar enviar confirmar suscribir suscribirse unirse compartir seguir activar desactivar publicar restaurar terminar "
    "finalizar generar actualizar aceptar rechazar aprobar votar donar descargar salir cerrarsesión finalizarsesión desconectar desconectarse "
    "esborrar tancasessió tancarsessió excluir remover apagar limpar esvaziar salvar baixar assinar aderir partilhar compartilhar ativar "
    "desativar gerar atualizar aceitar rejeitar aprovar sair terminarsessão encerrarsessão elimina eliminare cancella cancellare rimuovi "
    "rimuovere svuota svuotare salva salvare annulla acquista acquistare compra comprare paga pagare ordina ordinare prenota prenotare invia "
    "inviare conferma confermare iscriviti condividi segui attiva disattiva pubblica ripristina genera aggiorna accetta rifiuta approva vota "
    "dona scarica esci disconnetti disconnettiti chiudisessione șterge elimină golește salvează anulează cumpără plătește comandă trimite "
    "confirmă deconectare deconectează delogare ieșire "
    # Swedish, Danish and Norwegian, Icelandic, Finnish, Estonian, Latvian, Lithuanian
    "radera tabort töm spara avbryt köp betala beställ skicka bekräfta loggaut slet slett fjern tøm gem lagre annuller avbestill køb kjøp betal "
    "bestil bestill bekræft bekreft logud loggut loggav útskrá poista tyhjennä tallenna peruuta osta maksa tilaa lähetä vahvista kirjauduulos "
    "kustuta logivälja dzēst iziet ištrinti atsijungti "
    # Polish, Czech and Slovak, Croatian, Serbian and Slovene, Hungarian, Turkish, Albanian
    "usuń opróżnij wyczyść zapisz anuluj kup zapłać zamów wyślij potwierdź wyloguj wylogować wylogowanie smazat zmazať odstranit odstrániť "
    "vyprázdnit uložit uložiť zrušit zrušiť koupit kúpiť zaplatit zaplatiť objednat objednať odeslat odoslať potvrdit potvrdiť odhlásit odhlásiť "
    "odhlášení odhlásenie obriši izbriši odstrani isprazni počisti spremi shrani otkaži prekliči kupi plati naruči naroči pošalji pošlji potvrdi "
    "odjava odjavi törlés törlöm ürítés mentés mégse vásárlás megveszem fizetés megrendelés küldés kijelentkezés kilépés sil kaldır boşalt "
    "kaydet iptal satınal öde siparişver gönder onayla çıkış oturumukapat shkyçu "
    # Indonesian and Malay, Vietnamese, Swahili, Afrikaans, Basque, Welsh
    "hapus padam kosongkan simpan batal batalkan beli bayar pesan kirim keluar logkeluar xóa lưu hủy mua thanhtoán đặthàng gửi đăngxuất thoát "
    "ondoka toka tekenuit meldaf amaitusaioa allgofnodi"
)
# Words that act where they stand alone or among themselves: "/notifications/read", "/timer/end-now". "/blog/read-only" is a page.
_ACTS_BELOW = frozenset("read seen unseen unread done undone check begin end open process set use put up down on off yes no go now next".split())
_ACTS_ALONE = _ACTS_BELOW | frozenset("add ok okay it all this try test".split())  # and a link that is called no more than this
# What an act is run together with: "clearcart", "sendall", "cartempty", "userdelete".
_THINGS = frozenset(
    "all everything cart basket bag wishlist order orders item items account accounts user users member members db database data table tables "
    "cache caches session sessions list lists queue queues job jobs server app task tasks todo todos note notes post posts comment comments "
    "message messages mail mails email emails notification notifications history log logs file files image images photo photos page pages "
    "product products row rows record records entry entries subscription plan token tokens key keys change changes now this these selected it me "
    "my here alle alles konto warenkorb tout tous panier compte todos carrito cuenta tutto carrello".split()
)
_BEFORE_AN_ACT = frozenset("do un re my auto force bulk mass quick instant fast ajax js btn soft hard".split())
# What a word that acts may go on with and be a page again: "resets", "cancellations", "publishers", "deleted", "startups".
_ENDINGS = re.compile(r"[a-z]?(?:e?s|e?d|ings?|e?rs?|ors?|ions?|ations?|als?|ables?|ments?|ances?|ly|ness|ups?)")
_NO_ACT = frozenset("blockchain notebook shareholder shareholders guestbook placeholder placeholders".split())
# Words in other letters that name a page and nothing else. All the others are left alone: this list knows no way to tell
# "退出" (leave) from "关于" (about), and a longer list of what acts would have gaps that nobody here sees.
_HARMLESS = frozenset(
    "首页 首頁 关于 關於 关于我们 關於我們 联系我们 聯絡我們 聯繫我們 帮助 幫助 设置 設置 設定 新闻 新聞 产品 產品 服务 服務 价格 價格 博客 团队 團隊 常见问题 常見問題 文档 文檔 ホーム ヘルプ ニュース ブログ 会社概要 概要 お問い合わせ 製品 料金 "
    "サービス チーム よくある質問 홈 소개 도움말 설정 뉴스 블로그 제품 가격 서비스 공지사항 문의 팀 главная о нас контакты помощь настройки новости блог товары продукты цены услуги "
    "команда про головна контакти допомога налаштування новини ціни послуги начало помощ настройки αρχική σχετικά επικοινωνία βοήθεια ρυθμίσεις "
    "νέα προϊόντα υπηρεσίες τιμές الرئيسية المساعدة الإعدادات الأخبار المنتجات الخدمات المدونة בית אודות עזרה הגדרות חדשות מוצרים שירותים".casefold().split()
)
# What a page may end in. Any other ending is that of a file.
_PAGE_ENDINGS = frozenset({"html", "htm", "xhtml", "php", "asp", "aspx", "jsp", "do", "cfm"})
_WORD = re.compile(r"[^\W\d_]+")
_NEW_WORD = re.compile(r"(?<=[a-z])(?=[A-Z])")  # signOut
_ACCENTS = re.compile("[\u0300-\u036f]")
_ONE_LETTER = str.maketrans({"ø": "o", "ł": "l", "đ": "d", "ð": "d", "ı": "i", "æ": "ae", "œ": "oe", "þ": "th", "ħ": "h", "ŋ": "n", "ə": "e"})  # what has no accent to take off
_LEAVES = re.compile(r"(?:log|sign)\w*(?:out|off)")
_A_CROSS = re.compile(r"\s*[xX]\s*")  # what takes a thing out of a list is often called this and nothing else
_SIGNS_THAT_ACT = frozenset("🗑✖✕✗✘❌❎➖−🚫⛔")
_CUT = 400  # characters: `page.js` cuts a name there, and what stood behind it may have been "Delete"


def _words(text: str) -> list[str]:
    """The words of ``text`` as they are compared: without capitals, accents, and signs that nobody sees."""
    shown = text if text.isascii() else "".join(sign for sign in normalize("NFKD", text) if category(sign) != "Cf")
    return [word.casefold().translate(_ONE_LETTER) for word in _WORD.findall(_ACCENTS.sub("", _NEW_WORD.sub(" ", shown)))]


_ENGLISH = frozenset(_words(_WORDS_THAT_ACT))
NOT_FOLLOWED = _ENGLISH | frozenset(_words(_WORDS_THAT_ACT_ELSEWHERE))


def followed(links: Iterable[Mapping[str, Any]], address: str) -> list[str]:
    """The paths of ``links`` (``page.js``: ``links``) that can be opened to look at another page of this app.

    Only a plain link to an address of a few plain words: see :data:`MOST_SEGMENTS`. One that asks for something in its
    query is not opened without it either, because that is another address than the one the page has.
    """
    here, home = page_of(address), site(address)
    found: dict[str, str] = {}
    for link in links:
        try:
            path = "" if link["acts"] else _openable(str(link["href"]), home)
        except ValueError:  # "http://[bad": the browser keeps such a link as it is written
            continue
        if not path or _is_called_after_an_act(str(link["name"])):
            continue
        page = page_of(home + path)
        if page != here and page not in found:
            found[page] = path
            if len(found) == MOST_LINKS:
                break
    return list(found.values())


def _openable(href: str, home: str) -> str:
    """The path of an address of this app, with the route in its fragment when it has one; '' when it is not to be opened."""
    parts = urlsplit(href)
    if parts.scheme not in ("http", "https") or parts.username or site(href) != home or parts.query:
        return ""
    route = parts.fragment if re.match(r"!?/", parts.fragment) else ""
    path = (parts.path or "/") + (f"#{route}" if route else "")
    segments = [*_segments(parts.path), *_segments(route.lstrip("!"))]
    if len(segments) > MOST_SEGMENTS or not all(map(_is_plain, segments)) or any(map(_in_other_letters, segments)):
        return ""
    if _leads_to_an_act([_words(one) for one in segments]):
        return ""
    written = unquote(path)
    if len(path) > MAX_PATH or mask_here()(written) != written or any(without_tokens(one) != one for one in (parts.path, route)):
        return ""
    return path


def _segments(path: str) -> list[str]:
    """The segments of ``path`` as a person reads them, the last without the ending of a page. An empty one between two others is one too."""
    if not path.strip("/"):
        return []
    segments = [normalize("NFC", unquote(one)) for one in path.removeprefix("/").removesuffix("/").split("/")]
    name, dot, ending = segments[-1].rpartition(".")
    if dot and ending.lower() in _PAGE_ENDINGS:
        segments[-1] = name
    return segments


def _is_plain(segment: str) -> bool:
    """Whether ``segment`` is a word or a few, and so the name of a page: "about-us", "Help". Not "12", "3f2a9c1e" or "xGhKdLs"."""
    return bool(_PLAIN.fullmatch(segment)) and all(word[1:] == word[1:].lower() for word in re.split("[-_]", segment))


def _leads_to_an_act(names: Sequence[Sequence[str]]) -> bool:
    """Whether the address with these segments, each as its words, is no page or one that does something when it is opened."""
    if any(_NO_PAGES.intersection(name) for name in names):
        return True
    for name in names[:-1]:
        if (_NO_PAGES_BELOW | _LISTS | _FOR_ALL_PAGES).intersection([*name, "".join(name)]) or "add" in name:
            return True
    if any(_ACTS_BELOW.intersection(name) and set(name) <= _ACTS_ALONE for name in names):
        return True
    return _does_something([word for name in names for word in name]) or any(map(_fills_a_cart, names))


def _is_called_after_an_act(name: str) -> bool:
    """Whether what a link is called says that it does something, or cannot be judged: a sign, or letters nobody here can read."""
    if not name.strip():  # nothing is known but the address, which is held to rules of its own
        return False
    if len(name) >= _CUT or _A_CROSS.fullmatch(name) or _SIGNS_THAT_ACT.intersection(name) or not any(map(str.isalpha, name)):
        return True
    words = _words(name)
    return _in_other_letters(name) or set(words) <= _ACTS_ALONE or _does_something(words) or _fills_a_cart(words)


def _does_something(words: Sequence[str]) -> bool:
    """Whether one of ``words`` acts, or two beside each other do ("log out", "sign-out"), or "log" and an "out" after it."""
    if any(_acts(word) for word in words) or any(one + two in NOT_FOLLOWED for one, two in zip(words, words[1:])):
        return True
    first = next((n for n, word in enumerate(words) if word in ("log", "sign", "logged", "signed")), len(words))
    return any(word in ("out", "off") for word in words[first:])


@lru_cache(4096)
def _acts(word: str) -> bool:
    """Whether ``word`` is one of :data:`NOT_FOLLOWED`, alone or run together with something: "deleteall", "clearcart", "bulkdelete"."""
    if word in NOT_FOLLOWED or _LEAVES.fullmatch(word):
        return True
    if word in _NO_ACT:
        return False
    for n in range(2, len(word) - 1):
        first, rest = word[:n], word[n:]
        if n >= 3 and first in NOT_FOLLOWED and rest in _THINGS or rest in NOT_FOLLOWED and first in _THINGS | _BEFORE_AN_ACT:
            return True
        if n >= 5 and first in _ENGLISH and not _ENDINGS.fullmatch(rest):  # "orderhistory" is lost with it
            return True
    return False


def _fills_a_cart(words: Sequence[str]) -> bool:
    """Whether the name of a cart stands beside anything but a word that shows it: "Add to cart", "In den Warenkorb"."""
    carts = _LISTS - {"bag", "basket"}  # a shop sells those too
    return bool(carts.intersection(words)) and not set(words) <= _LISTS | _SHOWS_IT


def _in_other_letters(text: str) -> bool:
    """Whether a word of ``text`` is not in Latin letters, and not one of those known to be harmless."""
    if text.isascii():
        return False
    written = "".join(sign if category(sign)[0] in "LM" else "" if category(sign) == "Cf" else " " for sign in normalize("NFC", text).casefold())
    return any(word not in _HARMLESS and not re.fullmatch("[a-z]+", "".join(_words(word))) for word in written.split())
