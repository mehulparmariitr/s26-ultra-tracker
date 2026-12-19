import contextlib
import io
import unittest
from unittest.mock import patch

import discovery
import tracker


VIOLET_PDP_REDIRECT = (
    '<html><head><title>Samsung Galaxy S26 Ultra 5G (Cobalt Violet, 12GB RAM, 256GB Storage)</title></head>'
    '<body>'
    '<span id="productTitle">Samsung Galaxy S26 Ultra 5G (Cobalt Violet, 12GB RAM, 256GB Storage) with Built-in Privacy Display</span>'
    '<input type="hidden" id="ASIN" name="ASIN" value="B0GL8G49LV">'
    '<script>var d = {"currentAsin" : "B0GL8G49LV", "landingAsin": "B0GL8FNY5G", "parentAsin" : "B0GPQK4JST"};</script>'
    '<div id="availability">Only 1 left in stock.</div>'
    '<input id="buy-now-button" type="submit" />'
    '<div id="corePriceDisplay_desktop_feature_div">'
    '<span class="priceToPay"><span class="a-price-whole">1,39,999</span></span></div>'
    '</body></html>'
)

BLACK_IN_STOCK_PDP = (
    '<html><head><title>Samsung Galaxy S26 Ultra 5G (Black, 12GB RAM, 256GB Storage)</title></head>'
    '<body>'
    '<span id="productTitle">Samsung Galaxy S26 Ultra 5G (Black, 12GB RAM, 256GB Storage) with Built-in Privacy Display</span>'
    '<input type="hidden" id="ASIN" name="ASIN" value="B0GL8FNY5G">'
    '<script>var d = {"currentAsin" : "B0GL8FNY5G", "landingAsin": "B0GL8FNY5G", "parentAsin" : "B0GPQK4JST"};</script>'
    '<div id="availability">In stock</div>'
    '<input id="buy-now-button" type="submit" />'
    '<div id="corePriceDisplay_desktop_feature_div">'
    '<span class="priceToPay"><span class="a-price-whole">1,14,999</span></span></div>'
    '</body></html>'
)


def _make_search_card(asin: str, title: str, body_html: str, swap_attrs: bool = False) -> str:
    attrs = (
        f'data-component-type="s-search-result" data-asin="{asin}"'
        if swap_attrs
        else f'data-asin="{asin}" data-component-type="s-search-result"'
    )
    return (
        f'<div {attrs} class="s-result-item">'
        f'<div class="sg-col-inner">'
        f'<h2 aria-label="{title}"><span>{title}</span></h2>'
        f'{body_html}'
        f'</div></div>'
    )


