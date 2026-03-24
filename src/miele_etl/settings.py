BOT_NAME = "miele_etl"

SPIDER_MODULES = ["miele_etl.spiders"]
NEWSPIDER_MODULE = "miele_etl.spiders"

ROBOTSTXT_OBEY = True
DOWNLOAD_DELAY = 3.0
RANDOMIZE_DOWNLOAD_DELAY = True
CONCURRENT_REQUESTS = 2
CONCURRENT_REQUESTS_PER_DOMAIN = 2
RETRY_ENABLED = True
RETRY_TIMES = 5
RETRY_HTTP_CODES = [408, 429, 500, 502, 503, 504, 522, 524]
AUTOTHROTTLE_ENABLED = True
AUTOTHROTTLE_START_DELAY = 3.0
AUTOTHROTTLE_MAX_DELAY = 15.0
AUTOTHROTTLE_TARGET_CONCURRENCY = 1.0
COOKIES_ENABLED = False
HTTPCACHE_ENABLED = True
HTTPCACHE_IGNORE_HTTP_CODES = [500, 502, 503, 504, 522, 524]
REQUEST_FINGERPRINTER_IMPLEMENTATION = "2.7"
TWISTED_REACTOR = "twisted.internet.asyncioreactor.AsyncioSelectorReactor"
FEED_EXPORT_ENCODING = "utf-8"
LOG_LEVEL = "INFO"

DEFAULT_REQUEST_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ru,en;q=0.8",
}

USER_AGENT = "miele-etl/0.1 (+catalog migration; respect robots and crawl-delay)"

ITEM_PIPELINES = {
    "miele_etl.pipelines.RawJsonlPipeline": 100,
    "miele_etl.pipelines.SQLitePipeline": 200,
    "miele_etl.pipelines.RunStatsPipeline": 900,
}

