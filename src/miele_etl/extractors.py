from __future__ import annotations

import re
from typing import Iterable

from parsel import Selector

from .models import DocumentAsset, IconFeature, ImageAsset, KitItem, ParsedProduct, SpecItem
from .utils import (
    absolute_url,
    availability_from_schema,
    canonicalize_url,
    clean_html_fragment,
    detect_code_store,
    detect_country,
    extract_slug,
    html_to_text,
    is_video_url,
    join_text,
    make_product_key,
    map_doc_type,
    norm_space,
    original_image_url,
    parse_file_meta,
    parse_price,
)


SECTION_LABELS = ("Описание модели", "Описание комплекта", "Описание")
DISALLOWED_IMAGE_SUFFIXES = (".mp4", ".webm")
ARTICLE_MIELE_RE = re.compile(r"(miele|спецартикул)", re.I)


def extract_product(response) -> ParsedProduct:
    selector = response.selector
    base_url = response.url
    canonical_url = canonicalize_url(
        selector.xpath("string(//meta[@property='og:url']/@content)").get() or base_url
    )
    product_type = "kit" if is_kit(selector) else "simple"
    product_key = make_product_key(canonical_url)
    category_path = extract_category_path(selector)
    specs = extract_specs(selector)
    article, article_miele, article_miele_raw = extract_articles(specs)

    schema_scope = selector.xpath("(//div[contains(@class, 'js-ecom_product-detail')])[1]")
    price = parse_price(schema_scope.xpath("string(.//meta[@itemprop='price']/@content)").get())
    old_price = extract_old_price(selector)
    discount_percent = extract_discount(selector, price, old_price)
    availability = (
        join_text(selector.css(".card-info__availability::text").getall())
        or availability_from_schema(
            schema_scope.xpath("string(.//meta[@itemprop='availability']/@content)").get()
        )
    )
    country, country_flag_url = extract_country(selector, base_url)
    code_store = detect_code_store(
        selector.css(".card-info__product-code::text").get()
    )

    desc_text, desc_html = extract_long_description(selector, schema_scope, base_url)

    payload = ParsedProduct(
        product_key=product_key,
        slug=extract_slug(canonical_url),
        source_url=base_url,
        canonical_url=canonical_url,
        source_id=norm_space(schema_scope.xpath("./@data-id").get()),
        product_type=product_type,
        name=extract_name(selector),
        brand=norm_space(schema_scope.xpath("string(.//meta[@itemprop='brand']/@content)").get()) or "Miele",
        category_path=category_path,
        code_store=code_store,
        article=article,
        article_miele=article_miele,
        article_miele_raw=article_miele_raw,
        country=country,
        country_flag_url=country_flag_url,
        availability=availability,
        price=price,
        old_price=old_price,
        discount_percent=discount_percent,
        price_note=join_text(
            selector.css(".updating-prices *::text, .big-price-additional-info *::text").getall()
        ),
        description_short=join_text(selector.css(".card-info__description-text *::text").getall()),
        description_full=desc_text,
        description_full_html=desc_html,
        warranty=extract_warranty(selector),
        raw_title=norm_space(selector.xpath("string(//title)").get()),
        video_urls=extract_video_urls(selector, base_url),
        images=extract_images(selector, base_url),
        documents=extract_documents(selector, base_url, product_type),
        specs=specs if product_type != "kit" else [s for s in specs if s.group_name == "ОБЩИЕ ХАРАКТЕРИСТИКИ"],
        icon_features=extract_icon_features(selector, base_url),
        kit_items=extract_kit_items(selector, base_url) if product_type == "kit" else [],
    )
    add_warnings(payload)
    return payload


def is_kit(selector: Selector) -> bool:
    return bool(
        selector.css(".kit-contents").get()
        or "Комплект" in (selector.css("h1.page-title::text").get() or "")
    )


def extract_name(selector: Selector) -> str:
    page_title = join_text(selector.css("h1.page-title *::text").getall())
    schema_name = norm_space(
        selector.xpath("string((//div[contains(@class, 'js-ecom_product-detail')])[1]//meta[@itemprop='name']/@content)").get()
    )
    return page_title or schema_name or "Unknown"


def extract_category_path(selector: Selector) -> list[str]:
    names = [norm_space(value) for value in selector.css(".breadcrumbs__item [itemprop='name']::text").getall()]
    names = [value for value in names if value]
    if not names:
        return []
    if names[0].lower() == "miele":
        names = names[1:]
    if len(names) > 1:
        names = names[:-1]
    return names


