"""Web fetch tool (4A) against a local HTTP fixture server."""

import gzip
import threading
import time
from dataclasses import dataclass, field
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.integrations.web import FetchError, WebFetcher
from app.models.fetched_page import FetchedPage
from tests.helpers.orgs import load_org

HOST = "school.example"

SCHOOL_HTML = """<!doctype html>
<html><head><title> Sunrise Public School | Patna </title>
<script>var tracking = "SECRET-SCRIPT";</script><style>body{color:red}</style></head>
<body>
<nav><a href="/">Home</a> <a href="/about#team">About</a> <a href="admissions">Admissions</a></nav>
<main><h1>Sunrise Public School</h1>
<p>We are a co-educational English-medium school offering classes from Nursery to Class 10.</p>
<p>Fees are paid at the school counter by cash or cheque each quarter.</p></main>
<footer><a href="https://www.facebook.example/sunrise">Facebook</a>
<a href="mailto:office@sunrise-school.example">Email</a></footer>
</body></html>"""


@dataclass
class Route:
    status: int = 200
    body: bytes = b""
    content_type: str = "text/html; charset=utf-8"
    headers: dict[str, str] = field(default_factory=dict)
    delay: float = 0.0


@dataclass
class FixtureServer:
    port: int
    routes: dict[str, Route]
    hits: list[str]

    def count(self, path: str) -> int:
        return self.hits.count(path)


