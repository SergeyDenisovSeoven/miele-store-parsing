from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import urljoin, urlsplit, parse_qs, urlencode, urlunsplit

import scrapy
from scrapy.http import Response

from ..extractors import extract_product
from ..settings import USER_AGENT
from ..utils import canonicalize_url


# Regex to find sitemap URLs inside robots.txt
_ROBOTS_SITEMAP_RE = re.compile(r"^Sitemap:\s*(.+)", re.IGNORECASE | re.MULTILINE)
# Regex to detect pagination query params used by Bitrix (PAGEN_1, PAGEN_2, etc.)
_PAGEN_RE = re.compile(r"PAGEN_\d+", re.IGNORECASE)


class MieleCatalogSpider(scrapy.Spider):
    name = "miele_catalog"
    allowed_domains = ["miele-store.ru", "spb.miele-store.ru"]

    sitemap_urls = [
        "https://miele-store.ru/sitemap.xml",
        "https://spb.miele-store.ru/sitemap.xml",
    ]
    catalog_roots = [
        "https://miele-store.ru/market/",
        "https://spb.miele-store.ru/market/",
    ]
    robots_urls = [
        "https://miele-store.ru/robots.txt",
        "https://spb.miele-store.ru/robots.txt",
    ]
    disallowed_path_tokens = ("/search/", "/compare/", "/cart/", "/order/", "/favorites/")
    # Query params that indicate filter pages (Bitrix) — skip to avoid combinatorial explosion
    _FILTER_QUERY_TOKENS = ("arrfilter", "set_filter", "iblock_code")

    def __init__(
        self,
        output_dir: str = "output/run",
        limit: int = 0,
        seed_urls: list[str] | None = None,
        collect_urls: bool = False,
        *args,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        self.output_dir = output_dir
        self.limit = int(limit or 0)
        self.seed_urls = [canonicalize_url(url) for url in (seed_urls or []) if url]
        self.collect_urls_only = collect_urls
        self.found_urls: set[str] = set()
        self.scheduled_urls: set[str] = set()
        self.failed_urls: list[dict] = []
        self.skipped_urls: list[dict] = []
        self._visited_categories: set[str] = set()
        self._discovered_sitemaps: set[str] = set()
        Path(self.output_dir).mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # Entry points
    # ------------------------------------------------------------------

    def start_requests(self):
        if self.seed_urls:
            for url in self.seed_urls:
                self._mark_found(url)
                callback = self._product_or_collect_callback()
                yield scrapy.Request(url, callback=callback, dont_filter=True)
            return

        # 1. Robots.txt — discover additional sitemaps
        for robots_url in self.robots_urls:
            yield scrapy.Request(
                robots_url,
                callback=self.parse_robots,
                dont_filter=True,
                errback=self._errback_ignore,
                meta={"handle_httpstatus_list": [403, 404]},
            )

        # 2. Sitemaps
        for sitemap_url in self.sitemap_urls:
            self._discovered_sitemaps.add(sitemap_url)
            yield scrapy.Request(sitemap_url, callback=self.parse_sitemap, dont_filter=True)

        # 3. Catalog root pages
        for root in self.catalog_roots:
            yield scrapy.Request(root, callback=self.parse_category, dont_filter=True)

    async def start(self):
        for request in self.start_requests():
            yield request

    # ------------------------------------------------------------------
    # Robots.txt — extract Sitemap directives
    # ------------------------------------------------------------------

    def parse_robots(self, response: Response):
        if response.status in (403, 404):
            return
        text = response.text
        for match in _ROBOTS_SITEMAP_RE.finditer(text):
            sitemap_url = match.group(1).strip()
            if sitemap_url not in self._discovered_sitemaps:
                self._discovered_sitemaps.add(sitemap_url)
                self.logger.info("Discovered sitemap from robots.txt: %s", sitemap_url)
                yield scrapy.Request(sitemap_url, callback=self.parse_sitemap, dont_filter=True)

    # ------------------------------------------------------------------
    # Sitemap parsing (XML sitemaps + sitemap indexes)
    # ------------------------------------------------------------------

    def parse_sitemap(self, response: Response):
        xml = response.selector
        xml.remove_namespaces()

        # Gather all <loc> from <sitemap> (index) and <url> (urlset)
        for loc in xml.xpath("//sitemap/loc/text() | //url/loc/text()").getall():
            url = canonicalize_url(loc.strip())
            self._mark_found(url)

            if url.endswith(".xml") or url.endswith(".xml.gz"):
                if url not in self._discovered_sitemaps:
                    self._discovered_sitemaps.add(url)
                    yield response.follow(url, callback=self.parse_sitemap, dont_filter=True)
            elif self.should_follow_product(url):
                request = self.schedule_url(response, url, self._product_or_collect_callback(), "sitemap_product")
                if request:
                    yield request
            elif self.should_follow_category(url):
                request = self.schedule_url(response, url, self.parse_category, "sitemap_category")
                if request:
                    yield request
            else:
                self.skipped_urls.append({"url": url, "reason": "filtered_from_sitemap"})

    # ------------------------------------------------------------------
    # Category / listing pages + pagination
    # ------------------------------------------------------------------

    def parse_category(self, response: Response):
        canonical = canonicalize_url(response.url)
        if canonical in self._visited_categories:
            return
        self._visited_categories.add(canonical)

        # Collect all hrefs
        hrefs: set[str] = set()
        for href in response.css("a::attr(href)").getall():
            hrefs.add(href)
        # data-href / data-url attributes sometimes used by JS-heavy sites
        for attr in ("data-href", "data-url"):
            for val in response.css(f"[{attr}]::attr({attr})").getall():
                hrefs.add(val)

        for href in hrefs:
            url = canonicalize_url(urljoin(response.url, href))
            self._mark_found(url)

            if self.should_follow_product(url):
                request = self.schedule_url(response, url, self._product_or_collect_callback(), "category_product")
                if request:
                    yield request
            elif self.should_follow_category(url):
                request = self.schedule_url(response, url, self.parse_category, "category_page")
                if request:
                    yield request

        # Follow pagination links (Bitrix: ?PAGEN_1=2, ?page=2, etc.)
        for page_request in self._extract_pagination(response):
            yield page_request

    def _extract_pagination(self, response: Response):
        """Discover next/all pagination pages in the category listing.

        Skips pages whose URL contains Bitrix filter params (arrFilter)
        to avoid exponential crawl growth from filter combinations.
        Uses schedule_url for proper deduplication across concurrent requests.
        """
        # Don't paginate through filtered listings — same products, different combos
        if self._has_filter_params(response.url):
            return

        # Look for explicit pagination blocks
        pager_links = response.css(
            ".module-pagination a::attr(href), "
            ".pagination a::attr(href), "
            ".bx-pagination a::attr(href), "
            ".nums a::attr(href), "
            "a.page-link::attr(href), "
            "a[class*='pagen']::attr(href), "
            "a[class*='next']::attr(href)"
        ).getall()

        # Also look for any link whose query contains PAGEN_
        for href in response.css("a::attr(href)").getall():
            if _PAGEN_RE.search(href) or "page=" in href.lower():
                pager_links.append(href)

        seen_this_page: set[str] = set()
        for href in pager_links:
            url = canonicalize_url(urljoin(response.url, href))
            # Skip filter-based pagination links
            if self._has_filter_params(url):
                continue
            if url in seen_this_page:
                continue
            seen_this_page.add(url)
            if self._is_same_category_page(response.url, url):
                # Use schedule_url for global deduplication
                request = self.schedule_url(response, url, self.parse_category, "pagination")
                if request:
                    self.logger.debug("Following pagination: %s", url)
                    yield request

    @staticmethod
    def _is_same_category_page(base_url: str, candidate_url: str) -> bool:
        """Check that the candidate URL is a paginated variant of the base category."""
        base_split = urlsplit(base_url)
        cand_split = urlsplit(candidate_url)
        return (
            base_split.scheme == cand_split.scheme
            and base_split.netloc == cand_split.netloc
            and base_split.path.rstrip("/") == cand_split.path.rstrip("/")
        )

    # ------------------------------------------------------------------
    # Product parsing
    # ------------------------------------------------------------------

    def parse_product(self, response: Response):
        try:
            product = extract_product(response)
        except Exception as exc:
            self.crawler.stats.inc_value("miele/parse_errors")
            debug_name = f"{abs(hash(response.url))}.html"
            debug_path = Path(self.output_dir) / "debug" / debug_name
            debug_path.parent.mkdir(parents=True, exist_ok=True)
            debug_path.write_bytes(response.body)
            self.failed_urls.append(
                {"url": response.url, "error": str(exc), "html_path": str(debug_path)}
            )
            self.logger.exception("Failed to parse %s", response.url)
            return

        # Even from a product page, extract any cross-links to other products
        for href in response.css("a::attr(href)").getall():
            url = canonicalize_url(urljoin(response.url, href))
            if self.should_follow_product(url) and url != canonicalize_url(response.url):
                self._mark_found(url)
                request = self.schedule_url(response, url, self._product_or_collect_callback(), "product_crosslink")
                if request:
                    yield request

        self.crawler.stats.inc_value(f"miele/parsed_{product.product_type}")
        yield product.model_dump(mode="json")

    def collect_url(self, response: Response):
        """In collect-urls mode: don't parse, just record the URL and follow cross-links."""
        canonical = canonicalize_url(response.url)
        self.crawler.stats.inc_value("miele/collected_urls")

        # Also discover cross-links from product pages
        for href in response.css("a::attr(href)").getall():
            url = canonicalize_url(urljoin(response.url, href))
            self._mark_found(url)
            if self.should_follow_product(url) and url != canonical:
                request = self.schedule_url(response, url, self.collect_url, "collect_crosslink")
                if request:
                    yield request
            elif self.should_follow_category(url):
                request = self.schedule_url(response, url, self.parse_category, "collect_category")
                if request:
                    yield request

    # ------------------------------------------------------------------
    # URL filtering helpers
    # ------------------------------------------------------------------

    def should_follow_product(self, url: str) -> bool:
        if self._is_disallowed(url):
            return False
        if "/market/" not in url:
            return False
        return url.endswith(".html")

    def should_follow_category(self, url: str) -> bool:
        if self._is_disallowed(url):
            return False
        if "/market/" not in url:
            return False
        if url.endswith(".html"):
            return False
        # Only follow clean directory paths; pagination is handled separately
        return url.endswith("/")

    def _is_disallowed(self, url: str) -> bool:
        lower = url.lower()
        if any(token in lower for token in self.disallowed_path_tokens):
            return True
        if ".pdf" in lower:
            return True
        return False

    @classmethod
    def _has_filter_params(cls, url: str) -> bool:
        """Return True if the URL contains Bitrix filter query params."""
        lower = url.lower()
        return any(tok in lower for tok in cls._FILTER_QUERY_TOKENS)

    # ------------------------------------------------------------------
    # Scheduling & bookkeeping
    # ------------------------------------------------------------------

    def _mark_found(self, url: str) -> None:
        if url not in self.found_urls:
            self.found_urls.add(url)
            self.crawler.stats.inc_value("miele/found_urls")

    def _product_or_collect_callback(self):
        return self.collect_url if self.collect_urls_only else self.parse_product

    def schedule_url(self, response: Response, url: str, callback, reason: str):
        if self.limit and len(self.scheduled_urls) >= self.limit:
            return None
        if url in self.scheduled_urls:
            return None
        self.scheduled_urls.add(url)
        self.crawler.stats.inc_value("miele/scheduled_urls")
        return response.follow(
            url,
            callback=callback,
            dont_filter=True,
            headers={"User-Agent": USER_AGENT},
            meta={"discovered_from": reason},
        )

    def _errback_ignore(self, failure):
        self.logger.debug("Ignored request error: %s", failure.getErrorMessage())

    def closed(self, reason: str) -> None:
        """Save all discovered product URLs to a file on spider close."""
        product_urls = sorted(
            url for url in self.found_urls if self.should_follow_product(url)
        )
        urls_path = Path(self.output_dir) / "discovered_urls.txt"
        urls_path.write_text("\n".join(product_urls), encoding="utf-8")
        self.logger.info(
            "Discovered %d product URLs total (%d scheduled). "
            "Saved to %s",
            len(product_urls),
            len(self.scheduled_urls),
            urls_path,
        )
