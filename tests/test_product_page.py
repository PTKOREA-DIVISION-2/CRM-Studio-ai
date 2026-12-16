import asyncio

import httpx
import pytest

from crm_ai.steps import product_page
from crm_ai.steps.product_page import PageError, page_url


@pytest.mark.parametrize(
    "url",
    [
        "http://169.254.169.254/latest/meta-data/",
        "https://evil.com/sec/smartphones/x/",
        "https://www.samsung.com.evil.com/sec/smartphones/x/",
        "file:///etc/passwd",
        "https://www.samsung.com/sec/",
    ],
)
def test_page_url_rejects(url):
    with pytest.raises(PageError):
        page_url(url)


def test_page_url_normalizes():
    assert page_url("http://samsung.com/sec/smartphones/galaxy-z-fold8?x=1") == (
        "https://www.samsung.com/sec/smartphones/galaxy-z-fold8/"
    )


def _fetch(handler, url: str):
    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await product_page._get(c, url, 10_000)

    return asyncio.run(go())


def test_redirect_to_other_host_is_refused():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "http://169.254.169.254/"})

    assert _fetch(handler, "https://www.samsung.com/sec/smartphones/x/") is None


def test_redirect_within_samsung_is_followed():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/old/":
            return httpx.Response(301, headers={"location": "https://www.samsung.com/new/"})
        return httpx.Response(200, content=b"ok")

    assert _fetch(handler, "https://www.samsung.com/old/") == ("https://www.samsung.com/new/", b"ok")