@pytest.fixture
def server():
    routes: dict[str, Route] = {
        "/robots.txt": Route(body=b"User-agent: *\nDisallow: /private\n", content_type="text/plain")
    }
    hits: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            hits.append(self.path)
            route = routes.get(
                self.path, Route(status=404, body=b"not found", content_type="text/plain")
            )
            if route.delay:
                time.sleep(route.delay)
            self.send_response(route.status)
            self.send_header("Content-Type", route.content_type)
            for name, value in route.headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(route.body)))
            self.end_headers()
            try:
                self.wfile.write(route.body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    httpd.daemon_threads = True
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield FixtureServer(httpd.server_address[1], routes, hits)
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture
def sessions(db_session):
    connection = db_session.bind

    def factory():
        return AsyncSession(
            bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False
        )

    return factory


@pytest.fixture
def make_fetcher(server, sessions):
    async def local(host):
        return ["127.0.0.1"]

    def make(**overrides) -> WebFetcher:
        values = {
            "web_fetch_allow_private_networks": True,
            "web_fetch_allowed_ports": [server.port],
            "web_fetch_min_interval_seconds": 0.0,
            "web_fetch_timeout_seconds": 2.0,
            **overrides,
        }
        return WebFetcher(
            get_settings().model_copy(update=values), resolver=local, session_factory=sessions
        )

    return make


def url(server, path="/"):
    return f"http://{HOST}:{server.port}{path}"


async def test_fetches_clean_text_title_and_links(server, make_fetcher):
    server.routes["/"] = Route(body=SCHOOL_HTML.encode())
    page = await make_fetcher().fetch_page(url(server))

    assert page.title == "Sunrise Public School | Patna"
    assert "Nursery to Class 10" in page.text and "cash or cheque" in page.text
    assert "SECRET-SCRIPT" not in page.text and "color:red" not in page.text
    assert page.status_code == 200 and page.content_type == "text/html" and not page.from_cache
    links = {link["url"]: link for link in page.links}
    assert (
        links[url(server, "/about")]["internal"] and links[url(server, "/about")]["text"] == "About"
    )
    assert url(server, "/admissions") in links
    assert links["https://www.facebook.example/sunrise"]["internal"] is False
    assert not any(u.startswith("mailto:") for u in links)
    assert len(page.content_hash) == 64 and page.byte_size == len(SCHOOL_HTML.encode())


async def test_identifies_itself_with_the_configured_user_agent(server, make_fetcher):
    seen = {}
    server.routes["/"] = Route(body=b"<p>hi</p>")
    fetcher = make_fetcher(web_fetch_user_agent="ClientOS-ResearchBot/9.9 (test)")
    transport = httpx.AsyncHTTPTransport()

    class Recording(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            seen.setdefault("agents", []).append(request.headers["user-agent"])
            seen.setdefault("hosts", []).append(request.headers["host"])
            seen.setdefault("urls", []).append(str(request.url))
            return await transport.handle_async_request(request)

    fetcher.transport = Recording()
    await fetcher.fetch_page(url(server))
    assert set(seen["agents"]) == {"ClientOS-ResearchBot/9.9 (test)"}
    # The connection goes to the checked address; the hostname travels in the Host header.
    assert set(seen["hosts"]) == {f"{HOST}:{server.port}"}
    assert all(u.startswith(f"http://127.0.0.1:{server.port}/") for u in seen["urls"])


async def test_request_to_loopback_is_rejected_by_default(server, sessions):
    fetcher = WebFetcher(get_settings(), session_factory=sessions)  # real settings and resolver
    for target in (f"http://127.0.0.1:{server.port}/", "http://127.0.0.1/", "http://localhost/"):
        with pytest.raises(FetchError) as info:
            await fetcher.fetch_page(target)
        assert info.value.code in ("blocked_address", "blocked_port")
    with pytest.raises(FetchError) as info:
        await fetcher.fetch_page("http://127.0.0.1/")
    assert info.value.code == "blocked_address"
    assert server.hits == []


async def test_redirect_to_a_private_address_is_blocked(sessions):
    requested = []

    def handler(request):
        requested.append(str(request.url))
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data/"})

    async def public(host):
        return ["93.184.215.14"]

    fetcher = WebFetcher(
        get_settings().model_copy(update={"web_fetch_min_interval_seconds": 0.0}),
        resolver=public,
        session_factory=sessions,
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(FetchError) as info:
        await fetcher.fetch_page("http://shop.example/")
    assert info.value.code == "blocked_address"
    assert not any("169.254" in u for u in requested)


async def test_disallowed_robots_path_is_skipped(server, make_fetcher):
    server.routes["/private/notes"] = Route(body=b"<p>secret</p>")
    fetcher = make_fetcher()
    with pytest.raises(FetchError) as info:
        await fetcher.fetch_page(url(server, "/private/notes"))
    assert info.value.code == "robots_disallowed"
    assert server.count("/private/notes") == 0
    assert await fetcher.is_allowed(url(server, "/about")) is True
    assert server.count("/robots.txt") == 1  # robots.txt is cached


@pytest.mark.parametrize(
    ("status", "allowed"), [(404, True), (403, True), (500, False), (503, False)]
)
async def test_robots_status_codes_follow_rfc_9309(server, make_fetcher, status, allowed):
    server.routes["/robots.txt"] = Route(status=status, body=b"", content_type="text/plain")
    assert await make_fetcher().is_allowed(url(server, "/")) is allowed


async def test_robots_rules_for_this_bot(server, make_fetcher):
    server.routes["/robots.txt"] = Route(
        body=b"User-agent: ClientOS-ResearchBot\nDisallow: /\n\nUser-agent: *\nAllow: /\n",
        content_type="text/plain",
    )
    assert await make_fetcher().is_allowed(url(server, "/")) is False
    other = make_fetcher(web_fetch_user_agent="SomeOtherBot/1.0")
    assert await other.is_allowed(url(server, "/")) is True


async def test_second_fetch_hits_the_cache(server, make_fetcher, db_session):
    server.routes["/about"] = Route(body=b"<html><body><p>Founded in 1998.</p></body></html>")
    fetcher = make_fetcher()
    first = await fetcher.fetch_page(url(server, "/about"))
    second = await make_fetcher().fetch_page(
        url(server, "/about#team")
    )  # a new fetcher, same cache

    assert not first.from_cache and second.from_cache
    assert second.text == first.text and server.count("/about") == 1
    assert await db_session.scalar(select(func.count()).select_from(FetchedPage)) == 1

    server.routes["/about"] = Route(body=b"<html><body><p>Founded in 1999.</p></body></html>")
    refreshed = await fetcher.fetch_page(url(server, "/about"), force=True)
    assert "1999" in refreshed.text and not refreshed.from_cache and server.count("/about") == 2
    expired = await fetcher.fetch_page(url(server, "/about"), max_age=timedelta(0))
    assert not expired.from_cache and server.count("/about") == 3
    assert await db_session.scalar(select(func.count()).select_from(FetchedPage)) == 1


async def test_follows_redirects_and_records_the_final_url(server, make_fetcher):
    server.routes["/old"] = Route(status=301, headers={"Location": "/new"})
    server.routes["/new"] = Route(body=b"<p>New page</p>")
    page = await make_fetcher().fetch_page(url(server, "/old"))
    assert page.url == url(server, "/old") and page.final_url == url(server, "/new")


async def test_redirect_into_a_robots_disallowed_path_is_skipped(server, make_fetcher):
    server.routes["/go"] = Route(status=302, headers={"Location": "/private/x"})
    with pytest.raises(FetchError) as info:
        await make_fetcher().fetch_page(url(server, "/go"))
    assert info.value.code == "robots_disallowed" and server.count("/private/x") == 0


async def test_too_many_redirects(server, make_fetcher):
    server.routes["/loop"] = Route(status=302, headers={"Location": "/loop"})
    with pytest.raises(FetchError) as info:
        await make_fetcher(web_fetch_max_redirects=2).fetch_page(url(server, "/loop"))
    assert info.value.code == "too_many_redirects" and server.count("/loop") == 3


async def test_size_cap(server, make_fetcher):
    server.routes["/big"] = Route(body=b"<p>" + b"x" * 20_000 + b"</p>")
    with pytest.raises(FetchError) as info:
        await make_fetcher(web_fetch_max_bytes=10_000).fetch_page(url(server, "/big"))
    assert info.value.code == "too_large"


async def test_gzip_is_decoded_and_counted_after_decoding(server, make_fetcher):
    html = b"<p>" + b"Admissions are open. " * 1000 + b"</p>"
    server.routes["/z"] = Route(body=gzip.compress(html), headers={"Content-Encoding": "gzip"})
    page = await make_fetcher().fetch_page(url(server, "/z"))
    assert page.text.startswith("Admissions are open.")
    with pytest.raises(FetchError) as info:  # small when compressed, too large when decoded
        await make_fetcher(web_fetch_max_bytes=10_000).fetch_page(url(server, "/z"), force=True)
    assert info.value.code == "too_large"


async def test_timeout(server, make_fetcher):
    server.routes["/slow"] = Route(body=b"<p>late</p>", delay=1.5)
    started = time.monotonic()
    with pytest.raises(FetchError) as info:
        await make_fetcher(web_fetch_timeout_seconds=0.5).fetch_page(url(server, "/slow"))
    assert info.value.code == "timeout" and time.monotonic() - started < 1.4


@pytest.mark.parametrize(
    ("route", "code"),
    [
        (Route(body=b"%PDF-1.7", content_type="application/pdf"), "unsupported_content_type"),
        (Route(status=404, body=b"gone"), "http_error"),
        (Route(status=500, body=b"oops"), "http_error"),
    ],
)
async def test_unusable_responses_raise_and_are_not_cached(
    server, make_fetcher, db_session, route, code
):
    server.routes["/x"] = route
    with pytest.raises(FetchError) as info:
        await make_fetcher().fetch_page(url(server, "/x"))
    assert info.value.code == code
    assert await db_session.scalar(select(func.count()).select_from(FetchedPage)) == 0


async def test_plain_text_pages(server, make_fetcher):
    server.routes["/notes.txt"] = Route(
        body="Clinic hours:\n\n\n\n8 am – 1 pm".encode(), content_type="text/plain; charset=utf-8"
    )
    page = await make_fetcher().fetch_page(url(server, "/notes.txt"))
    assert page.text == "Clinic hours:\n\n8 am – 1 pm" and page.title is None and page.links == []


async def test_requests_to_one_host_are_spaced_out(server, make_fetcher):
    for path in ("/a", "/b", "/c"):
        server.routes[path] = Route(body=b"<p>page</p>")
    fetcher = make_fetcher(web_fetch_min_interval_seconds=0.2)
    started = time.monotonic()
    for path in ("/a", "/b", "/c"):
        await fetcher.fetch_page(url(server, path))
    # robots.txt, /a, /b, /c: three gaps of at least 0.2 s.
    assert time.monotonic() - started >= 0.6


async def test_sample_fixture_pages_extract_cleanly(server, make_fetcher):
    org = load_org("lotus_family_clinic")
    for name, text in org.pages.items():
        paragraphs = "".join(f"<p>{line}</p>" for line in text.splitlines() if line.strip())
        server.routes[f"/{name}"] = Route(body=f"<html><body>{paragraphs}</body></html>".encode())
    fetcher = make_fetcher()
    for fact in org.expected:
        page = await fetcher.fetch_page(url(server, f"/{fact.page}"))
        assert fact.contains in page.text
