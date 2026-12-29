"""What in a file of another language than the page's own says that it is a server (#541).

A `.py` or a `.go` beside a page is as often a tool of the project as its server, so its name settles nothing: what it
imports and calls does, and what its project file asks for. ``static_site.py`` asks here.
"""

from __future__ import annotations

import re

# Only a server reads these, whatever is in them.
_ONLY_FOR_A_SERVER = re.compile(r"manage\.py|procfile|config\.ru|.*\.(?:psgi|wsgi|php|phtml|jsp|aspx?|[cv]bhtml|razor|cfm|cgi)")

_PYTHON = (
    r"flask|fastapi|django|starlette|uvicorn|gunicorn|hypercorn|waitress|tornado|bottle|sanic|quart|litestar|falcon|cherrypy|pyramid|streamlit|gradio|nicegui"
    r"|microdot|robyn|dash"
)
# The files of a language, and what a server that is written in it has in them.
_LANGUAGES: tuple[tuple[re.Pattern[str], re.Pattern[str]], ...] = tuple(
    (re.compile(files), re.compile(names, flags))
    for files, names, flags in (
        (r"requirements.*\.txt|pyproject\.toml|pipfile|setup\.(?:py|cfg)", rf"(?<![\w.-])(?:{_PYTHON})(?!\w)", re.IGNORECASE),
        # Python on an import line only: a tool for a page about Django has the word in it.
        (
            r".*\.py",
            rf"(?m:^[ \t]*(?:from[ \t]+|import[ \t]+(?:[\w., \t]*,[ \t]*)?)(?:{_PYTHON}|http\.server|socketserver|wsgiref|xmlrpc\.server)\b)"
            r"|\baiohttp\.web\b|\bfrom aiohttp import web\b|\b(?:Threading)?HTTPServer\b|\bserve_forever\b|\bFlask\(|\bFastAPI\("
            r"|\bwebsockets(?:\.\w+)*\.(?:serve|server)\b|\bstart_server\(|\bsocket\.accept\(\)|\.listen\([^)]*\)[\s\S]*\.accept\(\)|\bweb\.application\(|(?m:^[ \t]*import[ \t]+cgi\b)",
            0,
        ),
        (r".*\.rb|gemfile", r"\b(?:sinatra|rails|rack|roda|hanami|puma|webrick|TCPServer)\b", re.IGNORECASE),
        (r".*\.go|go\.mod", r"\bListenAndServe|\bhttp\.(?:Serve|Handle)|\b(?:gin-gonic|gofiber|go-chi)/|\blabstack/echo|\bgorilla/mux", 0),
        (r".*\.rs|cargo\.toml", r"\b(?:actix\w*|axum|rocket|warp|hyper|poem|salvo|tiny_http|TcpListener)\b", 0),
        (
            r".*\.(?:java|kts?|scala|groovy|sbt|cljs?|clj)|pom\.xml|build\.gradle.*",
            r"springframework|spring-boot|\bspark\.Spark\b|\b(?:HttpServer|ServerSocket|undertow|ktor|javalin|servlet|quarkus|micronaut|vertx|akka-http|http4s|compojure|http-kit)\b"
            r"|\b[Jj]etty\b|\b[Tt]omcat\b|\bring\.adapter\b",
            0,
        ),
        (r".*\.(?:cs|fs|vb)|.*\.(?:cs|fs|vb)proj", r"\bAspNetCore\b|\bNET\.Sdk\.Web\b|\b(?:WebApplication|HttpListener|TcpListener)\b", 0),
        (r".*\.(?:exs?|erl|gleam)|gleam\.toml|rebar\.config", r"\b(?:[Pp]hoenix|Plug|plug|cowboy|[Bb]andit|mochiweb|elli|mist|wisp|gen_tcp)\b", 0),
        (r".*\.(?:pl|pm)|cpanfile", r"\b(?:Mojolicious|Dancer2?|Plack|CGI)\b|\bHTTP::(?:Daemon|Server)\b", 0),
        (r"composer\.json", r"\b(?:laravel|symfony|slim|cakephp|codeigniter4?|yiisoft)/", 0),
        (r".*\.(?:cc?|cpp|h|hpp)|cmakelists\.txt", r"\blisten\s*\(|\b(?:microhttpd|httplib|drogon|crow|pistache)\b", 0),
        (r".*\.lua", r"\bngx\.|\b(?:lapis|pegasus)\b", 0),
        (r".*\.dart|pubspec\.yaml", r"\b(?:HttpServer|shelf|dart_frog|serverpod)\b", 0),
        (r".*\.swift", r"\b(?:Vapor|Hummingbird|Kitura)\b", 0),
        (r".*\.r|.*\.jl", r"\b(?:shiny|plumber|httpuv|Genie|Oxygen)\b|\bHTTP\.serve", 0),
        (r".*\.hs|.*\.cabal|package\.yaml", r"\b(?:[Ww]arp|[Ss]ervant|[Ss]cotty|[Yy]esod)\b", 0),
        (r".*\.ml|dune-project", r"\b(?:Dream|Opium|Cohttp\w*)\b", 0),
        (r".*\.(?:nim|zig|cr)|shard\.yml", r"\b(?:jester|asynchttpserver|prologue|httpz|kemal)\b|\bhttp\.Server\b|\bHTTP::Server\b", 0),
    )
)
# Python's own server of a folder's files, and an answer that a program gives beside them.
_A_FOLDER, _AN_ANSWER = re.compile(r"\bSimpleHTTPRequestHandler\b"), re.compile(
    r"\bdef[ \t]+(?:do_\w+|send_head|translate_path|list_directory|send_error)\b|\bBaseHTTPRequestHandler\b"
)
_LOADED_BY_PYTHON = re.compile(r"(?m:^[ \t]*(?:from[ \t]+([\w.]+)[ \t]+import\b|import[ \t]+([\w., \t]+)))")
_FOR_A_FOLDER = frozenset("__future__ argparse contextlib functools http logging mimetypes os pathlib signal socket socketserver ssl sys threading time urllib webbrowser".split())
# What a page that uses threads, or a server that knows its visitor, sends with the files: a server of files does not.
_SENT_WITH_FILES = re.compile(r"Cross-Origin-(?:Opener|Embedder)-Policy|\bSet-Cookie\b|\bWWW-Authenticate\b|\bauthorization\b", re.IGNORECASE)