def extract_country(selector: Selector, base_url: str = "") -> tuple[str | None, str | None]:
    """Return ``(country_name, flag_url)`` from the card-info-labels block."""
    for item in selector.css(".card-info-labels__item"):
        desc_text = join_text(item.css(".card-info-labels__item-desc *::text").getall())
        if not desc_text or "сделано в" not in desc_text.lower():
            continue
        # Extract country name: "Сделано в Германии" → "Германия" via detect_country
        country = detect_country(desc_text)
        # Extract flag icon URL from the <img> in the same block
        flag_src = (
            item.css(".card-info-labels__item-icon img::attr(data-src)").get()
            or item.css(".card-info-labels__item-icon img::attr(src)").get()
        )
        flag_url = absolute_url(base_url, flag_src) if flag_src else None
        return country, flag_url
    # Fallback: try specs table
    spec_country = next(
        (spec.spec_value for spec in extract_specs(selector) if spec.spec_name.lower() == "страна производства"),
        None,
    )
    return spec_country, None


def extract_warranty(selector: Selector) -> str | None:
    for node in selector.css(".card-info-labels__item-desc"):
        text = join_text(node.css("*::text").getall())
        if text and "гарантия" in text.lower():
            return text
    return None


def extract_images(selector: Selector, base_url: str) -> list[ImageAsset]:
    """Extract product images from the slider, preferring full-size originals.

    Bitrix stores images with ``data-srcset`` containing multiple resolutions:
        /upload/resize_cache/.../1106_880_1/img.jpg 768w,
        /upload/iblock/.../img.jpg 1280w
    We pick the largest (1280w) — the un-resized original.
    Video slides (mp4/webm) are skipped.
    """
    items: list[ImageAsset] = []
    for idx, node in enumerate(selector.css(".product-page-slider__swiper-slide"), start=1):
        # Skip video slides
        if node.css("video").get():
            continue

        a_tag = node.css("a")
        href = a_tag.attrib.get("href") if a_tag else None
        data_srcset = a_tag.attrib.get("data-srcset") if a_tag else None

        # Skip video hrefs that might appear without <video> tag
        if href and is_video_url(href):
            continue

        # Prefer full-size from data-srcset, fallback to href, then img src
        image_url = original_image_url(base_url, data_srcset, href)
        if not image_url:
            img_src = (
                node.css("img::attr(data-src)").get()
                or node.css("img::attr(src)").get()
            )
            image_url = absolute_url(base_url, img_src)

        if not image_url or is_video_url(image_url):
            continue

        items.append(
            ImageAsset(
                image_url=image_url,
                title=norm_space(node.css("img::attr(title)").get()),
                alt=norm_space(node.css("img::attr(alt)").get()),
                sort=idx,
            )
        )
    if items:
        return dedupe_images(items)

    # Fallback: schema.org meta images
    fallback = selector.xpath(
        "(//div[contains(@class, 'js-ecom_product-detail')])[1]//meta[@itemprop='image']/@content"
    ).getall()
    return [
        ImageAsset(image_url=absolute_url(base_url, value), sort=idx)
        for idx, value in enumerate(dict.fromkeys(fallback), start=1)
        if absolute_url(base_url, value)
    ]


def dedupe_images(items: list[ImageAsset]) -> list[ImageAsset]:
    deduped: list[ImageAsset] = []
    seen: set[str] = set()
    for item in items:
        if item.image_url in seen:
            continue
        seen.add(item.image_url)
        deduped.append(item)
    return deduped


def extract_documents(selector: Selector, base_url: str, product_type: str) -> list[DocumentAsset]:
    documents: list[DocumentAsset] = []
    blocks = selector.css(".sidebar-documentation")
    for block_index, block in enumerate(blocks, start=1):
        block_title = join_text(block.css(".sidebar-documentation__title *::text").getall())
        component_name = norm_space(block.css(".sidebar-documentation__title span::text").get())
        scope = "product"
        if product_type == "kit":
            scope = "kit_component" if component_name else "kit"
        for item_index, link in enumerate(block.css(".instruction-link"), start=1):
            title = join_text(link.css(".instruction-link__file-name *::text").getall()) or norm_space(link.attrib.get("title"))
            file_url = absolute_url(base_url, link.attrib.get("href"))
            file_ext, file_size = parse_file_meta(join_text(link.css(".instruction-link__file-format *::text").getall()))
            if not title or not file_url:
                continue
            documents.append(
                DocumentAsset(
                    doc_scope=scope,
                    component_name=component_name,
                    doc_type=map_doc_type(title),
                    title=title,
                    file_url=file_url,
                    file_ext=file_ext,
                    file_size_text=file_size,
                    sort=(block_index * 100) + item_index,
                )
            )
    return documents


