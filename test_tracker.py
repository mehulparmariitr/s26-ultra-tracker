import json
import pathlib
import unittest

import tracker


class TestDirectTrackerRules(unittest.TestCase):
    def test_no_buyhatke_references_in_tracker(self):
        src = pathlib.Path(tracker.__file__).read_text(encoding="utf-8")
        self.assertNotIn("buyhatke", src.lower())
        self.assertNotIn("bitbns", src.lower())

    def test_strict_thresholds_both_models(self):
        self.assertTrue(tracker.meets_threshold("S26 Ultra", 109999))
        self.assertFalse(tracker.meets_threshold("S26 Ultra", 110000))
        self.assertFalse(tracker.meets_threshold("S26 Ultra", 110001))

        self.assertTrue(tracker.meets_threshold("Z Fold8", 144999))
        self.assertFalse(tracker.meets_threshold("Z Fold8", 145000))
        self.assertFalse(tracker.meets_threshold("Z Fold8", 145001))

    def test_model_variant_matching_rejects_wrong_models_capacities_and_used(self):
        self.assertTrue(tracker.matches_model_256("S26 Ultra", "Samsung Galaxy S26 Ultra 5G (Black, 256 GB) (12 GB RAM)"))
        self.assertFalse(tracker.matches_model_256("S26 Ultra", "Samsung Galaxy S26 Ultra 5G (Black, 512 GB) (12 GB RAM)"))
        self.assertFalse(tracker.matches_model_256("S26 Ultra", "Samsung Galaxy S25 Ultra 5G (Black, 256 GB)"))
        self.assertFalse(tracker.matches_model_256("S26 Ultra", "Refurbished Samsung Galaxy S26 Ultra 5G (Black, 256 GB)"))

        self.assertTrue(tracker.matches_model_256("Z Fold8", "Samsung Galaxy Z Fold8 5G (Graphite, 256 GB)"))
        self.assertFalse(tracker.matches_model_256("Z Fold8", "Samsung Galaxy Z Fold8 Ultra 5G (Graphite, 256 GB)"))
        self.assertFalse(tracker.matches_model_256("Z Fold8", "Samsung Galaxy Z Fold8 5G (Graphite, 512 GB)"))
        self.assertFalse(tracker.matches_model_256("Z Fold8", "Used Samsung Galaxy Z Fold8 (256 GB)"))
        self.assertFalse(tracker.matches_model_256("Z Fold8", "Samsung Galaxy Z Fold8 5G (Cream, 256GB) + Samsung Care Services"))

    def test_flipkart_parser_extracts_live_bank_offer_and_ignores_exchange(self):
        ld = json.dumps({
            "@type": "Product",
            "name": "Samsung Galaxy Z Fold8 5G (Graphite, 256 GB)",
            "offers": {"price": "179999", "availability": "https://schema.org/InStock"},
        })
        html = (
            f'<script type="application/ld+json">{ld}</script>'
            '"text":"₹1,79,999" "text":"Seller: TrueComRetail" '
            '"text":"Up to ₹78,150 off on exchange" '
            '"text":"with Bank offer" "text":"₹1,75,999" "text":"Buy now"'
        )
        res = tracker.parse_flipkart_html(html, "Z Fold8")
        self.assertTrue(res["ok"])
        self.assertTrue(res["inStock"])
        self.assertEqual(res["listed"], 179999)
        self.assertEqual(res["totalDisc"], 4000)
        self.assertEqual(res["eff"], 175999)
        self.assertEqual(res["seller"], "TrueComRetail")

    def test_flipkart_parser_ignores_ad_recommendation_card_prices_and_prefers_jsonld(self):
        ld = json.dumps({
            "@type": "Product",
            "name": "Samsung Galaxy S26 Ultra 5G (White, 256 GB)",
            "offers": {"price": "124999", "availability": "https://schema.org/InStock"},
        })
        html = (
            f'<script type="application/ld+json">{ld}</script>'
            '"dataPath":"reco_product_card_with_Pill_0","value":{"text":"₹79,999"} '
            '"text":"₹1,24,999" "text":"Seller: NextGenCommerceIndia" '
            '"text":"with Bank offer" "text":"₹1,20,999" "text":"Buy now"'
        )
        res = tracker.parse_flipkart_html(html, "S26 Ultra")
        self.assertTrue(res["ok"])
        self.assertEqual(res["listed"], 124999)
        self.assertEqual(res["totalDisc"], 4000)
        self.assertEqual(res["eff"], 120999)

    def test_flipkart_parser_rejects_mismatched_capacity_and_oos(self):
        ld_512 = json.dumps({
            "@type": "Product",
            "name": "Samsung Galaxy Z Fold8 5G (Graphite, 512 GB)",
            "offers": {"price": "199999", "availability": "https://schema.org/InStock"},
        })
        res_512 = tracker.parse_flipkart_html(f'<script type="application/ld+json">{ld_512}</script>"text":"Buy now"', "Z Fold8")
        self.assertFalse(res_512["ok"])

        ld_oos = json.dumps({
            "@type": "Product",
            "name": "Samsung Galaxy S26 Ultra 5G (Black, 256 GB)",
            "offers": {"price": "109999", "availability": "https://schema.org/OutOfStock"},
        })
        res_oos = tracker.parse_flipkart_html(f'<script type="application/ld+json">{ld_oos}</script>"text":"Notify Me"', "S26 Ultra")
        self.assertTrue(res_oos["ok"])
        self.assertFalse(res_oos["inStock"])

    def test_amazon_parser_uses_core_price_only_and_no_speculative_stacking(self):
        html = (
            '<span id="productTitle">Samsung Galaxy Z Fold8 5G Smartphone with Galaxy AI (Cream, 12GB RAM, 256GB Storage)</span>'
            '<div class="carousel"><span class="a-price-whole">1,04,999</span></div>'
            '<div id="corePriceDisplay_desktop_feature_div">'
            '<span class="priceToPay"><span class="a-price-whole">1,79,999</span></span></div>'
            '<div id="availability">In stock</div>'
            '<input id="buy-now-button" type="submit" />'
            '<div id="itembox-NoCostEmi">Upto ₹14,580 EMI interest savings</div>'
            '<div id="itembox-InstantBankDiscount">Bank Offer Upto ₹7,000.00 discount on select Credit Cards</div>'
            '<div id="itembox-GCCashback">Cashback Upto ₹5,399.00 cashback as Amazon Pay Balance</div>'
        )
        res = tracker.parse_amazon_html(html, "Z Fold8")
        self.assertTrue(res["ok"])
        self.assertTrue(res["inStock"])
        self.assertEqual(res["listed"], 179999)
        self.assertEqual(res["totalDisc"], 7000)
        self.assertEqual(res["eff"], 172999)

    def test_amazon_curl_headers_include_sec_fetch_and_cookie_jar(self):
        cmd = tracker.build_curl_cmd(
            "https://www.amazon.in/dp/B0H6WGB9CK",
            cookie_jar="/tmp/test.ck",
            browser_nav=True,
            referer="https://www.amazon.in/",
        )
        joined = " ".join(cmd)
        self.assertIn("-b /tmp/test.ck", joined)
        self.assertIn("Sec-Fetch-Dest: document", joined)
        self.assertIn("Sec-Fetch-Mode: navigate", joined)
        self.assertIn("Upgrade-Insecure-Requests: 1", joined)
        self.assertIn("Referer: https://www.amazon.in/", joined)

    def test_amazon_parser_reports_html_title_on_interstitial_mismatch(self):
        html = "<html><head><title>Robot Check</title></head><body>Continue shopping</body></html>"
        res = tracker.parse_amazon_html(html, "Z Fold8")
        self.assertFalse(res["ok"])
        self.assertIn("Robot Check", res["diag"])

    def test_amazon_parser_skips_missing_buybox_and_unavailable(self):
        html = (
            '<span id="productTitle">Samsung Galaxy S26 Ultra 5G (White, 12GB RAM, 256GB Storage)</span>'
            '<div class="carousel"><span class="a-price-whole">99,999</span></div>'
            '<div id="availability">Currently unavailable.</div>'
        )
        res = tracker.parse_amazon_html(html, "S26 Ultra")
        self.assertFalse(res["inStock"])

    def test_samsung_parser_filters_256gb_standard_models_and_explicit_bank_discount(self):
        ld = json.dumps([{
            "@type": "ProductGroup",
            "name": "Galaxy Z Fold8",
            "hasVariant": [
                {"sku": "SM-F971BZKD", "name": "Galaxy Z Fold8 256 GB｜12 GB Graphite", "offers": {"price": "179999", "availability": "https://schema.org/InStock"}},
                {"sku": "SM-F971BLVD", "name": "Galaxy Z Fold8 256 GB｜12 GB Lavender", "offers": {"price": "179999", "availability": "https://schema.org/OutOfStock"}},
                {"sku": "SM-F971BZKG", "name": "Galaxy Z Fold8 512 GB｜12 GB Graphite", "offers": {"price": "199999", "availability": "https://schema.org/InStock"}},
                {"sku": "SM-F976BZVDI", "name": "Galaxy Z Fold8 Ultra 256 GB｜12 GB Violet", "offers": {"price": "199999", "availability": "https://schema.org/InStock"}},
            ],
        }])
        html = (
            f'<script type="application/ld+json">{ld}</script>'
            '"specialMessage":"Extra ₹ 7000 instant bank discount & ₹ 2000 off with 1st Purchase Benefit" '
            '"unfoldDescription":"Incl. ₹ 7000 instant bank discount or ₹ 8000 Exchange Bonus"'
        )
        rows = tracker.parse_samsung_html(html, "Z Fold8", "SM-F971", "https://www.samsung.com/in/smartphones/galaxy-z-fold8/buy/")
        self.assertEqual(len(rows), 2)
        graphite = next(r for r in rows if r["color"] == "Graphite")
        lavender = next(r for r in rows if r["color"] == "Lavender")
        self.assertTrue(graphite["inStock"])
        self.assertEqual(graphite["listed"], 179999)
        self.assertEqual(graphite["totalDisc"], 7000)
        self.assertEqual(graphite["eff"], 172999)
        self.assertFalse(lavender["inStock"])

    def test_samsung_parser_ignores_first_purchase_and_corporate_offers_when_no_bank_discount(self):
        ld = json.dumps([{
            "@type": "ProductGroup",
            "name": "Galaxy S26 Ultra",
            "hasVariant": [
                {"sku": "SM-S948BZKB", "name": "Galaxy S26 Ultra 256 GB｜12 GB Black", "offers": {"price": "146999", "availability": "https://schema.org/InStock"}},
            ],
        }])
        html = (
            f'<script type="application/ld+json">{ld}</script>'
            '"specialMessage":"Addl. ₹ 4000 off with First Purchase Benefit" '
            '"title":"Unlock Corporate+ Privileges : Up to ₹12130 off*"'
        )
        rows = tracker.parse_samsung_html(html, "S26 Ultra", "SM-S948", "https://www.samsung.com/in/smartphones/galaxy-s26-ultra/buy/")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["totalDisc"], 0)
        self.assertEqual(rows[0]["eff"], 146999)

    def test_vijay_sales_parser_extracts_new_instock_product_jsonld(self):
        ld = json.dumps({
            "@type": "Product",
            "name": "Samsung Galaxy S26 Ultra 5G (12GB RAM, 256GB Storage) | Black",
            "offers": {
                "@type": "AggregateOffer",
                "price": "146999",
                "availability": "https://schema.org/InStock",
                "itemCondition": "https://schema.org/NewCondition",
            },
        })
        res = tracker.parse_vijaysales_html(f'<script type="application/ld+json">{ld}</script>', "S26 Ultra")
        self.assertTrue(res["ok"])
        self.assertTrue(res["inStock"])
        self.assertEqual(res["listed"], 146999)
        self.assertEqual(res["eff"], 146999)

    def test_alert_selection_and_formatting_includes_model_store_color_and_url(self):
        rows = [
            {
                "model": "S26 Ultra", "site": "Flipkart", "color": "Black", "seller": "BTPLD",
                "key": "Flipkart:MOBHKGAPRHSYRRH4", "inStock": True, "listed": 120999,
                "totalDisc": 13000, "offerDesc": "-Rs. 13,000 Flipkart live Bank offer",
                "eff": 107999, "url": "https://www.flipkart.com/samsung-galaxy-s26-ultra-5g/p/itm?pid=MOBHKGAPRHSYRRH4",
            },
            {
                "model": "Z Fold8", "site": "Samsung.com", "color": "Graphite", "seller": "",
                "key": "Samsung.com:SM-F971BZKD", "inStock": True, "listed": 151999,
                "totalDisc": 7000, "offerDesc": "-Rs. 7,000 Samsung instant bank discount",
                "eff": 144999, "url": "https://www.samsung.com/in/smartphones/galaxy-z-fold8/buy/?modelCode=SM-F971BZKDINS",
            },
            {
                "model": "Z Fold8", "site": "Vijay Sales", "color": "Graphite", "seller": "",
                "key": "Vijay Sales:259589", "inStock": True, "listed": 145000,
                "totalDisc": 0, "offerDesc": "",
                "eff": 145000, "url": "https://www.vijaysales.com/p/P259585/259589/test",
            },
        ]
        hits = tracker.select_hits(rows, buy_last={}, now_ts=10000, has_gmail=True)
        self.assertEqual(len(hits), 2)
        title, body = tracker.format_alert(hits, "12 Dec 2026, 09:00 AM IST")
        self.assertIn("S26 Ultra", title)
        self.assertIn("Z Fold8", body)
        self.assertIn("Flipkart", body)
        self.assertIn("Samsung.com", body)
        self.assertIn("1,07,999", body)
        self.assertIn("1,44,999", body)
        self.assertIn("https://www.flipkart.com/", body)

        # Dedupe within repeat window
        buy_last = {h["sig"]: 9500 for h in hits}
        self.assertEqual(tracker.select_hits(rows, buy_last=buy_last, now_ts=10000, has_gmail=True), [])


if __name__ == "__main__":
    unittest.main()
