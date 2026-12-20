from __future__ import annotations

import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field


class ResearchDenied(PermissionError):
    pass


@dataclass(slots=True)
class ResearchPolicy:
    """Public read-only web research, disabled until the user supplies an exact host allowlist."""

    allowed_hosts: set[str] = field(default_factory=set)
    maximum_requests_per_session: int = 3
    maximum_response_bytes: int = 1_000_000
    timeout_seconds: float = 8.0
    requests_used: int = 0

    def validate(self, url: str) -> urllib.parse.SplitResult:
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname:
            raise ResearchDenied("research accepts HTTPS URLs only")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ResearchDenied("credentials, query strings, and URL fragments are not allowed")
        if parsed.hostname.casefold() not in {host.casefold() for host in self.allowed_hosts}:
            raise ResearchDenied("host is not in the explicit research allowlist")
        if self.requests_used >= self.maximum_requests_per_session:
            raise ResearchDenied("research request budget is exhausted")
        if not 1 <= self.maximum_response_bytes <= 5_000_000:
            raise ValueError("response size limit must be between 1 byte and 5 MB")
        if not 1 <= self.timeout_seconds <= 30:
            raise ValueError("timeout must be between 1 and 30 seconds")
        return parsed


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


class BoundedResearchClient:
    """GET-only research client: no cookies, auth headers, proxies, redirects, or arbitrary hosts."""

    def __init__(self, policy: ResearchPolicy) -> None:
        self.policy = policy
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            _NoRedirect(),
        )

    def fetch(self, url: str) -> tuple[str, bytes]:
        parsed = self.policy.validate(url)
        request = urllib.request.Request(
            urllib.parse.urlunsplit(parsed),
            headers={"User-Agent": "Aethel-research/0.1 (+public read-only; no credentials)"},
            method="GET",
        )
        self.policy.requests_used += 1
        try:
            with self.opener.open(request, timeout=self.policy.timeout_seconds) as response:
                content_type = response.headers.get_content_type()
                if content_type not in {"text/html", "text/plain", "application/json", "application/xml"}:
                    raise ResearchDenied("response content type is not an allowed text format")
                body = response.read(self.policy.maximum_response_bytes + 1)
                if len(body) > self.policy.maximum_response_bytes:
                    raise ResearchDenied("response exceeds the configured size limit")
                return content_type, body
        except urllib.error.HTTPError as exc:
            if 300 <= exc.code < 400:
                raise ResearchDenied("redirects are disabled for bounded research") from exc
            raise RuntimeError(f"research source returned HTTP {exc.code}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError("research source is unavailable or timed out") from exc