def extract_icon_features(selector: Selector, base_url: str) -> list[IconFeature]:
    features: list[IconFeature] = []
    for index, node in enumerate(selector.css(".card-info__features-wrap > .glossary-tooltip"), start=1):
        title = join_text(node.css(".glossary-tooltip__title::text").getall()) or norm_space(node.css(".glossary-tooltip__icon img::attr(alt)").get())
        if not title:
            continue
        features.append(
            IconFeature(
                title=title,
                description=join_text(node.css(".glossary-tooltip__text *::text").getall()),
                glossary_url=absolute_url(base_url, node.css(".glossary-tooltip__link::attr(href)").get()),
                icon_url=absolute_url(base_url, node.css(".glossary-tooltip__icon img::attr(data-src), .glossary-tooltip__icon img::attr(src)").get()),
                image_url=absolute_url(base_url, node.css(".glossary-tooltip__img img::attr(data-src), .glossary-tooltip__img img::attr(src)").get()),
                sort=index,
            )
        )
    return features


def extract_specs(selector: Selector) -> list[SpecItem]:
    specs: list[SpecItem] = []
    for group_idx, block in enumerate(selector.css(".characteristics__block"), start=1):
        group_name = join_text(block.css(".characteristics__title *::text").getall())
        if not group_name:
            continue
        for spec_idx, row in enumerate(block.css(".characteristics__row"), start=1):
            spec_name = join_text(row.css(".characteristics__name *::text").getall())
            value_text = join_text(row.xpath(".//span[contains(@class, 'characteristics__property')]/text()").getall())
            if not value_text:
                value_text = join_text(row.css(".characteristics__property *::text").getall())
            if not spec_name or not value_text:
                continue
            specs.append(
                SpecItem(
                    group_name=group_name,
                    spec_name=spec_name,
                    spec_value=value_text,
                    spec_sort=(group_idx * 1000) + spec_idx,
                    raw_text=f"{spec_name}: {value_text}",
                )
            )
    return specs


def extract_articles(specs: list[SpecItem]) -> tuple[str | None, str | None, str | None]:
    article = None
    article_miele = None
    article_miele_raw = None
    for spec in specs:
        name = spec.spec_name.lower()
        if name == "артикул":
            article = spec.spec_value
        elif ARTICLE_MIELE_RE.search(name):
            article_miele = spec.spec_value
            article_miele_raw = spec.raw_text
    return article, article_miele, article_miele_raw


def extract_old_price(selector: Selector) -> int | None:
    candidates = selector.css(
        ".big-price__original-price::text, "
        ".big-price__old-price::text, "
        ".price-wrap__old-price::text, "
        ".old-price::text"
    ).getall()
    for value in candidates:
        price = parse_price(value)
        if price:
            return price
    return None


def extract_discount(selector: Selector, price: int | None, old_price: int | None) -> int | None:
    # Try to get discount from the page badge first: "-1%", "-15%"
    badge = norm_space(selector.css(".big-price__discount-value::text").get())
    if badge:
        digits = re.sub(r"[^\d]", "", badge)
        if digits:
            return int(digits)
    if not price or not old_price or old_price <= price:
        return None
    return round((old_price - price) / old_price * 100)


def extract_long_description(
    selector: Selector, schema_scope: Selector, base_url: str
) -> tuple[str | None, str | None]:
    """Return (plain_text, clean_html) for the product description.

    Primary source: ``.product-description__text`` contains clean semantic HTML
    (paragraphs, bold, lists) with the real product description.
    Falls back to the legacy XPath-based approach and then to schema.org metadata.
    """
    # --- Primary: .product-description__text (Bitrix theme block) ---
    desc_node = selector.css(".product-description__text")
    if desc_node:
        # Get inner HTML; the node may contain a text-compressor wrapper
        raw_html = desc_node.get()
        if raw_html:
            # Remove the outer wrapper tag added by .get()
            inner_html = _strip_outer_tag(raw_html)
            text = html_to_text(inner_html)
            html = clean_html_fragment(inner_html)
            if text:
                return text, html

    # --- Fallback: heading-based section search ---
    for label in SECTION_LABELS:
        text = find_section_text(selector, label)
        if text:
            return text, None

    # --- Last resort: schema.org / meta description ---
    schema_description = norm_space(
        schema_scope.xpath("string(.//meta[@itemprop='description']/@content)").get()
    )
    meta_description = norm_space(
        selector.xpath("string(//meta[@name='description']/@content)").get()
    )
    return (schema_description or meta_description), None