def only_for_a_server(name: str) -> bool:
    """Whether a file with this ``name``, in small letters, is there for a server and for nothing else."""
    return _ONLY_FOR_A_SERVER.fullmatch(name) is not None


def may_serve(name: str) -> bool:
    """Whether what is in a file with this ``name``, in small letters, can say that it is a server's."""
    return any(files.fullmatch(name) for files, _ in _LANGUAGES)


# A line of a comment, and what follows the code of a line. Not `#include`, and not the `//` of an address.
_COMMENT = re.compile(r"(?m:^[ \t]*(?:#(?!include\b|!)|//|--|;|%|\*).*$)|[ \t](?:#|//)[ \t].*")


def server_in(name: str, text: str) -> str:
    """What in the ``text`` of the file ``name``, in small letters, is a server's; "" when nothing is, or only a comment has it."""
    text = _COMMENT.sub("", text)
    for files, names in _LANGUAGES:
        if files.fullmatch(name) and (found := names.search(text)):
            return found[0].strip().split("\n")[0]
    return ""


# The same in Node and in Go. A program that gives an answer of its own reads what is sent, keeps or works something out, names
# an address, or loads more than files need.
_FILES_OF_NODE = re.compile(
    r"\b(?:readFile(?:Sync)?|createReadStream|sendFile|serve-handler|serve-static|sirv|node-static|live-server|lite-server|http-server|browser-sync)\b|\bexpress\.static\b"
)
_LOADED_BY_NODE = re.compile(r"""\b(?:from|import|require\s*\(|import\s*\()\s*["'](?:node:)?([^"'\n]+)["']""")
_FOR_FILES = frozenset(
    "http https http2 fs fs/promises path url os util stream stream/promises zlib process express connect compression serve-handler serve-static serve-index "
    "sirv node-static finalhandler mime mime-types mrmime open live-server lite-server http-server browser-sync".split()
)
_ANSWER_OF_NODE = re.compile(
    r"\bJSON\.|\b(?:writeFile|appendFile|createWriteStream)|\.(?:body|query|searchParams)\b|\bmethod\s*[!=]=|\.(?:get|post|put|patch|delete|all|json|cookie)\s*\(|/api\b"
    r"|\.use\(\s*[\"'`]/\w|[\"'`]/[\w-][^\"'`\s]*[\"'`]\s*:|\.test\(\s*[\w$.]*(?:url|path)|\.endsWith\(\s*[\"'`][^/.\"'`]|\bsingle\s*:|\brewrites\b"
    r"|\bon\s*\(\s*[\"']data[\"']|\bfor\s+await\b|\bevent-stream\b|\bsetInterval\b|\bproxy|\bcase\s*[\"'`]/"
    r"|(?:\burl|\bpathname|\bpath)\b[^\n;?]{0,40}?[!=]==?\s*[\"'`](?!/?(?:index\.html)?[\"'`])|[\"'`]/(?!index\.html)[\w-][^\"'`\n]{0,80}[\"'`]\s*===?"
    r"|(?:\burl|\bpathname)\.(?:startsWith|includes|match)\(\s*(?![\"'`]\.\.)|\.(?:end|send|write)\(\s*(?!await\b|fs\b|read|String\(\s*e)[\w$.]+\("
)
# What is read is changed before it is sent: "{{visits}}" is filled in. The name of a file is changed on the way to it.
_CHANGED, _OF_AN_ADDRESS = re.compile(r"([\w$.]*(?:\([^()\n]*\))?)\.replace(?:All)?\("), re.compile(r"url|path|file|name|dir|root", re.IGNORECASE)
_FILES_OF_GO = re.compile(r"\bhttp\.FileServer\(")
_ANSWER_OF_GO = re.compile(r"\bHandle(?:r?Func)\b|\bServeHTTP\b|\btemplate\b|\bjson\.|\bFprint|\.Method\b|\bWrite(?:File|String)?\(|\bhttputil\b|\bwebsocket\b|\"[\w-]+\.\w+/")