class TestAmazonVariantVerification(unittest.TestCase):
    def test_larger_amazon_seeds_keep_capacity_during_collection(self):
        seeds = [it for it in tracker.DIRECT_ITEMS if it['site']=='Amazon.in' and it.get('storage')]
        expected = {'B0GL8GCDDP':'512GB', 'B0H6WR62SV':'512GB', 'B0H6WLQJNS':'1TB'}
        with patch.object(tracker, 'DIRECT_ITEMS', seeds), patch.object(discovery, 'discover', return_value=[]), \
                patch.object(tracker, 'load_state', return_value={}), patch.object(tracker, 'local_listings', return_value=[]), \
                patch.multiple(tracker, SAMSUNG_PAGES=[], CROMA_QUERIES=[], RELIANCE_QUERIES=[], JIOMART_QUERIES=[]), \
                patch.object(tracker, 'check_amazon_items', side_effect=lambda items:[dict(it,key='Amazon.in:'+it['pid']) for it in items]):
            rows = tracker.collect_all_rows()
        self.assertEqual({r['pid']:r['storage'] for r in rows}, expected)

    def test_no_price_if_amazon_selected_id_is_missing(self):
        item = next(i for i in tracker.DIRECT_ITEMS if i['pid']=='B0GL8FNY5G')
        self.assertIsNone(tracker.direct_result(item, dict(listed=114999, inStock=True, storage='256GB'), ''))

    def test_parse_amazon_html_extracts_asin_from_reversed_input_or_current_asin(self):
        html_rev = (
            '<span id="productTitle">Samsung Galaxy S26 Ultra 5G (Black, 12GB RAM, 256GB Storage)</span>'
            '<input value="B0GL8FNY5G" id="ASIN" type="hidden">'
            '<div id="availability">Currently unavailable.</div>'
        )
        res_rev = tracker.parse_amazon_html(html_rev, "S26 Ultra", True)
        self.assertTrue(res_rev["ok"])
        self.assertEqual(res_rev["selectedSku"], "B0GL8FNY5G")
        self.assertFalse(res_rev["inStock"])

        html_cur = (
            '<span id="productTitle">Samsung Galaxy S26 Ultra 5G (Cobalt Violet, 12GB RAM, 256GB Storage)</span>'
            '<script>{"currentAsin": "B0GL8G49LV"}</script>'
            '<div id="availability">Currently unavailable.</div>'
        )
        res_cur = tracker.parse_amazon_html(html_cur, "S26 Ultra", True)
        self.assertTrue(res_cur["ok"])
        self.assertEqual(res_cur["selectedSku"], "B0GL8G49LV")

    def test_parse_amazon_search_card_verifies_exact_unavailable_variant_without_sibling_leakage(self):
        black_card = _make_search_card(
            "B0GL8FNY5G",
            "Samsung Galaxy S26 Ultra 5G (Black, 12GB RAM, 256GB Storage) with Built-in Privacy Display",
            '<div class="a-row"><span aria-label="Currently unavailable."><span>Currently unavailable.</span></span></div>'
            '<div class="a-section"><a class="a-button-text">See options</a></div>',
        )
        violet_card = _make_search_card(
            "B0GL8G49LV",
            "Samsung Galaxy S26 Ultra 5G (Cobalt Violet, 12GB RAM, 256GB Storage) with Built-in Privacy Display",
            '<span class="a-price"><span class="a-price-whole">1,39,999</span></span>'
            '<input name="submit.addToCart" aria-label="Add to cart" type="submit"/>',
        )
        # Put the unavailable card first and an in-stock sibling + footer price right after it.
        html = f"<html><body>{black_card}{violet_card}<div class='footer'><span class='a-price-whole'>99,999</span></div></body></html>"

        res = tracker.parse_amazon_search_card(
            html,
            "B0GL8FNY5G",
            "S26 Ultra",
            expected_color="Black",
            expected_storage="256GB",
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["selectedSku"], "B0GL8FNY5G")
        self.assertEqual(res["storage"], "256GB")
        self.assertFalse(res["inStock"])
        self.assertEqual(res["listed"], 0)
        self.assertEqual(res["eff"], 0)
        self.assertEqual(res["diag"], "search_unavailable")

    def test_parse_amazon_search_card_handles_swapped_attributes_and_sky_blue_white_fold8(self):
        for asin, model, color, storage, title in [
            ("B0GL85WGTZ", "S26 Ultra", "Sky Blue", "256GB", "Samsung Galaxy S26 Ultra 5G (Sky Blue, 12GB RAM, 256GB Storage)"),
            ("B0GL8H5TY1", "S26 Ultra", "White", "256GB", "Samsung Galaxy S26 Ultra 5G (White, 12GB RAM, 256GB Storage)"),
            ("B0H6WG2Y85", "Z Fold8", "Graphite", "256GB", "Samsung Galaxy Z Fold8 5G Smartphone (Graphite, 12GB RAM, 256GB Storage)"),
            ("B0H6WRBKRC", "Z Fold8", "Lavender", "256GB", "Samsung Galaxy Z Fold8 5G Smartphone (Lavender, 12GB RAM, 256GB Storage)"),
        ]:
            card = _make_search_card(
                asin,
                title,
                "<div>Temporarily out of stock.</div>",
                swap_attrs=True,
            )
            res = tracker.parse_amazon_search_card(
                f"<html><body>{card}</body></html>",
                asin,
                model,
                expected_color=color,
                expected_storage=storage,
            )
            self.assertTrue(res["ok"], asin)
            self.assertEqual(res["selectedSku"], asin)
            self.assertEqual(res["storage"], storage)
            self.assertFalse(res["inStock"])

    def test_parse_amazon_search_card_never_substitutes_or_invents_oos(self):
        violet_only = _make_search_card(
            "B0GL8G49LV",
            "Samsung Galaxy S26 Ultra 5G (Cobalt Violet, 12GB RAM, 256GB Storage)",
            "<div>Currently unavailable.</div>",
        )
        res_missing = tracker.parse_amazon_search_card(
            violet_only, "B0GL8FNY5G", "S26 Ultra", expected_color="Black", expected_storage="256GB"
        )
        self.assertFalse(res_missing["ok"])
        self.assertEqual(res_missing["diag"], "asin_not_in_search")

        wrong_color = _make_search_card(
            "B0GL8FNY5G",
            "Samsung Galaxy S26 Ultra 5G (Cobalt Violet, 12GB RAM, 256GB Storage)",
            "<div>Currently unavailable.</div>",
        )
        res_color = tracker.parse_amazon_search_card(
            wrong_color, "B0GL8FNY5G", "S26 Ultra", expected_color="Black", expected_storage="256GB"
        )
        self.assertFalse(res_color["ok"])
        self.assertEqual(res_color["diag"], "color_mismatch")

        wrong_storage = _make_search_card(
            "B0GL8FNY5G",
            "Samsung Galaxy S26 Ultra 5G (Black, 12GB RAM, 512GB Storage)",
            "<div>Currently unavailable.</div>",
        )
        res_storage = tracker.parse_amazon_search_card(
            wrong_storage, "B0GL8FNY5G", "S26 Ultra", expected_color="Black", expected_storage="256GB"
        )
        self.assertFalse(res_storage["ok"])
        self.assertEqual(res_storage["diag"], "storage_mismatch")

        has_price = _make_search_card(
            "B0GL8FNY5G",
            "Samsung Galaxy S26 Ultra 5G (Black, 12GB RAM, 256GB Storage)",
            '<span class="a-price"><span class="a-price-whole">1,19,999</span></span>',
        )
        res_price = tracker.parse_amazon_search_card(
            has_price, "B0GL8FNY5G", "S26 Ultra", expected_color="Black", expected_storage="256GB"
        )
        self.assertFalse(res_price["ok"])

        ambiguous_see_options = _make_search_card(
            "B0GL8FNY5G",
            "Samsung Galaxy S26 Ultra 5G (Black, 12GB RAM, 256GB Storage)",
            '<a class="a-button-text">See options</a>',
        )
        res_ambig = tracker.parse_amazon_search_card(
            ambiguous_see_options, "B0GL8FNY5G", "S26 Ultra", expected_color="Black", expected_storage="256GB"
        )
        self.assertFalse(res_ambig["ok"])

        wrong_model = _make_search_card(
            "B0H6WFYFCW",
            "Samsung Galaxy Z Fold8 Ultra 5G (Cream, 12GB RAM, 256GB Storage)",
            "<div>Currently unavailable.</div>",
        )
        res_model = tracker.parse_amazon_search_card(
            wrong_model, "B0H6WFYFCW", "Z Fold8", expected_color="Cream", expected_storage="256GB"
        )
        self.assertFalse(res_model["ok"])

        blocked = "<html><head><title>Robot Check</title></head><body>Enter the characters</body></html>"
        res_blocked = tracker.parse_amazon_search_card(
            blocked, "B0GL8FNY5G", "S26 Ultra", expected_color="Black", expected_storage="256GB"
        )
        self.assertFalse(res_blocked["ok"])
        self.assertEqual(res_blocked["diag"], "search_blocked")

    def test_check_amazon_items_handles_twister_redirect_via_exact_search_verification(self):
        items = [
            {"model": "S26 Ultra", "site": "Amazon.in", "color": "Black", "pid": "B0GL8FNY5G", "storage": "256GB", "url": "https://www.amazon.in/dp/B0GL8FNY5G"},
            {"model": "S26 Ultra", "site": "Amazon.in", "color": "Sky Blue", "pid": "B0GL85WGTZ", "storage": "256GB", "url": "https://www.amazon.in/dp/B0GL85WGTZ"},
            {"model": "S26 Ultra", "site": "Amazon.in", "color": "White", "pid": "B0GL8H5TY1", "storage": "256GB", "url": "https://www.amazon.in/dp/B0GL8H5TY1"},
            {"model": "S26 Ultra", "site": "Amazon.in", "color": "Cobalt Violet", "pid": "B0GL8G49LV", "storage": "256GB", "url": "https://www.amazon.in/dp/B0GL8G49LV"},
        ]
        search_pages = {
            "B0GL8FNY5G": _make_search_card("B0GL8FNY5G", "Samsung Galaxy S26 Ultra 5G (Black, 12GB RAM, 256GB Storage)", "<div>Currently unavailable.</div>"),
            "B0GL85WGTZ": _make_search_card("B0GL85WGTZ", "Samsung Galaxy S26 Ultra 5G (Sky Blue, 12GB RAM, 256GB Storage)", "<div>Currently unavailable.</div>"),
            "B0GL8H5TY1": _make_search_card("B0GL8H5TY1", "Samsung Galaxy S26 Ultra 5G (White, 12GB RAM, 256GB Storage)", "<div>Currently unavailable.</div>"),
        }
        requested_urls = []

        class FakeResp:
            def __init__(self, status_code, text):
                self.status_code = status_code
                self.text = text

        class FakeSession:
            def __init__(self, impersonate="chrome"):
                pass

            def get(self, url, headers=None, timeout=16):
                requested_urls.append(url)
                if url == "https://www.amazon.in/":
                    return FakeResp(200, "<html></html>")
                if "/dp/" in url:
                    return FakeResp(200, VIOLET_PDP_REDIRECT)
                if "/s?k=" in url and "p_n_availability%3A1318485031" in url:
                    for asin, page in search_pages.items():
                        if f"k={asin}" in url:
                            return FakeResp(200, page)
                return FakeResp(404, "")

            def close(self):
                pass

        fake_cffi = unittest.mock.Mock(Session=FakeSession)
        buf = io.StringIO()
        with patch.object(tracker, "cffi_requests", fake_cffi), patch.object(tracker.time, "sleep"), contextlib.redirect_stdout(buf):
            rows = tracker.check_amazon_items(items)

        by_pid = {r["pid"]: r for r in rows}
        self.assertEqual(set(by_pid.keys()), {"B0GL8FNY5G", "B0GL85WGTZ", "B0GL8H5TY1", "B0GL8G49LV"})
        for oos_asin in ("B0GL8FNY5G", "B0GL85WGTZ", "B0GL8H5TY1"):
            self.assertFalse(by_pid[oos_asin]["inStock"], oos_asin)
            self.assertEqual(by_pid[oos_asin]["listed"], 0, oos_asin)
            self.assertEqual(by_pid[oos_asin]["eff"], 0, oos_asin)
            self.assertEqual(by_pid[oos_asin]["storage"], "256GB", oos_asin)
            self.assertEqual(by_pid[oos_asin]["offerStatus"], "unavailable", oos_asin)
        self.assertTrue(by_pid["B0GL8G49LV"]["inStock"])
        self.assertEqual(by_pid["B0GL8G49LV"]["listed"], 139999)
        self.assertEqual(tracker.select_hits(rows, {}, 10000, True), [])

    def test_check_amazon_items_accepts_restocked_pdp_without_search_fallback(self):
        item = {"model": "S26 Ultra", "site": "Amazon.in", "color": "Black", "pid": "B0GL8FNY5G", "storage": "256GB", "url": "https://www.amazon.in/dp/B0GL8FNY5G"}
        requested_urls = []

        class FakeResp:
            def __init__(self, status_code, text):
                self.status_code = status_code
                self.text = text

        class FakeSession:
            def __init__(self, impersonate="chrome"):
                pass

            def get(self, url, headers=None, timeout=16):
                requested_urls.append(url)
                if url == "https://www.amazon.in/":
                    return FakeResp(200, "<html></html>")
                return FakeResp(200, BLACK_IN_STOCK_PDP)

            def close(self):
                pass

        fake_cffi = unittest.mock.Mock(Session=FakeSession)
        with patch.object(tracker, "cffi_requests", fake_cffi), patch.object(tracker.time, "sleep"):
            rows = tracker.check_amazon_items([item])

        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["inStock"])
        self.assertEqual(rows[0]["listed"], 114999)
        self.assertFalse(any("/s?k=" in u for u in requested_urls))

    def test_check_amazon_items_drops_redirected_item_when_search_is_blocked_or_unconfirmed(self):
        item = {"model": "S26 Ultra", "site": "Amazon.in", "color": "Black", "pid": "B0GL8FNY5G", "storage": "256GB", "url": "https://www.amazon.in/dp/B0GL8FNY5G"}

        class FakeResp:
            def __init__(self, status_code, text):
                self.status_code = status_code
                self.text = text

        for search_resp in [
            FakeResp(200, "<html><head><title>Robot Check</title></head></html>"),
            FakeResp(503, ""),
            FakeResp(200, _make_search_card("B0GL8FNY5G", "Samsung Galaxy S26 Ultra 5G (Black, 12GB RAM, 256GB Storage)", '<span class="a-price"><span class="a-price-whole">1,19,999</span></span>')),
        ]:
            class FakeSession:
                def __init__(self, impersonate="chrome"):
                    pass

                def get(self, url, headers=None, timeout=16):
                    if url == "https://www.amazon.in/":
                        return FakeResp(200, "<html></html>")
                    if "/dp/" in url:
                        return FakeResp(200, VIOLET_PDP_REDIRECT)
                    return search_resp

                def close(self):
                    pass

            fake_cffi = unittest.mock.Mock(Session=FakeSession)
            with patch.object(tracker, "cffi_requests", fake_cffi), patch.object(tracker.time, "sleep"), contextlib.redirect_stdout(io.StringIO()):
                rows = tracker.check_amazon_items([item])
            self.assertEqual(rows, [])

    def test_amazon_discovery_searches_with_oos_filter_and_balanced_cards(self):
        seen_urls = []
        fold_search = (
            _make_search_card("B0H6WRBKRC", "Samsung Galaxy Z Fold8 5G (Lavender, 12GB RAM, 256GB Storage)", "<div>Currently unavailable.</div>")
            + "<h2>Some Unrelated Footer Heading Galaxy Z Fold8 5G (Cream, 512GB)</h2>"
        )

        def fake_fetch(url, headers=None, timeout=16):
            seen_urls.append(url)
            if "/s?" in url and "Fold8" in url:
                return 200, fold_search, ""
            return 200, "<html></html>", ""

        found = discovery._discover_amazon(
            [{"model": "Z Fold8", "site": "Amazon.in", "color": "Cream", "pid": "B0H6WGB9CK", "url": "https://www.amazon.in/dp/B0H6WGB9CK"}],
            fake_fetch,
            lambda _: None,
            discovery._DiscoveryBudget(deadline=10**9),
        )
        search_urls = [u for u in seen_urls if "/s?" in u]
        self.assertTrue(search_urls)
        self.assertTrue(all("rh=p_n_availability%3A1318485031" in u for u in search_urls), search_urls)
        self.assertEqual([r["pid"] for r in found], ["B0H6WRBKRC"])

    def test_amazon_direct_seeds_cover_s26_ultra_and_fold8_256gb(self):
        amz = {(i["model"], i["pid"]): i for i in tracker.DIRECT_ITEMS if i["site"] == "Amazon.in"}
        for key in [
            ("S26 Ultra", "B0GL8FNY5G"),
            ("S26 Ultra", "B0GL8G49LV"),
            ("S26 Ultra", "B0GL85WGTZ"),
            ("S26 Ultra", "B0GL8H5TY1"),
            ("Z Fold8", "B0H6WGB9CK"),
            ("Z Fold8", "B0H6WG2Y85"),
            ("Z Fold8", "B0H6WRBKRC"),
        ]:
            self.assertIn(key, amz)
            self.assertTrue(tracker.retailer_url(amz[key]))


if __name__ == "__main__":
    unittest.main()
