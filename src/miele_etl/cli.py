from __future__ import annotations

import argparse
import os
from pathlib import Path

from scrapy.crawler import CrawlerProcess
from scrapy.utils.project import get_project_settings

from .exporters import export_dataset
from .spiders.miele_catalog import MieleCatalogSpider


def main() -> None:
    # Ensure Scrapy finds our settings module even without scrapy.cfg
    os.environ.setdefault("SCRAPY_SETTINGS_MODULE", "miele_etl.settings")
    parser = build_parser()
    args = parser.parse_args()
    if args.command == "crawl":
        crawl(args.output_dir, args.limit, args.ignore_robots, args.seed_url, args.collect_urls)
    elif args.command == "export":
        export(args.raw, args.output_dir, args.download_media)
    elif args.command == "run":
        crawl(args.output_dir, args.limit, args.ignore_robots, args.seed_url, args.collect_urls)
        if not args.collect_urls:
            export(Path(args.output_dir) / "raw_items.jsonl", Path(args.output_dir), args.download_media)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="miele-etl")
    subparsers = parser.add_subparsers(dest="command", required=True)

    crawl_parser = subparsers.add_parser("crawl")
    crawl_parser.add_argument("--output-dir", default="output/run")
    crawl_parser.add_argument("--limit", type=int, default=0)
    crawl_parser.add_argument("--ignore-robots", action="store_true")
    crawl_parser.add_argument("--seed-url", action="append", default=[])
    crawl_parser.add_argument("--collect-urls", action="store_true",
                              help="Only discover and save product URLs without parsing")

    export_parser = subparsers.add_parser("export")
    export_parser.add_argument("--raw", type=Path, required=True)
    export_parser.add_argument("--output-dir", type=Path, required=True)
    export_parser.add_argument("--download-media", action="store_true")

    run_parser = subparsers.add_parser("run")
    run_parser.add_argument("--output-dir", default="output/run")
    run_parser.add_argument("--limit", type=int, default=0)
    run_parser.add_argument("--download-media", action="store_true")
    run_parser.add_argument("--ignore-robots", action="store_true")
    run_parser.add_argument("--seed-url", action="append", default=[])
    run_parser.add_argument("--collect-urls", action="store_true",
                              help="Only discover and save product URLs without parsing")
    return parser


def crawl(
    output_dir: str,
    limit: int,
    ignore_robots: bool = False,
    seed_urls: list[str] | None = None,
    collect_urls: bool = False,
) -> None:
    settings = get_project_settings()
    settings.set("JOBDIR", str(Path(output_dir) / ".scrapy-job"))
    if ignore_robots:
        settings.set("ROBOTSTXT_OBEY", False)
    process = CrawlerProcess(settings)
    process.crawl(
        MieleCatalogSpider,
        output_dir=output_dir,
        limit=limit,
        seed_urls=seed_urls or [],
        collect_urls=collect_urls,
    )
    process.start()


def export(raw: Path, output_dir: Path, download_media: bool) -> None:
    export_dataset(raw, output_dir, download_media=download_media)


if __name__ == "__main__":
    main()