# The page for the address of a folder. For any other that has no file it is a page with addresses of its own.
_THE_PAGE = re.compile(r"([^;]{0,90})index\.html")
_OF_A_FOLDER = re.compile(r"""["'`]\.?/["'`]|\bisDirectory\(|\|\|\s*["'`]\Z""")
_IS_MISSING = re.compile(r"\b(?:exists\w*|access\w*|ENOENT|catch|else|err|error|e)\b|\b404\b")


def _only_files_of_node(text: str) -> bool:
    if _FILES_OF_NODE.search(text) is None or _ANSWER_OF_NODE.search(text) or not _FOR_FILES.issuperset(_LOADED_BY_NODE.findall(text)):
        return False
    if any(_OF_A_FOLDER.search(before) is None or _IS_MISSING.search(before) for before in _THE_PAGE.findall(text)):
        return False
    return all(_OF_AN_ADDRESS.search(changed) for changed in _CHANGED.findall(text))


def hands_out_files(name: str, text: str) -> bool:
    """Whether the program in the file ``name`` serves the files beside it and nothing else, for a look at the page.

    Where that is not plain it does not: the page would be judged without its server, and a right app would fail.
    """
    if _SENT_WITH_FILES.search(text):
        return False
    if name.endswith((".js", ".mjs", ".cjs", ".ts", ".mts", ".cts")):
        return _only_files_of_node(_COMMENT.sub("", text))
    if name.endswith(".go"):
        return _FILES_OF_GO.search(text) is not None and not _ANSWER_OF_GO.search(text) and len(re.findall(r"\bHandle\(", text)) < 2
    loaded = {module.split(" as ")[0].strip().split(".")[0] for line in _LOADED_BY_PYTHON.findall(text) for module in ",".join(line).split(",") if module.strip()}
    return name.endswith(".py") and _A_FOLDER.search(text) is not None and not _AN_ANSWER.search(text) and _FOR_A_FOLDER.issuperset(loaded)
