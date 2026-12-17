import contextlib
import html as html_lib
import io
import json
import pathlib
import re
import unittest
import urllib.parse

import discovery
import tracker


EXPECTED_KEYS = {"model", "site", "color", "pid", "url"}


class TestModelAndStorageMatching(unittest.TestCase):
    def test_s26_ultra_accepts_all_storage_sizes_and_rejects_noise(self):
        for title in [
            "Samsung Galaxy S26 Ultra 5G (Black, 256 GB)",
            "Samsung Galaxy S26 Ultra 5G (Cobalt Violet, 512 GB)",
            "Samsung Galaxy S26 Ultra 5G (Cobalt Violet, 1024 GB)",
            "Samsung Galaxy S26 Ultra 5G (16GB RAM, 1TB Storage) | Cobalt Violet",
            "Galaxy S26 Ultra 5G (Sky Blue, 12GB RAM, 512GB Storage) Without Samsung Care",
        ]:
            self.assertTrue(discovery.matches_model_any_storage("S26 Ultra", title), title)

        for bad in [
            "Samsung Galaxy S26 Plus 5G (Cobalt Violet, 512 GB)",
            "Samsung Galaxy S25 Ultra 5G (Titanium Black, 256 GB)",
            "Refurbished Samsung Galaxy S26 Ultra 5G (Black, 256 GB)",
            "Used Samsung Galaxy S26 Ultra 5G (Black, 512 GB)",
            "Open Box Samsung Galaxy S26 Ultra 5G (White, 256 GB)",
            "Store Display Unit - Samsung Galaxy S26 Ultra 5G (Black, 256 GB)",
            "Samsung Galaxy S26 Ultra 5G (Black, 256 GB) + Samsung Care+",
            "Samsung Galaxy S26 Ultra 5G (Black, 512 GB) With Samsung Care",
            "Armor Bumper Back Case Cover for Samsung Galaxy S26 Ultra 5G 256GB",
            "Military-Grade Gorilla Tempered Glass for Samsung Galaxy S26 Ultra 5G",
            "25W PD Fast Charger for Samsung Galaxy S26 Ultra",
            "Samsung Galaxy S26 Ultra 5G",  # no storage size
        ]:
            self.assertFalse(discovery.matches_model_any_storage("S26 Ultra", bad), bad)

    def test_z_fold8_accepts_standard_variants_and_rejects_ultra_and_noise(self):
        for title in [
            "Samsung Galaxy Z Fold8 5G (Graphite, 256 GB)",
            "Samsung Galaxy Z Fold8 5G (Lavender, 512 GB)",
            "Samsung Galaxy Z Fold8 5G (Lavender, 1 TB)",
            "Samsung Galaxy Z Fold8 5G Snapdragon (Cream, 512 GB)",
            "Samsung Galaxy Z Fold8 (16GB RAM, 1TB Storage) | Flex Titanium | Lavender",
            "Galaxy Z Fold8 5G Smartphone (Cream, 12GB RAM, 256GB Storage)",
        ]:
            self.assertTrue(discovery.matches_model_any_storage("Z Fold8", title), title)

        for bad in [
            "Samsung Galaxy Z Fold8 Ultra 5G (Cream, 256 GB)",
            "Samsung Galaxy Z Fold8 Ultra 5G Snapdragon (Violet Shadow, 512 GB)",
            "Samsung Galaxy Z Flip8 5G (Cream, 512 GB)",
            "Samsung Galaxy Z Fold7 5G (Blue Shadow, 256 GB)",
            "Samsung Galaxy Z Fold8 5G (Cream, 512 GB) + Samsung Care Services",
            "Clear Back Cover Case for Samsung Galaxy Z Fold 8 5G",
            "Refurbished Samsung Galaxy Z Fold8 5G (Graphite, 256 GB)",
        ]:
            self.assertFalse(discovery.matches_model_any_storage("Z Fold8", bad), bad)

    def test_extract_storage_normalizes_sizes(self):
        self.assertEqual(discovery.extract_storage("S26 Ultra (Black, 256 GB)"), "256GB")
        self.assertEqual(discovery.extract_storage("S26 Ultra 512GB Storage"), "512GB")
        self.assertEqual(discovery.extract_storage("S26 Ultra (Cobalt Violet, 1024 GB)"), "1TB")
        self.assertEqual(discovery.extract_storage("Z Fold8 (Lavender, 1 TB)"), "1TB")
        self.assertEqual(discovery.extract_storage("Z Fold8 1-tb"), "1TB")
        self.assertEqual(discovery.extract_storage("No capacity here"), "")


