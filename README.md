# Miele ETL

Парсер и ETL-пайплайн для каталога `miele-store.ru` под миграцию на другой сайт.

## Что делает

- собирает URL из `sitemap.xml` и каталога `/market/`
- парсит обычные товары и комплекты
- сохраняет сырой слой в `raw_items.jsonl`
- пишет промежуточный `SQLite`
- выгружает нормализованные CSV
- опционально скачивает изображения и документы в `media/`
- строит `report.json` с QA-метриками

## Структура выгрузки

- `products.csv`
- `product_images.csv`
- `product_docs.csv`
- `product_specs.csv`
- `product_icon_features.csv`
- `kit_items.csv`
- `categories.csv`
- `raw_items.jsonl`
- `report.json`
- `media/`

## Установка

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -e .
```

## Запуск

Полный прогон:

```bash
miele-etl run --output-dir output/full --download-media
```

Только обход и сырой слой:

```bash
miele-etl crawl --output-dir output/crawl
```

Экспорт из уже собранного raw-слоя:

```bash
miele-etl export --raw output/crawl/raw_items.jsonl --output-dir output/export --download-media
```

Ограниченный тестовый прогон:

```bash
miele-etl crawl --output-dir output/smoke --limit 20
```

## Поведение парсера

- `ROBOTSTXT_OBEY = True`
- `DOWNLOAD_DELAY = 3.0`
- `CONCURRENT_REQUESTS = 2`
- `AUTOTHROTTLE_ENABLED = True`
- `HTTPCACHE_ENABLED = True`
- поддерживается `JOBDIR`, поэтому прогон можно возобновлять

## Примечания по данным

- `Код товара` и `Артикул` хранятся раздельно
- `Иконки преимуществ` не смешиваются с характеристиками
- документы комплектов сохраняются как `kit_component`, если блок явно относится к вложенному товару
- `child_product_key` у элементов комплекта вычисляется из canonical URL, поэтому позже матчит с отдельной карточкой каталога

