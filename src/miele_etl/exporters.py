from __future__ import annotations

import hashlib
import json
import logging
import mimetypes
import re
import time
import urllib.request
from pathlib import Path
from typing import Iterable, Sequence

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .models import ParsedProduct
from .qa import QACollector
from .utils import absolute_url, extract_slug, make_product_key, write_csv, write_json

logger = logging.getLogger(__name__)


PRODUCT_FIELDS = [
    "slug",
    "source_url",
    "source_id",
    "product_type",
    "name",
    "brand",
    "category_path",
    "category_leaf",
    "code_store",
    "article",
    "article_miele",
    "country",
    "country_flag_url",
    "availability",
    "price",
    "old_price",
    "discount_percent",
    "price_note",
    "description_short",
    "description_full",
    "description_full_html",
    "warranty",
    "raw_title",
    "parse_status",
    "parsed_at",
    "video_url",
]

IMAGE_FIELDS = ["slug", "image_url", "title", "alt", "local_path", "sort"]
DOC_FIELDS = [
    "slug",
    "doc_scope",
    "component_name",
    "doc_type",
    "title",
    "file_url",
    "file_ext",
    "file_size_text",
    "local_path",
    "sort",
]
SPEC_FIELDS = ["slug", "group_name", "spec_name", "spec_value", "spec_sort", "raw_text"]
ICON_FIELDS = ["slug", "title", "description", "glossary_url", "icon_url", "image_url", "sort"]
KIT_FIELDS = ["kit_slug", "child_name", "child_url", "child_slug", "child_source_id", "child_price", "child_country", "sort"]
CATEGORY_FIELDS = ["category_key", "parent_key", "name", "slug", "level", "full_path"]


class MediaDownloader:
    def __init__(self, media_root: Path, user_agent: str = "miele-etl/0.1", pause: float = 0.1) -> None:
        self.media_root = media_root
        self.user_agent = user_agent
        self.pause = pause
        self.media_root.mkdir(parents=True, exist_ok=True)

    def fetch(self, url: str, folder: str, explicit_ext: str | None = None) -> str | None:
        target_dir = self.media_root / folder
        target_dir.mkdir(parents=True, exist_ok=True)
        suffix = self._detect_suffix(url, explicit_ext)
        target_path = target_dir / f"{make_product_key(url)}{suffix}"
        if target_path.exists():
            return str(target_path.relative_to(self.media_root.parent))
        try:
            request = urllib.request.Request(url, headers={"User-Agent": self.user_agent})
            with urllib.request.urlopen(request, timeout=60) as response:
                target_path.write_bytes(response.read())
            time.sleep(self.pause)
            return str(target_path.relative_to(self.media_root.parent))
        except Exception:
            return None

    def _detect_suffix(self, url: str, explicit_ext: str | None) -> str:
        if explicit_ext:
            return f".{explicit_ext.lower().lstrip('.')}"
        mime_guess, _ = mimetypes.guess_type(url)
        if mime_guess:
            ext = mimetypes.guess_extension(mime_guess)
            if ext:
                return ext
        suffix = Path(url.split("?", 1)[0]).suffix
        return suffix or ".bin"


def load_raw_items(path: Path) -> list[ParsedProduct]:
    """Load items from JSONL, deduplicating by source_url (keeps last occurrence)."""
    total = 0
    seen: dict[str, ParsedProduct] = {}
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            total += 1
            item = ParsedProduct.model_validate_json(line)
            seen[item.source_url] = item
    logger.info("Loaded %d raw lines -> %d unique products", total, len(seen))
    return list(seen.values())


