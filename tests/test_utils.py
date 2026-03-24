import unittest

from miele_etl.utils import canonicalize_url, map_doc_type, parse_file_meta, parse_price


class UtilsTestCase(unittest.TestCase):
    def test_parse_price(self):
        self.assertEqual(parse_price("396 500 руб."), 396500)

    def test_parse_file_meta(self):
        self.assertEqual(parse_file_meta("pdf, 2.46 MB"), ("pdf", "2.46 MB"))

    def test_doc_type_mapping(self):
        self.assertEqual(map_doc_type("Инструкция по установке"), "installation_manual")
        self.assertEqual(map_doc_type("Схема встраивания 2"), "scheme")

    def test_canonicalize_url(self):
        url = "https://miele-store.ru/market/item.html?K_REGION=MSK&utm_source=x"
        self.assertEqual(canonicalize_url(url), "https://miele-store.ru/market/item.html")


if __name__ == "__main__":
    unittest.main()