def _strip_outer_tag(html: str) -> str:
    """Remove the outermost HTML tag, keeping inner content.

    ``'<div class=\"x\">inner</div>'`` → ``'inner'``
    """
    html = html.strip()
    first_close = html.find(">")
    last_open = html.rfind("</")
    if first_close > 0 and last_open > first_close:
        return html[first_close + 1 : last_open]
    return html


def find_section_text(selector: Selector, label: str) -> str | None:
    xpath = (
        f"//*[self::h2 or self::h3 or self::div or self::span]"
        f"[normalize-space()='{label}' or .//text()[normalize-space()='{label}']]"
    )
    heading = selector.xpath(xpath)
    if not heading:
        return None
    # Collect text from the immediately following sibling(s) only,
    # stopping before the next major section heading.
    texts: list[str] = []
    for node in heading.xpath("./following-sibling::*[position() <= 3]"):
        # Stop if we hit another section heading
        node_class = node.attrib.get("class", "")
        if "characteristics" in node_class or "title-h2" in node_class:
            break
        texts.extend(node.css("*::text").getall())
    if not texts:
        for node in heading.xpath("./parent::*/following-sibling::*[position() <= 3]"):
            node_class = node.attrib.get("class", "")
            if "characteristics" in node_class or "title-h2" in node_class:
                break
            texts.extend(node.css("*::text").getall())
    return join_text(texts)


def extract_video_urls(selector: Selector, base_url: str) -> list[str]:
    """Extract video URLs from product page slider and video sections."""
    urls: list[str] = []
    seen: set[str] = set()

    # 1. Video slides in product slider
    for slide in selector.css(".product-page-slider__swiper-slide"):
        for source in slide.css("video source::attr(data-src), video source::attr(src)"):
            url = absolute_url(base_url, source.get())
            if url and url not in seen:
                seen.add(url)
                urls.append(url)
        # Also check a[href] for direct video links
        href = absolute_url(base_url, slide.css("a::attr(href)").get())
        if href and is_video_url(href) and href not in seen:
            seen.add(href)
            urls.append(href)

    # 2. Dedicated video section
    for video_link in selector.css(".product-video a::attr(href), .video-section a::attr(href)"):
        url = absolute_url(base_url, video_link.get())
        if url and is_video_url(url) and url not in seen:
            seen.add(url)
            urls.append(url)

    return urls


def extract_kit_items(selector: Selector, base_url: str) -> list[KitItem]:
    items: list[KitItem] = []
    for index, node in enumerate(selector.css(".kit-contents .kit-card"), start=1):
        # Primary link: the title-link with subcategory + title
        link_node = node.css("a.kit-card__type-and-title, a.js-ecom_product-link")
        child_url = absolute_url(
            base_url,
            link_node.attrib.get("href") if link_node else None,
        )
        if not child_url:
            # Fallback to any <a> with href inside the card
            child_url = absolute_url(
                base_url,
                node.css("a[href]::attr(href)").get(),
            )

        child_name = join_text(node.css(".card-type-and-title *::text").getall())
        if not child_name:
            child_name = join_text(node.css("a.kit-card__type-and-title *::text").getall())

        child_price = parse_price(
            join_text(node.css(".price-wrap__price *::text").getall())
            or join_text(node.css(".kit-card__price *::text").getall())
        )

        # data-id on the card element
        child_source_id = norm_space(node.attrib.get("data-id"))

        # Slug = symbolic code from URL (last path segment without .html)
        child_slug = extract_slug(child_url)

        country = None
        for text in node.css(".card-labels__item::attr(data-announcing), .card-labels__item img::attr(alt)").getall():
            normalized = detect_country(text)
            if normalized and normalized != text:
                country = normalized
                break

        items.append(
            KitItem(
                child_name=child_name or "Unknown child",
                child_url=child_url,
                child_slug=child_slug,
                child_source_id=child_source_id,
                child_price=child_price,
                child_country=country,
                child_product_key=make_product_key(child_url) if child_url else None,
                sort=index,
            )
        )
    return items


def add_warnings(product: ParsedProduct) -> None:
    if not product.category_path:
        product.warnings.append("missing_category_path")
    if not (product.code_store or product.article):
        product.warnings.append("missing_identifier")
    if not product.images:
        product.warnings.append("missing_images")
    if product.product_type == "kit" and not product.kit_items:
        product.warnings.append("missing_kit_items")
    if not product.documents:
        product.warnings.append("missing_documents")