class TestFlipkartDiscoveryParsers(unittest.TestCase):
    def test_parse_flipkart_search_initial_state_extracts_all_sizes_and_excludes_ultra(self):
        state = {
            "pageDataV4": {
                "page": {
                    "data": {
                        "10003": [
                            {
                                "widget": {
                                    "data": {
                                        "products": [
                                            {
                                                "productInfo": {
                                                    "value": {
                                                        "id": "MOBHKGAPBMXRGGXZ",
                                                        "titles": {"title": "Samsung Galaxy S26 Ultra 5G (Black, 512 GB)"},
                                                        "baseUrl": "/samsung-galaxy-s26-ultra-5g-black-512-gb/p/itmf4799d3841c43?pid=MOBHKGAPBMXRGGXZ",
                                                    }
                                                }
                                            },
                                            {
                                                "productInfo": {
                                                    "value": {
                                                        "id": "MOBHKGAPMASN63J5",
                                                        "titles": {"title": "Samsung Galaxy S26 Ultra 5G (Cobalt Violet, 1024 GB)"},
                                                        "baseUrl": "/samsung-galaxy-s26-ultra-5g-cobalt-violet-1024-gb/p/itmf4799d3841c43?pid=MOBHKGAPMASN63J5",
                                                    }
                                                }
                                            },
                                            {
                                                "productInfo": {
                                                    "value": {
                                                        "id": "MOBHHY6NHHSUW8NG",
                                                        "titles": {"title": "Samsung Galaxy S26 5G (Cobalt Violet, 512 GB)"},
                                                        "baseUrl": "/samsung-galaxy-s26-5g-cobalt-violet-512-gb/p/itm9c9899c6b7181?pid=MOBHHY6NHHSUW8NG",
                                                    }
                                                }
                                            },
                                        ]
                                    }
                                }
                            }
                        ]
                    }
                }
            }
        }
        html = f'<script id="is_script">window.__INITIAL_STATE__ = {json.dumps(state)};</script>'
        found = discovery.parse_flipkart_search_html(html, "S26 Ultra")
        self.assertEqual([f["pid"] for f in found], ["MOBHKGAPBMXRGGXZ", "MOBHKGAPMASN63J5"])
        self.assertEqual(found[0]["color"], "Black")
        self.assertEqual(found[1]["color"], "Cobalt Violet")
        self.assertEqual(
            found[1]["url"],
            "https://www.flipkart.com/samsung-galaxy-s26-ultra-5g-cobalt-violet-1024-gb/p/itmf4799d3841c43?pid=MOBHKGAPMASN63J5",
        )
        for item in found:
            self.assertEqual(set(item.keys()), EXPECTED_KEYS)

    def test_parse_flipkart_search_fold8_includes_snapdragon_and_excludes_ultra_and_flip(self):
        html = (
            '<a href="/samsung-galaxy-z-fold8-5g-snapdragon-cream-512-gb/p/itmd9d0db9c8cd5d?pid=MOBHQCHFJHDXUQQB&amp;lid=LST1&amp;marketplace=FLIPKART">x</a>'
            '<a href="/samsung-galaxy-z-fold8-5g-lavender-1-tb/p/itm604077a20c602?pid=MOBHZUFNHS2KUXKV&amp;lid=LST2">y</a>'
            '<a href="/samsung-galaxy-z-fold8-ultra-5g-snapdragon-violet-shadow-512-gb/p/itmd3dfd333c4d21?pid=MOBHQCHFCGDCQR9K&amp;lid=LST3">z</a>'
            '<a href="/samsung-galaxy-z-flip8-5g-cream-512-gb/p/itmbfed9b7e60686?pid=MOBHZUFNHDPYHAWV">w</a>'
        )
        found = discovery.parse_flipkart_search_html(html, "Z Fold8")
        self.assertEqual([f["pid"] for f in found], ["MOBHQCHFJHDXUQQB", "MOBHZUFNHS2KUXKV"])
        self.assertEqual(found[0]["color"], "Cream")
        self.assertEqual(found[1]["color"], "Lavender")
        self.assertEqual(
            found[0]["url"],
            "https://www.flipkart.com/samsung-galaxy-z-fold8-5g-snapdragon-cream-512-gb/p/itmd9d0db9c8cd5d?pid=MOBHQCHFJHDXUQQB",
        )

    def test_parse_flipkart_pdp_variants_filters_model_and_strips_tracking(self):
        html = (
            '<a href="/samsung-galaxy-s26-ultra-5g-cobalt-violet-512-gb/p/itmf4799d3841c43?pid=MOBHKGAPGSJRTV6E&amp;marketplace=FLIPKART">reco</a>'
            '<a href="/samsung-galaxy-z-fold8-5g-graphite-512-gb/p/itm604077a20c602?pid=MOBHZUFNWGAXYWZ5&amp;marketplace=FLIPKART&amp;lid=LST99">swatch1</a>'
            '<a href="/samsung-galaxy-z-fold8-5g-cream-512-gb/p/itm604077a20c602?pid=MOBHZUFNJ9MSP3HW&amp;lid=LST88">swatch2</a>'
            '<a href="/samsung-galaxy-z-fold8-ultra-5g-cream-256-gb/p/itmeed3a92a5e2fd?pid=MOBHZUFNCAP8GPNB">ultra</a>'
        )
        found = discovery.parse_flipkart_pdp_variants(html, "Z Fold8")
        self.assertEqual([f["pid"] for f in found], ["MOBHZUFNWGAXYWZ5", "MOBHZUFNJ9MSP3HW"])
        self.assertEqual(found[0]["color"], "Graphite")
        self.assertEqual(found[1]["color"], "Cream")
        for item in found:
            self.assertNotIn("lid=", item["url"])
            self.assertNotIn("marketplace=", item["url"])