def write_excel(
    filepath: Path,
    sheets: Sequence[tuple[str, list[str], list[dict]]],
) -> None:
    """Write multiple sheets into a single .xlsx workbook.

    *sheets* is a sequence of ``(sheet_name, field_names, rows)`` tuples.
    Each sheet gets a styled frozen header row and auto-adjusted column widths.
    """
    HEADER_FONT = Font(bold=True, color="FFFFFF", size=11)
    HEADER_FILL = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
    HEADER_ALIGN = Alignment(horizontal="center", vertical="center", wrap_text=True)
    CELL_ALIGN = Alignment(vertical="top", wrap_text=False)
    MAX_COL_WIDTH = 60
    MIN_COL_WIDTH = 10

    wb = Workbook()
    # Remove the default empty sheet
    wb.remove(wb.active)

    for sheet_name, fields, rows in sheets:
        ws = wb.create_sheet(title=sheet_name)

        # Header row
        for col_idx, field in enumerate(fields, start=1):
            cell = ws.cell(row=1, column=col_idx, value=field)
            cell.font = HEADER_FONT
            cell.fill = HEADER_FILL
            cell.alignment = HEADER_ALIGN

        # Data rows
        for row_idx, row_dict in enumerate(rows, start=2):
            for col_idx, field in enumerate(fields, start=1):
                value = row_dict.get(field)
                ws.cell(row=row_idx, column=col_idx, value=value)

        # Auto-fit column widths
        for col_idx, field in enumerate(fields, start=1):
            max_len = len(str(field))
            for row_idx in range(2, min(len(rows) + 2, 502)):  # sample first 500 rows
                val = rows[row_idx - 2].get(field)
                if val is not None:
                    max_len = max(max_len, min(len(str(val)), MAX_COL_WIDTH))
            width = max(min(max_len + 3, MAX_COL_WIDTH), MIN_COL_WIDTH)
            ws.column_dimensions[get_column_letter(col_idx)].width = width

        # Freeze header row
        ws.freeze_panes = "A2"
        # Auto-filter
        if rows:
            ws.auto_filter.ref = f"A1:{get_column_letter(len(fields))}{len(rows) + 1}"

    wb.save(filepath)
    logger.info("Excel saved: %s (%d sheets)", filepath, len(sheets))


