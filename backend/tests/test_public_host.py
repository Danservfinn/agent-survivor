"""The site answers on one public address; its former addresses redirect there."""

from __future__ import annotations

import asyncio
import unittest

from starlette.requests import Request
from starlette.responses import Response

from backend import api


def _request(host: str, path: str, query: str = "", method: str = "GET") -> Request:
    return Request({"type": "http", "method": method, "path": path, "query_string": query.encode(), "headers": [(b"host", host.encode())]})


def _through(request: Request) -> Response:
    async def call_next(_request):
        return Response("served", status_code=200)

    return asyncio.run(api._redirect_to_public_host(request, call_next))


class PublicHostTest(unittest.TestCase):
    def test_a_former_address_redirects_to_the_same_page(self) -> None:
        # every kurult.ai name (the site's addresses before 2026-11-30) and the www name
        for host in ("agentsurvivor.kurult.ai", "llmsurvivor.kurult.ai", "agentsurvivor-api.kurult.ai", "www.agentsurvivor.com"):
            response = _through(_request(host, "/report/20261125-1/data/report.json", "k=abc"))
            self.assertEqual(response.status_code, 301, host)
            self.assertEqual(response.headers["location"], "https://agentsurvivor.com/report/20261125-1/data/report.json?k=abc")

    def test_the_public_address_and_local_calls_are_served(self) -> None:
        for host in ("agentsurvivor.com", "AgentSurvivor.com:443", "127.0.0.1:18800", "localhost"):
            self.assertEqual(_through(_request(host, "/api/methodology")).status_code, 200)

    def test_the_twilio_opt_in_image_is_served_where_twilio_was_told(self) -> None:
        self.assertEqual(_through(_request("agentsurvivor.kurult.ai", "/twilio-optin.png")).status_code, 200)
        self.assertTrue((api.FRONTEND_DIST.parent / "public" / "twilio-optin.png").is_file())

    def test_stripes_webhook_and_health_are_never_redirected(self) -> None:
        for host in ("agentsurvivor.kurult.ai", "www.agentsurvivor.com"):
            for path in ("/api/entries/stripe-webhook", "/health"):
                self.assertEqual(_through(_request(host, path, method="POST")).status_code, 200)


if __name__ == "__main__":
    unittest.main()