class TestAmazonDiscoveryParsers(unittest.TestCase):
    def test_parse_amazon_pdp_variants_respects_dimension_order_and_skips_samsung_care(self):
        html_s26 = (
            '<span id="productTitle">Samsung Galaxy S26 Ultra 5G (Cobalt Violet, 12GB RAM, 256GB Storage)</span>'
            '<script>var x = {"dimensions":["color_name","size_name","configuration"],'
            '"dimensionValuesDisplayData":{'
            '"B0GL8G49LV":["Cobalt Violet","12GB + 256GB","Without Samsung Care"],'
            '"B0GL8GXNTS":["Sky Blue","12GB + 512GB","Without Samsung Care"],'
            '"B0GL86QFC4":["Cobalt Violet","12GB + 512GB","Without Samsung Care"],'
            '"B0GL8BNV58":["White","12GB + 512GB","Without Samsung Care"]'
            '},"other":1};</script>'
        )
        found = discovery.parse_amazon_pdp_variants(html_s26, "S26 Ultra")
        by_pid = {f["pid"]: f for f in found}
        self.assertEqual(set(by_pid.keys()), {"B0GL8G49LV", "B0GL8GXNTS", "B0GL86QFC4", "B0GL8BNV58"})
        self.assertEqual(by_pid["B0GL8GXNTS"]["color"], "Sky Blue")
        self.assertEqual(by_pid["B0GL8GXNTS"]["url"], "https://www.amazon.in/dp/B0GL8GXNTS")

        html_fold = (
            '<span id="productTitle">Samsung Galaxy Z Fold8 5G Smartphone with Galaxy AI (Cream, 12GB RAM, 256GB Storage)</span>'
            '<script>var y = {"dimensions":["size_name","style_name","color_name"],'
            '"dimensionValuesDisplayData":{'
            '"B0H6WN2VNW":["12GB + 512GB","Without Samsung Care","Cream"],'
            '"B0H6WHXZ6P":["12GB + 512GB","Without Samsung Care","Lavender"],'
            '"B0HDQ5H5RF":["12GB + 512GB","With Samsung Care","Cream"],'
            '"B0H6WGB9CK":["12GB + 256GB","Without Samsung Care","Cream"]'
            '},"z":2};</script>'
        )
        fold_found = discovery.parse_amazon_pdp_variants(html_fold, "Z Fold8")
        fold_pids = {f["pid"]: f for f in fold_found}
        self.assertNotIn("B0HDQ5H5RF", fold_pids)
        self.assertEqual(set(fold_pids.keys()), {"B0H6WN2VNW", "B0H6WHXZ6P", "B0H6WGB9CK"})
        self.assertEqual(fold_pids["B0H6WHXZ6P"]["color"], "Lavender")

    def test_parse_amazon_pdp_variants_rejects_interstitial_or_wrong_model(self):
        self.assertEqual(
            discovery.parse_amazon_pdp_variants("<html><title>Robot Check</title></html>", "S26 Ultra"),
            [],
        )
        wrong = (
            '<span id="productTitle">Samsung Galaxy Z Fold8 Ultra 5G (Cream, 12GB RAM, 256GB Storage)</span>'
            '<script>{"dimensions":["color_name","size_name"],"dimensionValuesDisplayData":{"B0H6WFYFCW":["Cream","12GB + 256GB"]}}</script>'
        )
        self.assertEqual(discovery.parse_amazon_pdp_variants(wrong, "Z Fold8"), [])

    def test_parse_amazon_search_html_filters_accessories_and_wrong_models(self):
        html = (
            '<div data-asin="B0H6WGB9CK" data-component-type="s-search-result">'
            '<h2><span>Samsung</span></h2>'
            '<h2 aria-label="Galaxy Z Fold8 5G Smartphone with Galaxy AI (Cream, 12GB RAM, 256GB Storage)"><span>Galaxy Z Fold8</span></h2>'
            '</div>'
            '<div data-asin="B0H6WFYFCW" data-component-type="s-search-result">'
            '<h2 aria-label="Galaxy Z Fold8 Ultra 5G Smartphone (Cream, 12GB RAM, 256GB Storage)"><span>Ultra</span></h2>'
            '</div>'
            '<div data-asin="B0H6WHXZ6P" data-component-type="s-search-result">'
            '<h2 aria-label="Galaxy Z Fold8 5G Smartphone with Galaxy AI (Lavender, 12GB RAM, 512GB Storage)"><span>Lav</span></h2>'
            '</div>'
            '<div data-asin="B0H7PT54F3" data-component-type="s-search-result">'
            '<h2 aria-label="Clear Back Cover Case for Samsung Galaxy Z Fold 8 5G (Transparent, 256GB)"><span>Case</span></h2>'
            '</div>'
        )
        found = discovery.parse_amazon_search_html(html, "Z Fold8")
        self.assertEqual([f["pid"] for f in found], ["B0H6WGB9CK", "B0H6WHXZ6P"])
        self.assertEqual(found[0]["color"], "Cream")
        self.assertEqual(found[1]["color"], "Lavender")
        for item in found:
            self.assertEqual(set(item.keys()), EXPECTED_KEYS)


