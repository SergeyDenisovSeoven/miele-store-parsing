from __future__ import annotations

import json
import sqlite3
from pathlib import Path


class RawJsonlPipeline:
    @classmethod
    def from_crawler(cls, crawler):
        pipeline = cls()
        pipeline.crawler = crawler
        return pipeline

    def open_spider(self, spider=None) -> None:
        spider = spider or self.crawler.spider
        self.output_dir = Path(spider.output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.handle = (self.output_dir / "raw_items.jsonl").open("a", encoding="utf-8")

    def close_spider(self, spider=None) -> None:
        self.handle.close()

    def process_item(self, item, spider=None):
        self.handle.write(json.dumps(item, ensure_ascii=False, default=str) + "\n")
        return item


class SQLitePipeline:
    @classmethod
    def from_crawler(cls, crawler):
        pipeline = cls()
        pipeline.crawler = crawler
        return pipeline

    def open_spider(self, spider=None) -> None:
        spider = spider or self.crawler.spider
        db_path = Path(spider.output_dir) / "intermediate.sqlite"
        self.connection = sqlite3.connect(db_path)
        self.connection.execute(
            """
            create table if not exists parsed_items (
                product_key text primary key,
                source_url text not null,
                canonical_url text not null,
                source_id text,
                product_type text not null,
                name text not null,
                code_store text,
                article text,
                price integer,
                availability text,
                parse_status text,
                parsed_at text,
                raw_json text not null
            )
            """
        )
        self.connection.commit()

    def close_spider(self, spider=None) -> None:
        self.connection.commit()
        self.connection.close()

    def process_item(self, item, spider=None):
        self.connection.execute(
            """
            insert into parsed_items (
                product_key, source_url, canonical_url, source_id, product_type, name,
                code_store, article, price, availability, parse_status, parsed_at, raw_json
            ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            on conflict(product_key) do update set
                source_url=excluded.source_url,
                canonical_url=excluded.canonical_url,
                source_id=excluded.source_id,
                product_type=excluded.product_type,
                name=excluded.name,
                code_store=excluded.code_store,
                article=excluded.article,
                price=excluded.price,
                availability=excluded.availability,
                parse_status=excluded.parse_status,
                parsed_at=excluded.parsed_at,
                raw_json=excluded.raw_json
            """,
            (
                item["product_key"],
                item["source_url"],
                item["canonical_url"],
                item.get("source_id"),
                item["product_type"],
                item["name"],
                item.get("code_store"),
                item.get("article"),
                item.get("price"),
                item.get("availability"),
                item.get("parse_status"),
                item.get("parsed_at"),
                json.dumps(item, ensure_ascii=False, default=str),
            ),
        )
        self.connection.commit()
        return item


class RunStatsPipeline:
    @classmethod
    def from_crawler(cls, crawler):
        pipeline = cls()
        pipeline.crawler = crawler
        return pipeline

    def open_spider(self, spider=None) -> None:
        spider = spider or self.crawler.spider
        self.output_dir = Path(spider.output_dir)

    def close_spider(self, spider=None) -> None:
        spider = spider or self.crawler.spider
        stats = spider.crawler.stats.get_stats()
        payload = {
            "found_urls": stats.get("miele/found_urls", 0),
            "scheduled_urls": stats.get("miele/scheduled_urls", 0),
            "parsed_items": stats.get("item_scraped_count", 0),
            "parsed_simple": stats.get("miele/parsed_simple", 0),
            "parsed_kit": stats.get("miele/parsed_kit", 0),
            "failed_urls": spider.failed_urls,
            "skipped_urls": spider.skipped_urls,
        }
        (self.output_dir / "crawl_stats.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def process_item(self, item, spider=None):
        return item