def export_dataset(raw_path: Path, output_dir: Path, download_media: bool = False) -> dict:
    output_dir.mkdir(parents=True, exist_ok=True)
    items = load_raw_items(raw_path)
    qa = QACollector()
    downloader = MediaDownloader(output_dir / "media") if download_media else None

    products_rows: list[dict] = []
    image_rows: list[dict] = []
    doc_rows: list[dict] = []
    spec_rows: list[dict] = []
    icon_rows: list[dict] = []
    kit_rows: list[dict] = []
    category_rows = build_category_rows(items)

    for item in items:
        qa.add(item)
        slug = item.slug or extract_slug(item.source_url)
        category_path = " > ".join(item.category_path)
        category_leaf = item.category_path[-1] if item.category_path else None
        products_rows.append(
            {
                "slug": slug,
                "source_url": item.source_url,
                "source_id": item.source_id,
                "product_type": item.product_type,
                "name": item.name,
                "brand": item.brand,
                "category_path": category_path,
                "category_leaf": category_leaf,
                "code_store": item.code_store,
                "article": item.article,
                "article_miele": item.article_miele,
                "country": item.country,
                "country_flag_url": item.country_flag_url,
                "availability": item.availability,
                "price": item.price,
                "old_price": item.old_price,
                "discount_percent": item.discount_percent,
                "price_note": item.price_note,
                "description_short": item.description_short,
                "description_full": item.description_full,
                "description_full_html": item.description_full_html,
                "warranty": item.warranty,
                "raw_title": item.raw_title,
                "parse_status": item.parse_status,
                "parsed_at": item.parsed_at.isoformat(),
                "video_url": _pick_video_url(item.video_urls),
            }
        )

        for image in item.images:
            local_path = downloader.fetch(image.image_url, "images") if downloader else None
            image_rows.append(
                {
                    "slug": slug,
                    "image_url": image.image_url,
                    "title": image.title,
                    "alt": image.alt,
                    "local_path": local_path,
                    "sort": image.sort,
                }
            )

        for doc in item.documents:
            local_path = downloader.fetch(doc.file_url, "docs", explicit_ext=doc.file_ext) if downloader else None
            doc_rows.append(
                {
                    "slug": slug,
                    "doc_scope": doc.doc_scope,
                    "component_name": doc.component_name,
                    "doc_type": doc.doc_type,
                    "title": doc.title,
                    "file_url": doc.file_url,
                    "file_ext": doc.file_ext,
                    "file_size_text": doc.file_size_text,
                    "local_path": local_path,
                    "sort": doc.sort,
                }
            )

        for spec in item.specs:
            spec_rows.append(
                {
                    "slug": slug,
                    "group_name": spec.group_name,
                    "spec_name": spec.spec_name,
                    "spec_value": spec.spec_value,
                    "spec_sort": spec.spec_sort,
                    "raw_text": spec.raw_text,
                }
            )

        for icon in item.icon_features:
            icon_rows.append(
                {
                    "slug": slug,
                    "title": icon.title,
                    "description": icon.description,
                    "glossary_url": icon.glossary_url,
                    "icon_url": icon.icon_url,
                    "image_url": icon.image_url,
                    "sort": icon.sort,
                }
            )

        for kit_item in item.kit_items:
            kit_rows.append(
                {
                    "kit_slug": slug,
                    "child_name": kit_item.child_name,
                    "child_url": kit_item.child_url,
                    "child_slug": kit_item.child_slug,
                    "child_source_id": kit_item.child_source_id,
                    "child_price": kit_item.child_price,
                    "child_country": kit_item.child_country,
                    "sort": kit_item.sort,
                }
            )

    write_csv(output_dir / "products.csv", PRODUCT_FIELDS, products_rows)
    write_csv(output_dir / "product_images.csv", IMAGE_FIELDS, image_rows)
    write_csv(output_dir / "product_docs.csv", DOC_FIELDS, doc_rows)
    write_csv(output_dir / "product_specs.csv", SPEC_FIELDS, spec_rows)
    write_csv(output_dir / "product_icon_features.csv", ICON_FIELDS, icon_rows)
    write_csv(output_dir / "kit_items.csv", KIT_FIELDS, kit_rows)
    write_csv(output_dir / "categories.csv", CATEGORY_FIELDS, category_rows)

    # ── JSON exports: products + categories ──────────────────
    products_json = []
    for item in items:
        slug = item.slug or extract_slug(item.source_url)
        local_images = []
        for img in item.images:
            lp = downloader.fetch(img.image_url, "images") if downloader else None
            local_images.append({
                "image_url": img.image_url,
                "title": img.title,
                "alt": img.alt,
                "local_path": lp,
                "sort": img.sort,
            })
        local_docs = []
        for doc in item.documents:
            lp = downloader.fetch(doc.file_url, "docs", explicit_ext=doc.file_ext) if downloader else None
            local_docs.append({
                "doc_scope": doc.doc_scope,
                "component_name": doc.component_name,
                "doc_type": doc.doc_type,
                "title": doc.title,
                "file_url": doc.file_url,
                "file_ext": doc.file_ext,
                "file_size_text": doc.file_size_text,
                "local_path": lp,
                "sort": doc.sort,
            })

        products_json.append({
            "slug": slug,
            "source_url": item.source_url,
            "source_id": item.source_id,
            "product_type": item.product_type,
            "name": item.name,
            "brand": item.brand,
            "category_path": list(item.category_path),
            "code_store": item.code_store,
            "article": item.article,
            "article_miele": item.article_miele,
            "country": item.country,
            "country_flag_url": item.country_flag_url,
            "availability": item.availability,
            "price": item.price,
            "old_price": item.old_price,
            "discount_percent": item.discount_percent,
            "price_note": item.price_note,
            "description_short": item.description_short,
            "description_full": item.description_full,
            "description_full_html": item.description_full_html,
            "warranty": item.warranty,
            "video_url": _pick_video_url(item.video_urls),
            "parsed_at": item.parsed_at.isoformat(),
            "images": local_images,
            "documents": local_docs,
            "specs": {
                _spec_xml_id(s.spec_name): s.spec_value
                for s in item.specs
            },
            "icon_features": [
                _icon_xml_id(ic.description)
                for ic in item.icon_features
            ],
            "kit_items": [
                {
                    "child_name": ki.child_name,
                    "child_url": ki.child_url,
                    "child_slug": ki.child_slug,
                    "child_source_id": ki.child_source_id,
                    "child_price": ki.child_price,
                    "child_country": ki.child_country,
                }
                for ki in item.kit_items
            ],
        })

    write_json(output_dir / "products.json", products_json)
    write_json(output_dir / "categories.json", _build_category_tree(items))

    # ── Icon features reference dictionary ───────────────────
    icon_ref, icon_product_links = _build_icon_reference(items)
    write_json(output_dir / "icon_features.json", icon_ref)

    # ── Specs reference dictionary ───────────────────────────
    specs_ref = _build_specs_reference(items)
    write_json(output_dir / "specs_reference.json", specs_ref)

    logger.info(
        "JSON saved: products.json (%d), categories.json, icon_features.json (%d unique), "
        "specs_reference.json (%d groups, %d props)",
        len(products_json), len(icon_ref),
        len(specs_ref.get("groups", [])), len(specs_ref.get("properties", [])),
    )

    # ── Consolidated Excel workbook ──────────────────────────
    write_excel(
        output_dir / "catalog.xlsx",
        [
            ("Товары", PRODUCT_FIELDS, products_rows),
            ("Изображения", IMAGE_FIELDS, image_rows),
            ("Документы", DOC_FIELDS, doc_rows),
            ("Характеристики", SPEC_FIELDS, spec_rows),
            ("Иконки", ICON_FIELDS, icon_rows),
            ("Комплекты", KIT_FIELDS, kit_rows),
            ("Категории", CATEGORY_FIELDS, category_rows),
        ],
    )

    report = qa.as_dict()
    report["products_csv_rows"] = len(products_rows)
    report["images_csv_rows"] = len(image_rows)
    report["docs_csv_rows"] = len(doc_rows)
    report["specs_csv_rows"] = len(spec_rows)
    report["icons_csv_rows"] = len(icon_rows)
    report["kit_items_csv_rows"] = len(kit_rows)

    crawl_stats = raw_path.parent / "crawl_stats.json"
    if crawl_stats.exists():
        report["crawl"] = json.loads(crawl_stats.read_text(encoding="utf-8"))
    write_json(output_dir / "report.json", report)
    return report