class TestVijaySalesDiscoveryParsers(unittest.TestCase):
    def test_parse_vijaysales_pdp_variants_extracts_256_512_1tb_and_builds_urls(self):
        variants = [
            {
                "sku": "252441",
                "name": "Samsung Galaxy S26 Ultra 5G (12GB RAM, 256GB Storage) Snapdragon 8 Elite Gen 5 | 5000mAh Battery | Built-in Privacy Display | Black",
            },
            {
                "sku": "252445",
                "name": "Samsung Galaxy S26 Ultra 5G (12GB RAM, 512GB Storage) Snapdragon 8 Elite Gen 5 | 5000mAh Battery | Built-in Privacy Display | Black",
            },
            {
                "sku": "252448",
                "name": "Samsung Galaxy S26 Ultra 5G (16GB RAM, 1TB Storage) Snapdragon 8 Elite Gen 5 | 5000mAh Battery | Built-in Privacy Display | Cobalt Violet",
            },
        ]
        encoded = html_lib.escape(json.dumps(variants), quote=True)
        html = f'<div data-parent-sku="P252441" data-variants="{encoded}"></div>'
        found = discovery.parse_vijaysales_pdp_variants(html, "S26 Ultra")
        self.assertEqual([f["pid"] for f in found], ["252441", "252445", "252448"])
        self.assertEqual(found[2]["color"], "Cobalt Violet")
        self.assertEqual(
            found[2]["url"],
            "https://www.vijaysales.com/p/P252441/252448/samsung-galaxy-s26-ultra-5g-16gb-ram-1tb-storage-snapdragon-8-elite-gen-5-5000mah-battery-built-in-privacy-display-cobalt-violet",
        )
        for item in found:
            self.assertEqual(set(item.keys()), EXPECTED_KEYS)

