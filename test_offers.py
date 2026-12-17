import json
import datetime
from unittest.mock import patch
import unittest

import offers


class TestOfferExtractionAndPricing(unittest.TestCase):
    def test_ineligible_and_ambiguous_promotions(self):
        for text in ['Max ₹7,000 instant discount on select Credit Cards','Save ₹15,000 on MRP',
                     '<div>Flat ₹8,000 Instant Discount on HDFC Bank Credit Card</div><div>Credit Card EMI transactions only</div>']:
            for site,cls in [('Vijay Sales','deals__panels--panel-card'),('Croma','offer-card'),('Amazon.in','vsx-offer-item')]:
                page=f'<div id="InstantBankDiscount"><div class="{cls}">{text}</div></div>'
                with self.subTest(site=site,text=text):
                    self.assertEqual(offers.enrich(dict(site=site,listed=125000),page)['eff'],125000)

    def test_no_savings_from_price_or_restricted_pill(self):
        for text,terms in [('Buy at ₹1,35,999',''),('',''),('₹7,000 off','EMI only')]:
            pill=dict(offerTitle='HDFC Bank',discountedPriceText=text,discountedPrice=135999,staticData=[dict(contentValue=terms)])
            self.assertFalse((offers._parse_flipkart_nep_pill(pill,139999) or {}).get('eligible'))

    def test_no_vague_stacking_or_other_sku(self):
        page='<div class="offer-card">Flat ₹5,000 off on HDFC Bank Credit Card on top of sale price</div><div class="offer-card">Flat ₹4,000 Instant Discount on HDFC Bank Credit Card</div>'
        self.assertEqual(offers.enrich(dict(site='Croma',listed=128000),page)['eff'],123000)
        other='{"uid":"456","teaser-tag":"Apply CODE|Get ₹10000 off"}'
        self.assertEqual(offers.enrich(dict(site='JioMart',listed=125000,pid='123'),other)['eff'],125000)
        for page in ['"modelCode":"ABC","specialMessage":"Extra ₹ 7000 instant bank discount on HDFC & ICICI Credit Card EMI"',
                     '{"modelCode":"ABC"},{"modelCode":"DEF","unfoldDescription":"Extra ₹ 7000 instant bank discount on HDFC"}']:
            self.assertEqual(offers.enrich(dict(site='Samsung.com',listed=125000,pid='ABC'),page)['eff'],125000)

    def setUp(self):
        clock = patch.object(offers, '_today', return_value=datetime.date(2026,12,5), create=True)
        clock.start()
        self.addCleanup(clock.stop)

    def test_reject_outside_validity(self):
        row = dict(site='Croma', listed=124000)
        for date in ['Valid till 4 Dec 2026', 'Valid from Dec 6, 2026', 'Valid till 2026-12-01']:
            page = '<div class="offer-card">Flat ₹5,000 Instant Discount on ICICI Bank Credit Card Non-EMI. '+date+'.</div>'
            self.assertEqual(offers.enrich(row, page)['eff'], 124000)

    def test_samsung_neighbour_discount_excluded(self):
        row = dict(site='Samsung.com',pid='SM-S948BZKB',listed=124000)
        page = '{"modelCode":"SM-S948BZKB"},{"modelCode":"SM-S948BZWC","specialMessage":"Extra ₹ 7000 instant bank discount"}'
        self.assertEqual(offers.enrich(row, page)['eff'], 124000)

    def test_contract_starts_strictly_from_listed_and_does_not_mutate_row(self):
        row = {
            "model": "S26 Ultra",
            "site": "Flipkart",
            "color": "Black",
            "storage": "256 GB",
            "pid": "MOBHKGAPRHSYRRH4",
            "inStock": True,
            "listed": 139999,
            # Stale pre-existing values from naive parser must be ignored
            "totalDisc": 9000,
            "eff": 130999,
            "offerDesc": "-Rs. 9,000 stale",
        }
        snapshot = dict(row)
        out = offers.enrich(row, "")
        self.assertEqual(row, snapshot)
        for key in ("eff", "totalDisc", "offerDesc", "payable", "cashback", "offers", "offerStatus"):
            self.assertIn(key, out)
        self.assertEqual(out["listed"], 139999)
        self.assertEqual(out["payable"], 139999)
        self.assertEqual(out["cashback"], 0)
        self.assertEqual(out["eff"], 139999)
        self.assertEqual(out["totalDisc"], 0)
        self.assertEqual(out["offerStatus"], "incomplete")

    def test_unavailable_and_blocked_and_unparsed_statuses(self):
        oos = {"model": "S26 Ultra", "site": "Flipkart", "inStock": False, "listed": 139999}
        res_oos = offers.enrich(oos, "<html>product</html>")
        self.assertEqual(res_oos["offerStatus"], "unavailable")
        self.assertEqual(res_oos["eff"], 139999)

        base = {"model": "Z Fold8", "site": "Amazon.in", "inStock": True, "listed": 179999}
        blocked_html = "<html><head><title>Robot Check</title></head><body>Enter the characters you see below</body></html>"
        res_blocked = offers.enrich(base, blocked_html)
        self.assertEqual(res_blocked["offerStatus"], "blocked")
        self.assertEqual(res_blocked["payable"], 179999)
        self.assertEqual(res_blocked["eff"], 179999)
        self.assertEqual(res_blocked["totalDisc"], 0)

        cf_html = "<html><head><title>Attention Required! | Cloudflare</title></head><body>Access Denied</body></html>"
        res_cf = offers.enrich({"model": "S26 Ultra", "site": "Croma", "inStock": True, "listed": 139999}, cf_html)
        self.assertEqual(res_cf["offerStatus"], "blocked")
        self.assertEqual(res_cf["eff"], 139999)

        res_garbage = offers.enrich(base, "<html><body>random placeholder without product markers</body></html>")
        self.assertEqual(res_garbage["offerStatus"], "unparsed")
        self.assertEqual(res_garbage["eff"], 179999)

    def test_flipkart_live_nep_offers_cashback_deduped_fee_and_unknown_fee(self):
        nep_widget = {
            "type": "ATLAS_NEP_V2",
            "data": {
                "collapseTitle": "Buy at ₹1,35,999",
                "offers": [
                    {
                        "value": {
                            "type": "BANK_TAB",
                            "title": "₹1,35,999",
                            "subtitle": "Lowest price for you",
                            "offerSummariesRC": [
                                {
                                    "value": {
                                        "type": "NepOffers",
                                        "offerType": "EXCHANGE",
                                        "offerTitle": "Exchange offer",
                                        "discountedPriceText": "Up to ₹77,150",
                                    }
                                },
                                {
                                    "value": {
                                        "type": "NepOffers",
                                        "offerType": "PBO",
                                        "offerTitle": "Bank offers",
                                        "discountedPriceText": "₹4,000 off",
                                        "bankOfferGrid": [
                                            {
                                                "value": {
                                                    "type": "NepOffers",
                                                    "bankCardType": "BANK_OFFER_PILL",
                                                    "selected": True,
                                                    "offerTitle": "Flipkart Axis",
                                                    "discountedPriceText": "₹4,000 off",
                                                    "offerSubTitleRC": {
                                                        "value": {
                                                            "contentList": [
                                                                {"contentValue": "Credit Card • Cashback", "contentType": "TEXT"}
                                                            ]
                                                        },
                                                        "action": {
                                                            "params": {
                                                                "offerBottomsheetDetails": {
                                                                    "value": {
                                                                        "type": "NepOffers",
                                                                        "offerTitle": "Flipkart Axis",
                                                                        "discountedPriceText": "₹4,000 off",
                                                                        "staticData": [
                                                                            {"contentValue": "Cashback offer", "contentType": "TEXT"},
                                                                            {"contentValue": "Cashback will be credited to your card/bank account after the return period ends.", "contentType": "TEXT"},
                                                                            {"contentValue": "Valid till Feb 15, 2027, 11:59 PM and until stock lasts.", "contentType": "TEXT"},
                                                                        ],
                                                                        "actionCta": {
                                                                            "action": {
                                                                                "params": {
                                                                                    "userSelectionContext": json.dumps({
                                                                                        "offerContext": {
                                                                                            "type": "PBO",
                                                                                            "offerIds": ["nb:mp:11pp686j14"],
                                                                                            "eitherOrContext": None,
                                                                                            "bankProviders": ["FLIPKARTAXISBANK"],
                                                                                            "instruments": ["CREDIT_CARD"],
                                                                                            "transactionType": "FULL_SWIPE",
                                                                                        }
                                                                                    })
                                                                                }
                                                                            }
                                                                        },
                                                                    }
                                                                }
                                                            }
                                                        },
                                                    },
                                                }
                                            },
                                            {
                                                "value": {
                                                    "type": "NepOffers",
                                                    "bankCardType": "BANK_OFFER_PILL",
                                                    "selected": False,
                                                    "offerTitle": "Flipkart SBI",
                                                    "discountedPriceText": "₹4,000 off",
                                                    "offerSubTitleRC": {
                                                        "value": {
                                                            "contentList": [
                                                                {"contentValue": "Credit Card • Cashback", "contentType": "TEXT"}
                                                            ]
                                                        },
                                                        "action": {
                                                            "params": {
                                                                "offerBottomsheetDetails": {
                                                                    "value": {
                                                                        "type": "NepOffers",
                                                                        "offerTitle": "Flipkart SBI",
                                                                        "discountedPriceText": "₹4,000 off",
                                                                        "staticData": [
                                                                            {"contentValue": "Cashback offer", "contentType": "TEXT"},
                                                                            {"contentValue": "Cashback will be credited to your card/bank account after the return period ends.", "contentType": "TEXT"},
                                                                            {"contentValue": "Valid till Dec 30, 2026, 11:59 PM and until stock lasts.", "contentType": "TEXT"},
                                                                        ],
                                                                        "actionCta": {
                                                                            "action": {
                                                                                "params": {
                                                                                    "userSelectionContext": json.dumps({
                                                                                        "offerContext": {
                                                                                            "type": "PBO",
                                                                                            "offerIds": ["nb:mp:08zg8xlg30"],
                                                                                            "eitherOrContext": None,
                                                                                            "bankProviders": ["FLIPKARTSBI"],
                                                                                            "instruments": ["CREDIT_CARD"],
                                                                                            "transactionType": "FULL_SWIPE",
                                                                                        }
                                                                                    })
                                                                                }
                                                                            }
                                                                        },
                                                                    }
                                                                }
                                                            }
                                                        },
                                                    },
                                                }
                                            },
                                        ],
                                    }
                                },
                            ],
                        }
                    },
                    {
                        "value": {
                            "type": "EMI_TAB",
                            "title": "₹47,995 x 3m",
                            "offerSummariesRC": [
                                {
                                    "value": {
                                        "type": "NepOffers",
                                        "offerType": "PBO_EMI",
                                        "offerTitle": "EMI offers",
                                        "bankOfferGrid": [
                                            {
                                                "value": {
                                                    "type": "NepOffers",
                                                    "bankCardType": "EMI_OFFER_PILL",
                                                    "offerTitle": "HDFC Bank",
                                                    "discountedPriceText": "₹48,073/m",
                                                }
                                            }
                                        ],
                                    }
                                }
                            ],
                        }
                    },
                ],
            },
        }
        # Include both DOM and JSON occurrences of Protect Promise Fee + unknown Secured Packaging Fee + advertised effective price
        html = (
            '<div>+₹299 Protect Promise Fee</div>'
            '"text":"with Bank offer + more" "text":"₹1,35,999" '
            '"label_4":{"value":{"text":"+₹ Secured Packaging Fee"}},'
            '"label_3":{"value":{"text":"+₹299 Protect Promise Fee"}},'
            f'"widget":{json.dumps(nep_widget)}'
        )
        row = {"model": "S26 Ultra", "site": "Flipkart", "inStock": True, "listed": 139999}
        out = offers.enrich(row, html)

        # Fee ₹299 must be counted ONCE, cashback ₹4,000 is post-purchase (does NOT reduce payable),
        # and Flipkart Axis + Flipkart SBI are separate payment options (never stacked to ₹8,000).
        self.assertEqual(out["fees"], 299)
        self.assertEqual(out["payable"], 140298)
        self.assertEqual(out["cashback"], 4000)
        self.assertEqual(out["eff"], 136298)
        self.assertEqual(out["totalDisc"], 4000)
        self.assertEqual(out["unknownFees"], ["Secured Packaging Fee"])
        # Unknown fee prevents labeling as verified checkout total
        self.assertEqual(out["offerStatus"], "incomplete")
        self.assertIn("Secured Packaging Fee", out["offerDesc"])
        # Both payment options compared separately
        issuers = {opt["issuer"] for opt in out["paymentOptions"] if opt["issuer"]}
        self.assertEqual(issuers, {"Flipkart Axis", "Flipkart SBI"})
        # Exchange and EMI recorded as excluded
        excluded_reasons = {o["excludedReason"] for o in out["offers"] if not o["eligible"]}
        self.assertIn("exchange", excluded_reasons)
        self.assertIn("emi", excluded_reasons)
        # Validity captured
        axis_offer = next(o for o in out["offers"] if o["issuer"] == "Flipkart Axis" and o["kind"] == "cashback")
        self.assertIn("Feb 15, 2027", axis_offer["validity"])
        self.assertEqual(axis_offer["cardType"], "Credit Card")

    def test_flipkart_summary_only_without_nep_details_does_not_deduct(self):
        html = '"text":"₹1,39,999" "text":"with Bank offer" "text":"₹1,35,999" "text":"Buy now"'
        row = {"model": "S26 Ultra", "site": "Flipkart", "inStock": True, "listed": 139999}
        out = offers.enrich(row, html)
        self.assertEqual(out["payable"], 139999)
        self.assertEqual(out["cashback"], 0)
        self.assertEqual(out["eff"], 139999)
        self.assertEqual(out["totalDisc"], 0)
        self.assertEqual(out["offerStatus"], "incomplete")

    def test_december_5_overlap_exact_math_with_and_without_verified_coins(self):
        # Spec: ₹1,31,999 less ₹11,000 and ₹9,000 plus ₹865 less 60 verified coins = ₹1,12,804 payable;
        # ₹4,000 cashback gives ₹1,08,804 net.
        nep_widget = {
            "type": "ATLAS_NEP_V2",
            "data": {
                "collapseTitle": "Buy at ₹1,07,999",
                "offers": [
                    {
                        "value": {
                            "type": "BANK_TAB",
                            "title": "₹1,07,999",
                            "offerSummariesRC": [
                                {
                                    "value": {
                                        "type": "NepOffers",
                                        "offerType": "INSTANT_SAVING",
                                        "offerTitle": "Special Instant Saving",
                                        "discountedPriceText": "₹11,000 off",
                                        "selected": True,
                                        "staticData": [
                                            {"contentValue": "Instant saving combinable with bank offer and cashback", "contentType": "TEXT"},
                                            {"contentValue": "Valid till Dec 5, 2026", "contentType": "TEXT"},
                                        ],
                                    }
                                },
                                {
                                    "value": {
                                        "type": "NepOffers",
                                        "offerType": "SUPERCOIN",
                                        "offerTitle": "SuperCoin Offer",
                                        "discountedPriceText": "Save ₹60 using 60 SuperCoins",
                                        "staticData": [
                                            {"contentValue": "Redeem 60 SuperCoins for ₹60 off. Combinable with bank offer.", "contentType": "TEXT"},
                                        ],
                                    }
                                },
                                {
                                    "value": {
                                        "type": "NepOffers",
                                        "offerType": "PBO",
                                        "offerTitle": "Bank offers",
                                        "bankOfferGrid": [
                                            {
                                                "value": {
                                                    "type": "NepOffers",
                                                    "bankCardType": "BANK_OFFER_PILL",
                                                    "selected": True,
                                                    "offerTitle": "Flipkart Axis",
                                                    "discountedPriceText": "₹9,000 off",
                                                    "offerSubTitleRC": {
                                                        "value": {
                                                            "contentList": [
                                                                {"contentValue": "Credit Card • Instant Discount", "contentType": "TEXT"}
                                                            ]
                                                        },
                                                        "action": {
                                                            "params": {
                                                                "offerBottomsheetDetails": {
                                                                    "value": {
                                                                        "type": "NepOffers",
                                                                        "offerTitle": "Flipkart Axis",
                                                                        "discountedPriceText": "₹9,000 off",
                                                                        "staticData": [
                                                                            {"contentValue": "Flat ₹9,000 instant bank discount on Flipkart Axis Credit Card. Combinable with instant saving and ₹4,000 Flipkart Axis cashback.", "contentType": "TEXT"},
                                                                        ],
                                                                        "actionCta": {
                                                                            "action": {
                                                                                "params": {
                                                                                    "userSelectionContext": json.dumps({
                                                                                        "offerContext": {
                                                                                            "type": "PBO",
                                                                                            "offerIds": ["fk-axis-inst-9k"],
                                                                                            "eitherOrContext": None,
                                                                                            "bankProviders": ["FLIPKARTAXISBANK"],
                                                                                            "instruments": ["CREDIT_CARD"],
                                                                                            "transactionType": "FULL_SWIPE",
                                                                                        }
                                                                                    })
                                                                                }
                                                                            }
                                                                        },
                                                                    }
                                                                }
                                                            }
                                                        },
                                                    },
                                                }
                                            },
                                            {
                                                "value": {
                                                    "type": "NepOffers",
                                                    "bankCardType": "BANK_OFFER_PILL",
                                                    "selected": True,
                                                    "offerTitle": "Flipkart Axis",
                                                    "discountedPriceText": "₹4,000 off",
                                                    "offerSubTitleRC": {
                                                        "value": {
                                                            "contentList": [
                                                                {"contentValue": "Credit Card • Cashback", "contentType": "TEXT"}
                                                            ]
                                                        },
                                                        "action": {
                                                            "params": {
                                                                "offerBottomsheetDetails": {
                                                                    "value": {
                                                                        "type": "NepOffers",
                                                                        "offerTitle": "Flipkart Axis",
                                                                        "discountedPriceText": "₹4,000 off",
                                                                        "staticData": [
                                                                            {"contentValue": "Cashback offer combinable with instant bank discount and instant saving.", "contentType": "TEXT"},
                                                                            {"contentValue": "Cashback will be credited after return period ends.", "contentType": "TEXT"},
                                                                        ],
                                                                        "actionCta": {
                                                                            "action": {
                                                                                "params": {
                                                                                    "userSelectionContext": json.dumps({
                                                                                        "offerContext": {
                                                                                            "type": "PBO",
                                                                                            "offerIds": ["fk-axis-cb-4k"],
                                                                                            "eitherOrContext": None,
                                                                                            "bankProviders": ["FLIPKARTAXISBANK"],
                                                                                            "instruments": ["CREDIT_CARD"],
                                                                                            "transactionType": "FULL_SWIPE",
                                                                                        }
                                                                                    })
                                                                                }
                                                                            }
                                                                        },
                                                                    }
                                                                }
                                                            }
                                                        },
                                                    },
                                                }
                                            },
                                        ],
                                    }
                                },
                            ],
                        }
                    }
                ],
            },
        }
        html = (
            '"label_3":{"value":{"text":"+₹299 Protect Promise Fee"}},'
            '"label_4":{"value":{"text":"+₹566 Secured Packaging Fee"}},'
            f'"widget":{json.dumps(nep_widget)}'
        )

        # Without verifiedCoins: NEVER assume coin balance
        row_no_coins = {"model": "S26 Ultra", "site": "Flipkart", "inStock": True, "listed": 131999}
        out_no_coins = offers.enrich(row_no_coins, html)
        self.assertEqual(out_no_coins["fees"], 865)
        self.assertEqual(out_no_coins["payable"], 112864)
        self.assertEqual(out_no_coins["cashback"], 4000)
        self.assertEqual(out_no_coins["eff"], 108864)
        self.assertEqual(len(out_no_coins["accountCredits"]), 1)
        self.assertEqual(out_no_coins["accountCredits"][0]["amount"], 60)
        self.assertEqual(out_no_coins["offerStatus"], "verified")

        # With 60 verified coins: exact Dec 5 overlap numbers
        row_verified = {"model": "S26 Ultra", "site": "Flipkart", "inStock": True, "listed": 131999, "verifiedCoins": 60}
        out_verified = offers.enrich(row_verified, html)
        self.assertEqual(out_verified["fees"], 865)
        self.assertEqual(out_verified["payable"], 112804)
        self.assertEqual(out_verified["cashback"], 4000)
        self.assertEqual(out_verified["eff"], 108804)
        self.assertEqual(out_verified["totalDisc"], 24060)
        self.assertEqual(out_verified["offerStatus"], "verified")

    def test_incompatible_offers_are_never_stacked(self):
        # Two offers on same listing WITHOUT explicit compatibility (and one with explicit "cannot be combined")
        html = (
            '<div id="corePriceDisplay_desktop_feature_div"><span class="a-price-whole">1,39,999</span></div>'
            '<div id="promoPriceBlockMessage_feature_div">Apply ₹5,000 coupon. Cannot be combined with bank offers.</div>'
            '<div id="InstantBankDiscount">'
            '<div class="vsx-offer-item">Flat ₹7,000 Instant Discount on HDFC Bank Credit Card Non-EMI transactions. Minimum purchase value ₹50,000.</div>'
            '<div class="vsx-offer-item">Flat ₹6,000 Instant Discount on ICICI Bank Credit Card Non-EMI transactions. Minimum purchase value ₹50,000.</div>'
            '</div>'
        )
        row = {"model": "S26 Ultra", "site": "Amazon.in", "inStock": True, "listed": 139999}
        out = offers.enrich(row, html)
        # Best single option is HDFC ₹7,000 (NOT ₹7,000 + ₹5,000 = ₹12,000, and NOT ₹7,000 + ₹6,000 = ₹13,000)
        self.assertEqual(out["payable"], 132999)
        self.assertEqual(out["cashback"], 0)
        self.assertEqual(out["eff"], 132999)
        self.assertEqual(out["totalDisc"], 7000)
        self.assertEqual(out["offerStatus"], "verified")
        # Both HDFC and ICICI evaluated separately in paymentOptions
        issuers = {opt["issuer"] for opt in out["paymentOptions"] if opt["issuer"]}
        self.assertEqual(issuers, {"HDFC Bank", "ICICI Bank"})

    def test_amazon_live_summary_teasers_with_empty_ajax_sheets_make_no_unverifiable_deductions(self):
        html = (
            '<span id="productTitle">Samsung Galaxy Z Fold8 5G (Cream, 12GB RAM, 256GB Storage)</span>'
            '<div id="corePriceDisplay_desktop_feature_div"><span class="a-price-whole">1,79,999</span></div>'
            '<div id="itembox-NoCostEmi">No Cost EMI Upto ₹15,534.76 EMI interest savings on select Credit Cards 2 offers</div>'
            '<div id="itembox-GCCashback">Cashback Upto ₹5,399.00 cashback as Amazon Pay Balance when you pay with Amazon Pay ICICI Bank Credit Cards 1 offer</div>'
            '<div id="GCCashback-single-offer" style="display:none"><div class="vsx__offer-sideSheet-ajax-block aok-hidden"> </div></div>'
            '<div id="itembox-InstantBankDiscount">Bank Offer Upto ₹7,000.00 discount on select Credit Cards 9 offers</div>'
            '<div id="InstantBankDiscount" style="display:none"><div class="vsx__offer-sideSheet-ajax-block aok-hidden"> </div></div>'
            '<div id="itembox-Partner">Partner Offers Get GST invoice and save up to 18% on business purchases. 1 offer</div>'
            # Sponsored product coupon MUST be ignored!
            '<div id="sp_detail_B0GQTX344C_couponBadge">You pay ₹138.00 with coupon</div>'
        )
        row = {"model": "Z Fold8", "site": "Amazon.in", "inStock": True, "listed": 179999}
        out = offers.enrich(row, html)
        self.assertEqual(out["payable"], 179999)
        self.assertEqual(out["cashback"], 0)
        self.assertEqual(out["eff"], 179999)
        self.assertEqual(out["totalDisc"], 0)
        self.assertEqual(out["offerStatus"], "incomplete")
        reasons = {o["excludedReason"] for o in out["offers"] if not o["eligible"]}
        self.assertIn("unverified_terms", reasons)
        self.assertIn("emi", reasons)
        self.assertIn("corporate", reasons)

    def test_amazon_populated_sidesheet_cashback_and_non_emi_bank_offers(self):
        html = (
            '<span id="productTitle">Samsung Galaxy S26 Ultra 5G (Black, 12GB RAM, 512GB Storage)</span>'
            '<div id="corePriceDisplay_desktop_feature_div"><span class="a-price-whole">1,59,999</span></div>'
            '<div id="GCCashback-single-offer">'
            '<div class="vsx-offer-item">Get 5% back with Amazon Pay ICICI Bank credit card for Prime members. 3% back for others. Not applicable on EMI orders.</div>'
            '</div>'
            '<div id="InstantBankDiscount">'
            '<div class="vsx-offer-item">Flat ₹8,000 Instant Discount on SBI Credit Card EMI transactions. Min purchase ₹50,000.</div>'
            '<div class="vsx-offer-item">10% Instant Discount up to ₹3,000 on HDFC Bank Credit Card Non-EMI transactions. Minimum purchase value ₹40,000.</div>'
            '</div>'
        )
        row = {"model": "S26 Ultra", "site": "Amazon.in", "storage": "512 GB", "inStock": True, "listed": 159999}
        out = offers.enrich(row, html)
        # SBI ₹8,000 is EMI-only -> excluded!
        # HDFC Non-EMI = min(159999 * 10%, 3000) = ₹3,000 instant discount -> payable 156999, net 156999
        # Amazon Pay ICICI conservative non-Prime rate = int(159999 * 3%) = ₹4,799 later cashback -> payable 159999, net 155200
        # Best net option is Amazon Pay ICICI cashback (155200 < 156999), never stacked with HDFC!
        self.assertEqual(out["payable"], 159999)
        self.assertEqual(out["cashback"], 4799)
        self.assertEqual(out["eff"], 155200)
        self.assertEqual(out["totalDisc"], 4799)
        self.assertEqual(out["offerStatus"], "verified")
        # Both payment options present separately
        opt_map = {opt["issuer"]: opt for opt in out["paymentOptions"] if opt["issuer"]}
        self.assertEqual(opt_map["HDFC Bank"]["payable"], 156999)
        self.assertEqual(opt_map["HDFC Bank"]["net"], 156999)
        self.assertEqual(opt_map["Amazon Pay ICICI"]["payable"], 159999)
        self.assertEqual(opt_map["Amazon Pay ICICI"]["cashback"], 4799)
        self.assertEqual(opt_map["Amazon Pay ICICI"]["net"], 155200)

    def test_samsung_excludes_first_purchase_corporate_emi_future_and_no_double_sub(self):
        # Live S26 Ultra pattern: ONLY excluded offers
        html_s26 = (
            '"modelCode":"SM-S948BZKB","price":"141999","specialMessage":"Addl. ₹ 4000 off with First Purchase Benefit"'
            '"unfoldTitle":"Holiday Sale : Get at ₹ 137999 <s>₹ 141999</s>"'
            '"unfoldDescription":"• Incl. ₹ 4000 off with First Purchase Benefit<br />'
            '• Up to 24M Low Cost EMI (Savings worth ₹ 4056)<br />'
            '• Earn up to ₹ 2919 worth reward points for your next purchase"'
            '"unfoldTitle":"Unlock Corporate+ Privileges : Extra 7% additional discount with your work email ID"'
        )
        row_s26 = {"model": "S26 Ultra", "site": "Samsung.com", "pid": "SM-S948BZKB", "inStock": True, "listed": 141999}
        out_s26 = offers.enrich(row_s26, html_s26)
        self.assertEqual(out_s26["payable"], 141999)
        self.assertEqual(out_s26["eff"], 141999)
        self.assertEqual(out_s26["totalDisc"], 0)
        self.assertEqual(out_s26["offerStatus"], "verified")
        reasons = {o["excludedReason"] for o in out_s26["offers"] if not o["eligible"]}
        self.assertTrue({"first_purchase", "emi", "future_purchase", "corporate"}.issubset(reasons))

        # Live Z Fold8 pattern: explicit flat ₹7,000 instant bank discount + advertised effective price + excluded offers
        html_fold = (
            '"modelCode":"SM-F971BZKD","price":"179999","specialMessage":"Extra ₹ 7000 instant bank discount &<br>₹ 2000 off with 1st Purchase Benefit"'
            '"unfoldTitle":"Holiday Sale : Get at ₹ 170999* <s>₹179999</s>"'
            '"unfoldDescription":"• Incl. ₹ 7000 instant bank discount or ₹ 8000 Exchange Bonus<br />'
            '• Incl. ₹ 2000 off with First Purchase Benefit<br />• Up to 24M Low Cost EMI"'
        )
        row_fold = {"model": "Z Fold8", "site": "Samsung.com", "pid": "SM-F971BZKD", "inStock": True, "listed": 179999}
        out_fold = offers.enrich(row_fold, html_fold)
        # No eligible bank is identified. Retain the offer without deducting it.
        self.assertEqual(out_fold["payable"], 179999)
        self.assertEqual(out_fold["eff"], 179999)
        self.assertEqual(out_fold["totalDisc"], 0)
        # Repeated instant bank clauses across specialMessage & unfoldDescription are deduplicated
        bank_offers = [o for o in out_fold["offers"] if o["kind"] == "instant_bank"]
        self.assertEqual(len(bank_offers), 1)
        # Issuer not specified in Samsung static HTML -> incomplete
        self.assertEqual(out_fold["offerStatus"], "incomplete")

        # Up to ₹ 7000 instant bank discount -> unverifiable ceiling, NOT deducted
        html_upto = '"modelCode":"SM-F971BZKD","specialMessage":"Up to ₹ 7000 instant bank discount"'
        out_upto = offers.enrich(row_fold, html_upto)
        self.assertEqual(out_upto["eff"], 179999)
        self.assertEqual(out_upto["totalDisc"], 0)
        self.assertEqual(out_upto["offerStatus"], "incomplete")

    def test_vijay_sales_strips_html_comments_and_enforces_caps_minspend_and_emi_exclusion(self):
        # Live Vijay Sales pattern: commented-out placeholder cards MUST be ignored
        commented_html = (
            '<div class="product__price--deals"><div class="product__price--deals-coupon"><span></span></div></div>'
            '<!-- <div class="deals__panels--panel-card">'
            '<h3>10% Upto Rs 1000 instant discount on Kotak Bank Credit Card with cart value above Rs 10000/-.</h3>'
            '</div>'
            '<div class="bankofferdetails__content--details"><ul>'
            '<li>10% Instant Discount upto Rs. 2,000/- on Credit Cards Full Swipe transactions</li>'
            '</ul></div> -->'
        )
        row = {"model": "S26 Ultra", "site": "Vijay Sales", "inStock": True, "listed": 146999}
        out_commented = offers.enrich(row, commented_html)
        self.assertEqual(out_commented["payable"], 146999)
        self.assertEqual(out_commented["eff"], 146999)
        self.assertEqual(out_commented["totalDisc"], 0)
        self.assertEqual(out_commented["offerStatus"], "incomplete")

        # Active (non-commented) cards: cap, minSpend, EMI exclusion
        active_html = (
            '<div class="deals__panels--panel-card">'
            '<h3>10% Upto Rs 2000 instant discount on HDFC Bank Credit Card Full Swipe with cart value above Rs 150000/-.</h3>'
            '</div>'
            '<div class="deals__panels--panel-card">'
            '<h3>10% Upto Rs 3000 instant discount on ICICI Bank Credit Card EMI with cart value above Rs 10000/-.</h3>'
            '</div>'
            '<div class="deals__panels--panel-card">'
            '<h3>5% Upto Rs 1500 instant discount on Kotak Bank Debit Card Full Swipe with cart value above Rs 10000/-.</h3>'
            '</div>'
        )
        out_active = offers.enrich(row, active_html)
        # HDFC minSpend 150000 > listed 146999 -> ineligible (below_min_spend)!
        # ICICI ₹3,000 -> EMI -> excluded!
        # Kotak Debit 5% up to ₹1,500 (minSpend 10000 <= 146999) -> min(7349, 1500) = ₹1,500!
        self.assertEqual(out_active["payable"], 145499)
        self.assertEqual(out_active["eff"], 145499)
        self.assertEqual(out_active["totalDisc"], 1500)
        self.assertEqual(out_active["offerStatus"], "verified")
        hdfc = next(o for o in out_active["offers"] if o["issuer"] == "HDFC Bank")
        self.assertFalse(hdfc["eligible"])
        self.assertEqual(hdfc["excludedReason"], "below_min_spend")
        self.assertEqual(hdfc["minSpend"], 150000)

    def test_croma_reliance_digital_and_jiomart_public_offers(self):
        # Croma with explicit bank offer + account-dependent NeuCoins + fee
        croma_html = (
            '<div class="pdp-offers">'
            '<div class="offer-card">Flat ₹5,000 Instant Discount on ICICI Bank Credit Card Non-EMI. Min txn ₹50,000. Valid till 31 Dec 2026.</div>'
            '<div class="offer-card">Save ₹500 using 500 NeuCoins on this order.</div>'
            '<div class="offer-card">No Cost EMI available up to 12 months.</div>'
            '</div>'
            '<div class="fee-row">+₹99 Handling Fee</div>'
        )
        row_croma = {"model": "S26 Ultra", "site": "Croma", "storage": "1 TB", "inStock": True, "listed": 189999}
        out_croma = offers.enrich(row_croma, croma_html)
        self.assertEqual(out_croma["fees"], 99)
        self.assertEqual(out_croma["payable"], 185098)  # 189999 - 5000 + 99; NeuCoins NOT assumed
        self.assertEqual(out_croma["eff"], 185098)
        self.assertEqual(out_croma["totalDisc"], 5000)
        self.assertEqual(len(out_croma["accountCredits"]), 1)
        self.assertEqual(out_croma["offerStatus"], "verified")

        # Reliance Digital with explicit Fynd bank offer vs empty dynamic shell
        rd_html = (
            '<div class="pdp-bank-offers">'
            '<li>10% Instant Discount up to ₹4,000 on HDFC Bank Credit Card Non-EMI. Minimum order ₹30,000.</li>'
            '</div>'
        )
        row_rd = {"model": "Z Fold8", "site": "Reliance Digital", "inStock": True, "listed": 179999}
        out_rd = offers.enrich(row_rd, rd_html)
        self.assertEqual(out_rd["payable"], 175999)
        self.assertEqual(out_rd["eff"], 175999)
        self.assertEqual(out_rd["totalDisc"], 4000)
        self.assertEqual(out_rd["offerStatus"], "verified")

        rd_empty = '{"promotion_offers":{},"coupons":{}}'
        out_rd_empty = offers.enrich(row_rd, rd_empty)
        self.assertEqual(out_rd_empty["eff"], 179999)
        self.assertEqual(out_rd_empty["offerStatus"], "incomplete")

        # JioMart live teaser-tag coupon JM10 (10% up to ₹200) + empty dynamic promotion_offers
        jm_html = (
            '"teaser-tag":"Apply JM10|Get 10% Upto Rs.200 off",'
            '"teaser-tag-todate":"2026-12-31",'
            '"promotion_offers":{},"coupons":{}'
        )
        row_jm = {"model": "S26 Ultra", "site": "JioMart", "inStock": True, "listed": 146999}
        out_jm = offers.enrich(row_jm, jm_html)
        self.assertEqual(out_jm["payable"], 146799)
        self.assertEqual(out_jm["eff"], 146799)
        self.assertEqual(out_jm["totalDisc"], 200)
        # Dynamic bank offers are empty in static HTML -> incomplete
        self.assertEqual(out_jm["offerStatus"], "incomplete")
        jm_coupon = next(o for o in out_jm["offers"] if o["kind"] == "coupon")
        self.assertEqual(jm_coupon["cap"], 200)
        self.assertEqual(jm_coupon["validity"], "2026-12-31")

    def test_strict_threshold_boundaries_with_fees_and_offers(self):
        # S26 Ultra strict < 1,20,000; Z Fold8 strict < 1,45,000
        # Listed 124900 - 5000 instant + 100 fee = 120000 (NOT strictly below 120000!)
        html_edge = (
            '<div class="pdp-offers">Flat ₹5,000 Instant Discount on Axis Bank Credit Card Non-EMI.</div>'
            '<div>+₹100 Platform Fee</div>'
        )
        s26_at = offers.enrich({"model": "S26 Ultra", "site": "Croma", "inStock": True, "listed": 124900}, html_edge)
        self.assertEqual(s26_at["eff"], 120000)
        self.assertFalse(offers.meets_threshold("S26 Ultra", s26_at["eff"]))

        s26_below = offers.enrich({"model": "S26 Ultra", "site": "Croma", "inStock": True, "listed": 124899}, html_edge)
        self.assertEqual(s26_below["eff"], 119999)
        self.assertTrue(offers.meets_threshold("S26 Ultra", s26_below["eff"]))

        fold_at = offers.enrich({"model": "Z Fold8", "site": "Reliance Digital", "inStock": True, "listed": 149900}, html_edge)
        self.assertEqual(fold_at["eff"], 145000)
        self.assertFalse(offers.meets_threshold("Z Fold8", fold_at["eff"]))

        fold_below = offers.enrich({"model": "Z Fold8", "site": "Reliance Digital", "inStock": True, "listed": 149899}, html_edge)
        self.assertEqual(fold_below["eff"], 144999)
        self.assertTrue(offers.meets_threshold("Z Fold8", fold_below["eff"]))


if __name__ == "__main__":
    unittest.main()