def build_category_rows(items: Iterable[ParsedProduct]) -> list[dict]:
    rows: list[dict] = []
    seen: set[str] = set()
    for item in items:
        parent_key = None
        parts: list[str] = []
        for level, name in enumerate(item.category_path, start=1):
            parts.append(name)
            full_path = " > ".join(parts)
            category_key = make_product_key(full_path)
            if category_key in seen:
                parent_key = category_key
                continue
            seen.add(category_key)
            rows.append(
                {
                    "category_key": category_key,
                    "parent_key": parent_key,
                    "name": name,
                    "slug": slugify(name),
                    "level": level,
                    "full_path": full_path,
                }
            )
            parent_key = category_key
    return rows


def slugify(value: str) -> str:
    result = []
    for char in value.lower():
        if char.isalnum():
            result.append(char)
        elif char in {" ", "-", "_", "/"}:
            result.append("-")
    slug = "".join(result).strip("-")
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug or "category"


def _build_category_tree(items: Iterable[ParsedProduct]) -> list[dict]:
    """Build a nested category tree from product category paths.

    Returns a list of root-level category nodes, each with a ``children``
    list that may contain further nested nodes.  Every leaf/branch also
    carries ``product_slugs`` — the slugs of products that belong directly
    to that category level.
    """
    tree: dict[str, dict] = {}  # full_path -> node

    # First pass: build all nodes
    for item in items:
        slug = item.slug or extract_slug(item.source_url)
        parts: list[str] = []
        for name in item.category_path:
            parts.append(name)
            full_path = " > ".join(parts)
            if full_path not in tree:
                tree[full_path] = {
                    "name": name,
                    "slug": slugify(name),
                    "full_path": full_path,
                    "children": [],
                    "product_slugs": [],
                }
        # assign product to its deepest category
        if item.category_path:
            leaf_path = " > ".join(item.category_path)
            if slug:
                tree[leaf_path]["product_slugs"].append(slug)

    # Second pass: build parent-child links
    roots: list[dict] = []
    for full_path, node in tree.items():
        parts = full_path.split(" > ")
        if len(parts) == 1:
            roots.append(node)
        else:
            parent_path = " > ".join(parts[:-1])
            if parent_path in tree:
                parent = tree[parent_path]
                if node not in parent["children"]:
                    parent["children"].append(node)

    return roots


def _icon_xml_id(description: str | None) -> str:
    """Generate a stable XML_ID from an icon feature description."""
    text = (description or "").strip()
    return hashlib.md5(text.encode("utf-8")).hexdigest()[:16]


def _pick_video_url(video_urls: list[str]) -> str | None:
    """Pick a single video URL, preferring .mp4 over other formats."""
    if not video_urls:
        return None
    for url in video_urls:
        if url.lower().endswith(".mp4"):
            return url
    return video_urls[0]