class TestDiscoverOrchestration(unittest.TestCase):
    def test_discover_deduplicates_preserves_known_and_does_not_mutate_input(self):
        known = [
            {
                "model": "S26 Ultra",
                "site": "Flipkart",
                "color": "Black",
                "pid": "MOBHKGAPRHSYRRH4",
                "url": "https://www.flipkart.com/samsung-galaxy-s26-ultra-5g/p/itm?pid=MOBHKGAPRHSYRRH4",
            },
            {
                "model": "S26 Ultra",
                "site": "Amazon.in",
                "color": "Black",
                "pid": "B0GL8FNY5G",
                "url": "https://www.amazon.in/dp/B0GL8FNY5G",
            },
            {
                "model": "S26 Ultra",
                "site": "Vijay Sales",
                "color": "Black",
                "pid": "252441",
                "url": "https://www.vijaysales.com/p/P252441/252441/s26-black",
            },
        ]
        known_snapshot = [dict(x) for x in known]

        fk_html = (
            '<a href="/samsung-galaxy-s26-ultra-5g-black-256-gb/p/itmf4799d3841c43?pid=MOBHKGAPRHSYRRH4">dup</a>'
            '<a href="/samsung-galaxy-s26-ultra-5g-black-512-gb/p/itmf4799d3841c43?pid=MOBHKGAPBMXRGGXZ">new</a>'
        )
        amz_pdp = (
            '<span id="productTitle">Samsung Galaxy S26 Ultra 5G (Black, 12GB RAM, 256GB Storage)</span>'
            '<script>{"dimensions":["color_name","size_name"],"dimensionValuesDisplayData":{'
            '"B0GL8FNY5G":["Black","12GB + 256GB"],'
            '"B0GL86QFC4":["Cobalt Violet","12GB + 512GB"]}}</script>'
        )
        vs_variants = html_lib.escape(
            json.dumps([
                {"sku": "252441", "name": "Samsung Galaxy S26 Ultra 5G (12GB RAM, 256GB Storage) | Black"},
                {"sku": "252448", "name": "Samsung Galaxy S26 Ultra 5G (16GB RAM, 1TB Storage) | Cobalt Violet"},
            ]),
            quote=True,
        )
        vs_pdp = f'<div data-parent-sku="P252441" data-variants="{vs_variants}"></div>'

        def fake_fetch(url, headers=None, timeout=15):
            if "flipkart.com" in url:
                return 200, fk_html, ""
            if "amazon.in/dp/" in url:
                return 200, amz_pdp, ""
            if "amazon.in" in url:
                return 200, "<html></html>", ""
            if "vijaysales.com/p/" in url:
                return 200, vs_pdp, ""
            return 404, "", "not_found"

        result = discovery.discover(known, fetcher=fake_fetch, sleep_fn=lambda _: None)
        self.assertEqual(known, known_snapshot)
        self.assertEqual(result[:3], known_snapshot)
        pids = {(r["site"], r["pid"]) for r in result}
        self.assertEqual(
            pids,
            {
                ("Flipkart", "MOBHKGAPRHSYRRH4"),
                ("Flipkart", "MOBHKGAPBMXRGGXZ"),
                ("Amazon.in", "B0GL8FNY5G"),
                ("Amazon.in", "B0GL86QFC4"),
                ("Vijay Sales", "252441"),
                ("Vijay Sales", "252448"),
            },
        )
        self.assertEqual(len(result), 6)
        for item in result:
            self.assertEqual(set(item.keys()), EXPECTED_KEYS)

    def test_vijay_sales_discovery_uses_direct_pdp_only(self):
        known = [
            {
                "model": "S26 Ultra",
                "site": "Vijay Sales",
                "color": "Black",
                "pid": "252441",
                "url": "https://www.vijaysales.com/p/P252441/252441/s26-black",
            }
        ]
        vs_urls = []

        def fake_fetch(url, headers=None, timeout=15):
            if "flipkart.com" not in url and "amazon.in" not in url:
                vs_urls.append(url)
            return 404, "", "skip"

        discovery.discover(known, fetcher=fake_fetch, sleep_fn=lambda _: None)
        self.assertEqual(vs_urls, ["https://www.vijaysales.com/p/P252441/252441/s26-black"])
        src = pathlib.Path(discovery.__file__).read_text(encoding="utf-8")
        hosts = {
            urllib.parse.urlparse(u).netloc
            for u in re.findall(r"https?://[^\s\"'{}]+", src)
        }
        self.assertTrue(
            hosts <= {"www.flipkart.com", "www.amazon.in", "www.vijaysales.com"},
            f"Unexpected external hosts in discovery.py: {hosts}",
        )

    def test_discover_enforces_45s_monotonic_budget_skips_requests_and_reports(self):
        self.assertEqual(discovery.DEFAULT_BUDGET_SEC, 45.0)
        known = [
            {
                "model": "S26 Ultra",
                "site": "Flipkart",
                "color": "Black",
                "pid": "MOBHKGAPRHSYRRH4",
                "url": "https://www.flipkart.com/samsung-galaxy-s26-ultra-5g/p/itm?pid=MOBHKGAPRHSYRRH4",
            },
            {
                "model": "S26 Ultra",
                "site": "Amazon.in",
                "color": "Black",
                "pid": "B0GL8FNY5G",
                "url": "https://www.amazon.in/dp/B0GL8FNY5G",
            },
            {
                "model": "S26 Ultra",
                "site": "Vijay Sales",
                "color": "Black",
                "pid": "252441",
                "url": "https://www.vijaysales.com/p/P252441/252441/s26-black",
            },
        ]
        now = [100.0]
        fetched = []

        def fake_clock():
            return now[0]

        def slow_fetch(url, headers=None, timeout=15):
            fetched.append(url)
            now[0] += 50.0  # exhaust the 45s budget on the first request
            return 503, "", "slow"

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            result = discovery.discover(
                known,
                fetcher=slow_fetch,
                sleep_fn=lambda _: None,
                budget_sec=45.0,
                clock=fake_clock,
            )

        # Known items preserved, remaining requests skipped once budget expired
        self.assertEqual(result, known)
        # At most 3 concurrent in-flight site starts before clock crossed deadline; far fewer than full run
        self.assertLessEqual(len(fetched), 3)
        out = buf.getvalue()
        self.assertIn("budget exhausted", out)
        self.assertIn("skipped", out)

    def test_discover_skips_all_requests_when_budget_already_expired(self):
        known = list(tracker.DIRECT_ITEMS[:3])
        fetched = []

        def never_fetch(url, headers=None, timeout=15):
            fetched.append(url)
            return 200, "<html></html>", ""

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            result = discovery.discover(
                known,
                fetcher=never_fetch,
                sleep_fn=lambda _: None,
                budget_sec=0.0,
                clock=lambda: 1000.0,
            )

        self.assertEqual(fetched, [])
        self.assertEqual(result, known)
        self.assertIn("budget exhausted", buf.getvalue())
        self.assertIn("skipped", buf.getvalue())

    def test_discover_keeps_known_items_when_all_fetches_fail(self):
        known = list(tracker.DIRECT_ITEMS[:4])

        def broken_fetch(url, headers=None, timeout=15):
            raise RuntimeError("network down")

        result = discovery.discover(known, fetcher=broken_fetch, sleep_fn=lambda _: None)
        self.assertEqual(result, known)

    def test_discover_retries_transient_http_error(self):
        known = [
            {
                "model": "S26 Ultra",
                "site": "Vijay Sales",
                "color": "Black",
                "pid": "252441",
                "url": "https://www.vijaysales.com/p/P252441/252441/s26-black",
            }
        ]
        vs_variants = html_lib.escape(
            json.dumps([
                {"sku": "252448", "name": "Samsung Galaxy S26 Ultra 5G (16GB RAM, 1TB Storage) | Cobalt Violet"},
            ]),
            quote=True,
        )
        vs_pdp = f'<div data-parent-sku="P252441" data-variants="{vs_variants}"></div>'
        calls = {}

        def flaky_fetch(url, headers=None, timeout=15):
            calls[url] = calls.get(url, 0) + 1
            if "vijaysales.com/p/" in url:
                if calls[url] == 1:
                    return 503, "", "transient"
                return 200, vs_pdp, ""
            return 503, "", "skip"

        result = discovery.discover(known, fetcher=flaky_fetch, sleep_fn=lambda _: None)
        pids = {(r["site"], r["pid"]) for r in result}
        self.assertIn(("Vijay Sales", "252448"), pids)
        self.assertEqual(calls["https://www.vijaysales.com/p/P252441/252441/s26-black"], 2)


if __name__ == "__main__":
    unittest.main()
