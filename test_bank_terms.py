import datetime
import json
import unittest
from unittest.mock import patch

import offers
import tracker


class TestBankOfferDetectionAndCatalogueTeaser(unittest.TestCase):
    def test_catalogue_coupon_survives_missing_detail_but_not_denial(self):
        row = dict(site='JioMart', key='JioMart:123', pid='123', listed=146999, inStock=True,
                   url='https://www.jiomart.com/product/phone-123',
                   catalogueTeaser={'uid':'123', 'teaser-tag':'Apply JM10|Get 10% Upto Rs.200 off',
                                    'teaser-tag-todate':'2026-12-31'})
        with patch.object(tracker, 'cffi_requests') as client:
            response = client.get.return_value
            response.text = ''
            response.status_code = 404
            result = tracker.catalogue_offers(row)
            self.assertEqual((result['eff'], result['offerStatus']), (146799, 'incomplete'))
            response.status_code = 403
            blocked = tracker.catalogue_offers(row)
            self.assertEqual((blocked['eff'], blocked['offerStatus']), (146999, 'blocked'))
            response.status_code = 200
            response.text = '<title lang="en">Attention Required!</title>cf-browser-verification'
            blocked = tracker.catalogue_offers(row)
            self.assertEqual((blocked['eff'], blocked['offerStatus']), (146999, 'blocked'))
            response.status_code, response.text = 404, ''
            for modified in (dict(row, site='Croma'), dict(row, pid='')):
                self.assertEqual(tracker.catalogue_offers(modified)['eff'], 146999)
        with patch.object(tracker, 'cffi_requests', None):
            self.assertEqual(tracker.catalogue_offers(row)['eff'], 146799)

    def test_card_coupon_keeps_issuer_and_cannot_cross_banks(self):
        row = dict(site='JioMart', pid='123', listed=125000,
                   catalogueTeaser={'uid':'123', 'teaser-tag':'Apply HDFC5000|Get Flat Rs. 5,000 off on HDFC Bank Credit Card. Combinable with bank offer'})
        html = '<div class="offer-card">Flat Rs. 4,000 instant discount on ICICI Bank Credit Card. Combinable with coupon.</div>'
        result = offers.enrich(row, html)
        self.assertEqual(result['eff'], 120000)
        self.assertEqual(result['paymentOptions'][0]['issuer'], 'HDFC Bank')
        self.assertIn('HDFC Bank Credit Card', result['offerDesc'])
        self.assertIn('HDFC5000', result['offerDesc'])
        self.assertEqual(offers.enrich(row, html.replace('ICICI', 'HDFC'))['eff'], 116000)

    def test_teaser_expiry_after_nested_object_and_plural_banks(self):
        row = dict(site='JioMart', pid='123', listed=120100)
        tag = 'Apply JM10|Get 10% Upto Rs.200 off'
        for data in [{'uid':'123','teaser-tag':tag,'nested':{'a':1},'teaser-tag-todate':'2026-12-01'},
                     {'uid':'123','teaser-tag':tag+' on select banks'}]:
            self.assertEqual(offers.enrich(row, json.dumps(data))['eff'], 120100)

    def test_restricted_flipkart_pill_and_incomplete_offer_status(self):
        pill = dict(bankCardType='BANK_OFFER_PILL', offerTitle='HDFC Bank', discountedPriceText='₹5,000 off',
                    staticData=[{'contentValue':'Valid for select users only on app only.'}])
        self.assertFalse(offers._parse_flipkart_nep_pill(pill, 123000)['eligible'])
        html = '<div class="product__price--deals"><div class="deals__panels--panel-card">Up to ₹7,000 instant discount on HDFC Bank Credit Card</div></div>'
        self.assertEqual(offers.enrich(dict(site='Vijay Sales', listed=123000), html)['offerStatus'], 'incomplete')
        html = '<script>{"productDetailsPage":{"product":{"uid":123,"_custom_meta":[]}}}</script><div class="offer-card">Flat Rs. 5,000 instant discount on HDFC Bank Credit Card.</div>'
        self.assertEqual(offers.enrich(dict(site='Reliance Digital', pid='123', listed=123000), html)['offerStatus'], 'verified')

    def setUp(self):
        clock = patch.object(offers, "_today", return_value=datetime.date(2026, 12, 19), create=True)
        clock.start()
        self.addCleanup(clock.stop)

    def _jiomart_pdp_html(self, uid: str, teaser: str = "", todate: str = "", *, in_custom_json: bool = False) -> str:
        attrs = {"seller-type": "1p"}
        custom_json = {"type": "PROD"}
        if teaser:
            target = custom_json if in_custom_json else attrs
            target["teaser-tag"] = teaser
            if todate:
                target["teaser-tag-todate"] = todate
        payload = {
            "reduxData": {
                "catalog": {
                    "product_details": {
                        "type": "product",
                        "uid": int(uid) if uid.isdigit() else uid,
                        "attributes": attrs,
                        "_custom_json": custom_json,
                        "teaser_tag": "",
                    }
                },
                "cart": {"promotion_offers": {}, "coupons": {}},
            }
        }
        return f"<script>window.APP_DATA = {json.dumps(payload)};</script>"

    def test_jiomart_catalogue_teaser_applied_with_valid_sku_and_marked_incomplete(self):
        row = {
            "model": "Z Fold8",
            "site": "JioMart",
            "pid": "135672494",
            "inStock": True,
            "listed": 179999,
            "catalogueTeaser": {
                "uid": "135672494",
                "teaser-tag": "Apply JM10|Get 10% Upto Rs.200 off",
                "teaser-tag-todate": "2026-12-31",
            },
        }
        # Works when PDP HTML has product_details error (live Z Fold8 behavior)
        err_html = '<script>window.APP_DATA = {"reduxData":{"catalog":{"product_details":{"error":{"message":"Not Found."}}},"cart":{"promotion_offers":{}}}};</script>'
        for html in (err_html, ""):
            with self.subTest(empty_html=not html):
                out = offers.enrich(row, html)
                self.assertEqual(out["payable"], 179799)
                self.assertEqual(out["eff"], 179799)
                self.assertEqual(out["totalDisc"], 200)
                self.assertEqual(out["offerStatus"], "incomplete")
                coupons = [o for o in out["offers"] if o["kind"] == "coupon"]
                self.assertEqual(len(coupons), 1)
                self.assertEqual(coupons[0]["offerId"], "JM10")
                self.assertEqual(coupons[0]["title"], "Coupon JM10")
                self.assertEqual(coupons[0]["cap"], 200)
                self.assertEqual(coupons[0]["percent"], 10.0)
                self.assertEqual(coupons[0]["validity"], "2026-12-31")
                self.assertTrue(coupons[0]["eligible"])

    def test_jiomart_nested_pdp_product_details_and_catalogue_teaser_deduplicate(self):
        html = self._jiomart_pdp_html(
            "73992504",
            "Apply JM10|Get 10% Upto Rs.200 off",
            "2026-12-31",
        )
        # 1. Nested PDP product_details alone (with pid set) must extract JM10
        row_pdp_only = {
            "model": "S26 Ultra",
            "site": "JioMart",
            "pid": "73992504",
            "inStock": True,
            "listed": 146999,
        }
        out_pdp = offers.enrich(row_pdp_only, html)
        self.assertEqual(out_pdp["eff"], 146799)
        self.assertEqual(out_pdp["totalDisc"], 200)
        self.assertEqual(out_pdp["offerStatus"], "incomplete")
        self.assertEqual(len([o for o in out_pdp["offers"] if o["kind"] == "coupon"]), 1)

        # 2. Nested _custom_json inside product_details also extracts JM10
        html_cj = self._jiomart_pdp_html(
            "73992504",
            "Apply JM10|Get 10% Upto Rs.200 off",
            "2026-12-31",
            in_custom_json=True,
        )
        out_cj = offers.enrich(row_pdp_only, html_cj)
        self.assertEqual(out_cj["eff"], 146799)
        self.assertEqual(out_cj["offerStatus"], "incomplete")

        # 3. Both PDP HTML and row['catalogueTeaser'] present -> no duplicate coupon
        row_both = {
            **row_pdp_only,
            "catalogueTeaser": {
                "uid": "73992504",
                "teaser-tag": "Apply JM10 | Get 10% Upto Rs.200 off",
                "teaser-tag-todate": "2026-12-31",
            },
        }
        out_both = offers.enrich(row_both, html)
        self.assertEqual(out_both["eff"], 146799)
        self.assertEqual(out_both["totalDisc"], 200)
        self.assertEqual(out_both["offerStatus"], "incomplete")
        self.assertEqual(len([o for o in out_both["offers"] if o["kind"] == "coupon"]), 1)

    def test_jiomart_catalogue_teaser_rejects_mismatched_or_missing_sku_and_other_sites(self):
        cases = [
            ("wrong_uid", {"site": "JioMart", "pid": "73992504", "listed": 146999, "catalogueTeaser": {"uid": "99999999", "teaser-tag": "Apply JM10|Get 10% Upto Rs.200 off", "teaser-tag-todate": "2026-12-31"}}),
            ("missing_uid", {"site": "JioMart", "pid": "73992504", "listed": 146999, "catalogueTeaser": {"uid": "", "teaser-tag": "Apply JM10|Get 10% Upto Rs.200 off", "teaser-tag-todate": "2026-12-31"}}),
            ("missing_pid", {"site": "JioMart", "listed": 146999, "catalogueTeaser": {"uid": "73992504", "teaser-tag": "Apply JM10|Get 10% Upto Rs.200 off", "teaser-tag-todate": "2026-12-31"}}),
            ("other_site", {"site": "Croma", "pid": "327244", "listed": 141999, "catalogueTeaser": {"uid": "327244", "teaser-tag": "Apply JM10|Get 10% Upto Rs.200 off", "teaser-tag-todate": "2026-12-31"}}),
        ]
        for name, row in cases:
            with self.subTest(case=name):
                out = offers.enrich(row, '{"promotion_offers":{}}')
                self.assertEqual(out["eff"], row["listed"])
                self.assertEqual(out["totalDisc"], 0)
                self.assertEqual(out["offerStatus"], "incomplete")
                self.assertEqual(out["offers"], [])

        # Neighbor SKU product_details in HTML must also be rejected
        wrong_pdp = self._jiomart_pdp_html("99999999", "Apply JM10|Get 10% Upto Rs.200 off", "2026-12-31")
        out_neighbor = offers.enrich({"site": "JioMart", "pid": "73992504", "listed": 146999}, wrong_pdp)
        self.assertEqual(out_neighbor["eff"], 146999)
        self.assertEqual(out_neighbor["offerStatus"], "incomplete")

    def test_jiomart_catalogue_teaser_enforces_validity_and_cannot_bypass_expiry(self):
        for bad_date in ("2026-12-18", "2026-12-01", "not-a-date"):
            row = {
                "site": "JioMart",
                "pid": "73992504",
                "listed": 146999,
                "catalogueTeaser": {
                    "uid": "73992504",
                    "teaser-tag": "Apply JM10|Get 10% Upto Rs.200 off",
                    "teaser-tag-todate": bad_date,
                },
            }
            with self.subTest(bad_date=bad_date):
                out = offers.enrich(row, '{"promotion_offers":{}}')
                self.assertEqual(out["eff"], 146999)
                self.assertEqual(out["totalDisc"], 0)
                self.assertEqual(out["offerStatus"], "incomplete")
                self.assertEqual(out["offers"][0]["excludedReason"], "outside_or_unknown_validity")

        # Expired catalogueTeaser must NOT be bypassed by an undated HTML teaser-tag
        undated_html = self._jiomart_pdp_html("73992504", "Apply JM10|Get 10% Upto Rs.200 off", "")
        row_expired = {
            "site": "JioMart",
            "pid": "73992504",
            "listed": 146999,
            "catalogueTeaser": {
                "uid": "73992504",
                "teaser-tag": "Apply JM10|Get 10% Upto Rs.200 off",
                "teaser-tag-todate": "2026-12-01",
            },
        }
        out_mix = offers.enrich(row_expired, undated_html)
        self.assertEqual(out_mix["eff"], 146999)
        self.assertEqual(out_mix["totalDisc"], 0)
        self.assertEqual(len(out_mix["offers"]), 1)
        self.assertEqual(out_mix["offers"][0]["excludedReason"], "outside_or_unknown_validity")

    def test_jiomart_catalogue_teaser_enforces_full_clause_and_unverified_eligibility(self):
        restricted_clauses = [
            ("first_order", "Apply FIRST10|Get 10% Upto Rs.200 off on first order", "first_purchase"),
            ("emi_only", "Apply EMI10|Get 10% Upto Rs.200 off on Credit Card EMI", "emi"),
            ("upto_no_pct", "Apply JM10|Get up to Rs. 500 off", "unverified_terms"),
            ("min_spend_dot", "Apply JM10|Get 10% Upto Rs.200 off|Min. order Rs. 2,00,000", "below_min_spend"),
            ("unknown_card_issuer", "Apply JM10|Get 10% Upto Rs.200 off on select credit cards", "unknown_issuer"),
            ("select_users", "Apply JM10|Get 10% Upto Rs.200 off for select users", "unverified_terms"),
            ("app_only", "Apply JM10|Get 10% Upto Rs.200 off on app only", "unverified_terms"),
        ]
        for label, clause, expected_reason in restricted_clauses:
            row = {
                "site": "JioMart",
                "pid": "73992504",
                "listed": 146999,
                "catalogueTeaser": {
                    "uid": "73992504",
                    "teaser-tag": clause,
                    "teaser-tag-todate": "2026-12-31",
                },
            }
            with self.subTest(label=label):
                out = offers.enrich(row, "")
                self.assertEqual(out["eff"], 146999)
                self.assertEqual(out["totalDisc"], 0)
                self.assertEqual(out["offerStatus"], "incomplete")
                self.assertTrue(out["offers"])
                self.assertFalse(out["offers"][0]["eligible"])
                self.assertEqual(out["offers"][0]["excludedReason"], expected_reason)

        # Blocked HTML still stays blocked even when catalogueTeaser is present
        blocked = "<html><head><title>Access Denied</title></head><body>403</body></html>"
        row_ok = {
            "site": "JioMart",
            "pid": "73992504",
            "listed": 146999,
            "catalogueTeaser": {
                "uid": "73992504",
                "teaser-tag": "Apply JM10|Get 10% Upto Rs.200 off",
                "teaser-tag-todate": "2026-12-31",
            },
        }
        out_blocked = offers.enrich(row_ok, blocked)
        self.assertEqual(out_blocked["offerStatus"], "blocked")
        self.assertEqual(out_blocked["eff"], 146999)
        self.assertEqual(out_blocked["offers"], [])

    def test_coupon_only_pages_are_never_marked_verified(self):
        # JioMart coupon without literal "promotion_offers":{}
        jm_html = '{"uid":"73992504","teaser-tag":"Apply JM10|Get 10% Upto Rs.200 off","teaser-tag-todate":"2026-12-31"}'
        out_jm = offers.enrich({"site": "JioMart", "pid": "73992504", "listed": 146999}, jm_html)
        self.assertEqual(out_jm["eff"], 146799)
        self.assertEqual(out_jm["offerStatus"], "incomplete")

        # Croma / Reliance Digital coupon-only DOM without any bank offer
        dom_coupon = '<div class="pdp-offers"><div class="offer-card">Apply SAVE500 coupon for Flat ₹500 off</div></div>'
        for site in ("Croma", "Reliance Digital"):
            with self.subTest(site=site):
                out = offers.enrich({"site": site, "listed": 141999}, dom_coupon)
                self.assertEqual(out["eff"], 141499)
                self.assertEqual(out["offerStatus"], "incomplete")

        # Vijay Sales coupon-only with dynamic deals shell
        vs_coupon = (
            '<div class="product__price--deals">'
            '<div class="product__price--deals-coupon">Apply VS500 coupon for Flat ₹500 off</div>'
            '</div>'
        )
        out_vs = offers.enrich({"site": "Vijay Sales", "listed": 141999}, vs_coupon)
        self.assertEqual(out_vs["eff"], 141499)
        self.assertEqual(out_vs["offerStatus"], "incomplete")

    def test_reliance_digital_pg_offer_never_deducted_and_never_leaks_similar_products(self):
        state = {
            "productDetailsPage": {
                "product": {
                    "uid": 9959789,
                    "_custom_meta": [
                        {"key": "pg_offer", "value": json.dumps({"bank": "", "subtitle": None, "discount": "10000.0"})},
                        {"key": "coupon_offer", "value": "null"},
                        {"key": "promo_offer", "value": "null"},
                    ],
                },
                "similar_compare_products": {
                    "items": [
                        {
                            "uid": 8888888,
                            "_custom_meta": [
                                {"key": "pg_offer", "value": json.dumps({"bank": "SBI", "subtitle": None, "discount": "5799.8"})},
                            ],
                        }
                    ]
                },
            }
        }
        html = f"<script>window.__INITIAL_STATE__ = {json.dumps(state)};</script>"
        row = {"site": "Reliance Digital", "pid": "9959789", "listed": 146999}
        out = offers.enrich(row, html)
        self.assertEqual(out["eff"], 146999)
        self.assertEqual(out["totalDisc"], 0)
        self.assertEqual(out["offerStatus"], "incomplete")
        # Records main product's unverified pg_offer teaser without leaking neighbor SBI 5799
        self.assertEqual(len(out["offers"]), 1)
        teaser = out["offers"][0]
        self.assertFalse(teaser["eligible"])
        self.assertIsNone(teaser["amount"])
        self.assertEqual(teaser["cap"], 10000)
        self.assertEqual(teaser["excludedReason"], "unverified_terms")

        # Even when main product pg_offer names a bank, missing card/EMI/validity terms -> unverified, no deduction
        state["productDetailsPage"]["product"]["_custom_meta"][0]["value"] = json.dumps(
            {"bank": "SBI", "subtitle": None, "discount": "5000.0"}
        )
        html_named = f"<script>window.__INITIAL_STATE__ = {json.dumps(state)};</script>"
        out_named = offers.enrich(row, html_named)
        self.assertEqual(out_named["eff"], 146999)
        self.assertEqual(out_named["offerStatus"], "incomplete")
        self.assertEqual(out_named["offers"][0]["issuer"], "SBI")
        self.assertEqual(out_named["offers"][0]["excludedReason"], "unverified_terms")

        # Mismatched product uid -> ignore pg_offer completely
        out_wrong = offers.enrich({"site": "Reliance Digital", "pid": "1111111", "listed": 146999}, html_named)
        self.assertEqual(out_wrong["eff"], 146999)
        self.assertEqual(out_wrong["offerStatus"], "incomplete")
        self.assertEqual(out_wrong["offers"], [])

    def test_pnb_issuer_and_croma_vijay_sales_static_incomplete_shells(self):
        # PNB Credit Card Non-EMI with valid terms is recognized
        pnb_html = (
            '<div class="pdp-bank-offers">'
            '<li>10% Instant Discount up to Rs. 7,500 on Punjab National Bank Credit Card Non-EMI. '
            'Min. order Rs. 1,00,000. Valid till 31 Dec 2026.</li>'
            '</div>'
        )
        out_pnb = offers.enrich({"site": "Reliance Digital", "listed": 146999}, pnb_html)
        self.assertEqual(out_pnb["eff"], 139499)
        self.assertEqual(out_pnb["totalDisc"], 7500)
        self.assertEqual(out_pnb["offerStatus"], "verified")
        self.assertEqual(out_pnb["offers"][0]["issuer"], "Punjab National Bank")

        # Live-shaped Croma static __INITIAL_DATA__ without bank offers -> incomplete, no deduction
        croma_static = (
            '<script>window.__INITIAL_DATA__ = {"pdpReducer":{"pdpData":{"discount":0,'
            '"isEmiApplicable":"true","storeoffer":[]}},"pdpPriceReducer":{"pdpPriceData":'
            '{"sellingPrice":{"value":"141999.00"}}}};</script>'
        )
        out_croma = offers.enrich({"site": "Croma", "pid": "327244", "listed": 141999}, croma_static)
        self.assertEqual(out_croma["eff"], 141999)
        self.assertEqual(out_croma["offerStatus"], "incomplete")
        self.assertEqual(out_croma["offers"], [])

        # Live-shaped Vijay Sales empty deals shell + AEM bank disclaimer text -> incomplete, no deduction
        vs_static = (
            '<div class="product__price--deals"><a href="#" id="extradealsbtn">See All</a>'
            '<div class="product__price--deals-coupon"><span></span></div></div>'
            '<div data-cf=\'{"hdfc":{"bankLogoText":"HDFC Bank Credit Card","thingsToRememberText":'
            '"Any bank offers or discounts shown on the product page are applicable only on select cards."}}\'></div>'
        )
        out_vs = offers.enrich({"site": "Vijay Sales", "pid": "252441", "listed": 141999}, vs_static)
        self.assertEqual(out_vs["eff"], 141999)
        self.assertEqual(out_vs["offerStatus"], "incomplete")
        self.assertEqual(out_vs["offers"], [])


if __name__ == "__main__":
    unittest.main()