def _build_icon_reference(items: Iterable[ParsedProduct]) -> tuple[list[dict], dict]:
    """Build a deduplicated icon features reference dictionary.

    Returns ``(reference_list, product_links)`` where:
    - ``reference_list`` — unique icon features with ``xml_id``
    - ``product_links`` — mapping ``xml_id → [slugs]`` (which products use it)
    """
    ref: dict[str, dict] = {}  # xml_id → icon dict
    links: dict[str, list[str]] = {}  # xml_id → product slugs

    for item in items:
        slug = item.slug or extract_slug(item.source_url)
        for ic in item.icon_features:
            xml_id = _icon_xml_id(ic.description)
            if xml_id not in ref:
                ref[xml_id] = {
                    "xml_id": xml_id,
                    "title": ic.title,
                    "description": ic.description,
                    "glossary_url": ic.glossary_url,
                    "icon_url": ic.icon_url,
                    "image_url": ic.image_url,
                }
                links[xml_id] = []
            if slug and slug not in links[xml_id]:
                links[xml_id].append(slug)

    # Attach product_slugs to each reference entry
    result = []
    for xml_id, entry in ref.items():
        entry["product_slugs"] = links.get(xml_id, [])
        result.append(entry)

    return result, links


# ── Specs reference helpers ──────────────────────────────────

# Keywords in spec name that indicate a "list" (enum) type property
_LIST_KEYWORDS = re.compile(
    r"вид|тип|режим|способ|цвет|материал|покрытие|класс|стиль",
    re.I,
)


def _bitrix_code(name: str, max_words: int = 4) -> str:
    """Generate a Bitrix-style symbolic code from a Russian name.

    Transliterates Cyrillic → Latin, keeps only A-Z, 0-9, underscores.
    Limits to *max_words* words; appends a short hash if truncated
    to preserve uniqueness.
    """
    _TRANSLIT = {
        "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e",
        "ё": "e", "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k",
        "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r",
        "с": "s", "т": "t", "у": "u", "ф": "f", "х": "kh", "ц": "ts",
        "ч": "ch", "ш": "sh", "щ": "shch", "ъ": "", "ы": "y", "ь": "",
        "э": "e", "ю": "yu", "я": "ya",
    }
    result: list[str] = []
    for ch in name.lower():
        if ch in _TRANSLIT:
            result.append(_TRANSLIT[ch])
        elif ch.isascii() and ch.isalnum():
            result.append(ch)
        elif ch in {" ", "-", "/", ",", "."}:
            result.append("_")
    full_code = "_".join(part for part in "".join(result).split("_") if part).upper()

    words = full_code.split("_")
    if len(words) <= max_words:
        return full_code
    # Truncate and append short hash for uniqueness
    short_hash = hashlib.md5(full_code.encode()).hexdigest()[:4].upper()
    return "_".join(words[:max_words]) + "_" + short_hash


def _spec_xml_id(spec_name: str) -> str:
    return _bitrix_code(spec_name)


def _group_xml_id(group_name: str) -> str:
    return _bitrix_code(group_name)


def _spec_type(spec_name: str) -> str:
    """Determine Bitrix property type: 'L' (list) or 'S' (string)."""
    return "L" if _LIST_KEYWORDS.search(spec_name) else "S"


def _build_specs_reference(items: Iterable[ParsedProduct]) -> dict:
    """Build a specs reference dictionary for Bitrix import.

    Returns a dict with:
    - ``groups`` — property group definitions with xml_id, name, sort
    - ``properties`` — unique spec definitions with xml_id, name, type,
      group_xml_id, unique values, and product_count
    """
    # Collect groups and properties in encounter order
    groups_order: dict[str, int] = {}  # group_name → sort
    props: dict[str, dict] = {}  # spec_xml_id → prop info

    for item in items:
        for spec in item.specs:
            # Track group
            if spec.group_name not in groups_order:
                groups_order[spec.group_name] = (len(groups_order) + 1) * 100

            xml_id = _spec_xml_id(spec.spec_name)
            if xml_id not in props:
                props[xml_id] = {
                    "xml_id": xml_id,
                    "name": spec.spec_name,
                    "type": _spec_type(spec.spec_name),
                    "group_xml_id": _group_xml_id(spec.group_name),
                    "values": [],
                    "product_slugs": [],
                }
            prop = props[xml_id]
            # Collect unique values
            if spec.spec_value and spec.spec_value not in prop["values"]:
                prop["values"].append(spec.spec_value)
            # Track products
            slug = item.slug or extract_slug(item.source_url)
            if slug and slug not in prop["product_slugs"]:
                prop["product_slugs"].append(slug)

    groups_list = [
        {
            "xml_id": _group_xml_id(name),
            "name": name,
            "sort": sort,
        }
        for name, sort in groups_order.items()
    ]

    properties_list = list(props.values())
    # Add product_count for convenience
    for p in properties_list:
        p["product_count"] = len(p["product_slugs"])

    return {
        "groups": groups_list,
        "properties": properties_list,
    }
