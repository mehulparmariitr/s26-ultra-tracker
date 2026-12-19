import json
import pathlib
import unittest
import contextlib
import io
from unittest.mock import patch

import tracker


class TestDirectTrackerRules(unittest.TestCase):
    def test_jiomart_teaser_stays_with_exact_catalogue_item(self):
        attrs = {'teaser-tag':'Apply JM10|Get 10% Upto Rs.200 off', 'teaser-tag-todate':'2026-12-31'}
        item = dict(uid=123, name='Galaxy S26 Ultra 256 GB, White', sellable=True,
                    price={'effective':{'min':129999}}, slug='white', attributes=attrs)
        data = {'items':[item, dict(item, uid=124, attributes={})]}
        a, b = tracker.parse_fynd_catalog(data, 'S26 Ultra', 'JioMart', 'https://www.jiomart.com/product/')
        self.assertEqual(a['catalogueTeaser'], dict(attrs, uid='123'))
        self.assertNotIn('catalogueTeaser', b)
        self.assertNotIn('catalogueTeaser', tracker.parse_fynd_catalog(
            data, 'S26 Ultra', 'Reliance Digital', 'https://www.reliancedigital.in/product/')[0])

    def test_jiomart_denial_stops_remaining_size_requests(self):
        with patch.object(tracker, 'cffi_requests') as client, contextlib.redirect_stdout(io.StringIO()) as log:
            get = client.Session.return_value.get
            get.return_value.status_code = 403
            self.assertEqual(tracker.check_jiomart_queries(list(tracker.size_queries(tracker.JIOMART_QUERIES[:1]))), [])
            self.assertEqual(get.call_count, 2)  # homepage and one catalogue request
            self.assertIn('JioMart: http=403', log.getvalue())

    def test_cloud_coverage_distinguishes_absent_and_incomplete(self):
        with contextlib.redirect_stdout(io.StringIO()) as log:
            tracker.report_coverage([self.packaging_row(), dict(self.packaging_row(), site='Amazon.in', inStock=False)])
        self.assertIn('JioMart: no listings', log.getvalue())
        self.assertNotIn('Amazon.in: no listings', log.getvalue())
        self.assertIn('Flipkart: in stock=1, offers verified=0, packaging estimates=1', log.getvalue())

    def test_dry_run_reports_fee_checks_without_writes(self):
        row = self.packaging_row()
        rows = [row, dict(row, unknownFees=[]), self.packaging_row(eff=120000)]
        with patch.object(tracker.sys, 'argv', ['tracker.py']), \
                patch.dict(tracker.os.environ, {'DRY_RUN':'true'}, clear=True), \
                patch.object(tracker, 'collect_all_rows', return_value=rows), \
                patch.object(tracker, 'save_state') as save, patch.object(tracker, 'send_ntfy') as push, \
                patch.object(tracker, 'send_gmail') as mail, contextlib.redirect_stdout(io.StringIO()) as log:
            tracker.main()
        self.assertIn('below target before dedup: known fees=1, check fees=1', log.getvalue())
        for call in (save, push, mail):
            call.assert_not_called()

    def packaging_row(self, model='S26 Ultra', eff=119799):
        return dict(tracker.DIRECT_ITEMS[0], model=model, key='Flipkart:xyz', storage='256GB',
                    listed=eff+3701, payable=eff+4000, cashback=4000, eff=eff, inStock=True,
                    offers=[], offerStatus='incomplete', unknownFees=['Secured Packaging Fee'])

    def test_packaging_estimate_is_distinct_and_strict(self):
        for model, limit in tracker.THRESHOLDS.items():
            row = self.packaging_row(model, limit-1)
            hit, = tracker.select_hits([row], {}, 10000, True)
            sent = {hit['sig']+'|push':9900, hit['sig']+'|email':9900}
            self.assertFalse(tracker.select_hits([row], sent, 10000, True))
            known, = tracker.select_hits([dict(row, unknownFees=[])], sent, 10000, True)
            self.assertNotEqual(hit['sig'], known['sig'])
            self.assertIn('Rs. 0', tracker.format_alert([hit], 'now')[1])
            for change in (dict(eff=limit), dict(eff=limit+1), dict(eff=0), dict(inStock=False),
                           dict(unknownFees=['Secured Packaging Fee', 'Other Fee']), dict(site='Croma')):
                self.assertFalse(tracker.select_hits([dict(row, **change)], {}, 10000, True))

    def test_packaging_estimate_preserves_payment_conditions(self):
        row = self.packaging_row()
        row['paymentOptions'] = [dict(label='Flipkart Axis Credit Card', fees=299, instantDisc=9000)]
        row['listed'] += 9000
        _, body = tracker.format_alert([row], 'now')
        for text in ('Flipkart Axis Credit Card', 'fees Rs. 299', 'instant Rs. 9,000', '1,32,500'):
            self.assertIn(text, body)

    def test_packaging_estimate_delivery_and_json(self):
        row = self.packaging_row()
        for mode in ('--local', '--json', 'cloud'):
            out = io.StringIO()
            with patch.object(tracker.sys, 'argv', ['tracker.py', mode]), \
                    patch.dict(tracker.os.environ, {'GMAIL_APP_PASSWORD':'fixture'}, clear=True), \
                    patch.object(tracker, 'collect_all_rows', return_value=[row]), \
                    patch.object(tracker, 'load_state', return_value={}), patch.object(tracker, 'save_state'), \
                    patch.object(tracker, 'send_ntfy') as push, patch.object(tracker, 'send_gmail') as mail, \
                    contextlib.redirect_stdout(out):
                tracker.main()
            if mode == 'cloud':
                title, body = push.call_args.args
                mail.assert_called_once_with(title, body)
            else:
                push.assert_not_called()
                mail.assert_not_called()
                data = json.loads(out.getvalue())
                if mode == '--json':
                    self.assertEqual(data['hits'], [])
                    self.assertEqual(data['estimates'], [row])
                    continue
                title, body = data['title'], data['body']
                self.assertEqual(len(data['signatures']), body.count('\n- '))
            self.assertIn('Check fees', title)
            for text in ('estimate', 'Secured Packaging Fee', 'Rs. 200', '1,23,799', 'cashback Rs. 4,000'):
                self.assertIn(text, body)
            self.assertNotIn('Direct Deal', body)

    def test_flipkart_exact_product_links_and_identity(self):
        for it in tracker.DIRECT_ITEMS:
            if it['site']=='Flipkart' and it['color']!='Silver Shadow':
                self.assertIn('-256-gb/p/itm', it['url'])
                self.assertTrue(it['url'].endswith('?pid='+it['pid']))
        self.assertIsNone(tracker.direct_result(tracker.DIRECT_ITEMS[0],
            dict(selectedSku='', storage='256GB', listed=110000, inStock=True), ''))

    def test_unknown_mandatory_fee_suppresses_alert(self):
        row=dict(key='Flipkart:xyz',model='S26 Ultra',listed=123500,eff=119799,inStock=True,unknownFees=['Packaging'])
        self.assertFalse(tracker.select_hits([row],{},10000,True))
    def test_selected_samsung_india_suffix(self):
        r = dict(site='Samsung.com',pid='SM-F971BZKD')
        self.assertTrue(tracker.same_product(r,'"presetModel": "SM-F971BZKDINS"'))
        self.assertFalse(tracker.same_product(r,'"presetModel":"SM-F971BZKG"'))

    def test_transient_catalogue_retry(self):
        with patch.object(tracker.time,'sleep'):
            get = unittest.mock.Mock(side_effect=[unittest.mock.Mock(status_code=429,headers={}),unittest.mock.Mock(status_code=200)])
            self.assertEqual(tracker.retry_get(get,'test').status_code,200)
    def test_missing_variants_are_visible_without_using_old_prices(self):
        old = [{'key':'Croma:1', 'model':'S26 Ultra','storage':'512GB','color':'Black','listed':110000}]
        index, missing = tracker.coverage_index({},old)
        self.assertFalse(missing)
        self.assertNotIn('listed',str(index))
        again, missing = tracker.coverage_index(index,[])
        self.assertEqual(again,index)
        self.assertEqual(missing,['Croma:1'])
    def test_local_lists_no_price_for_unverified_stock(self):
        for site in ('JioMart','Reliance Digital'):
            data={'items':[dict(name='Samsung Galaxy S26 Ultra 1TB, Violet',uid='123',slug='violet',
                                price={'effective':{'min':119999}},sellable='false')]}
            row, = tracker.parse_fynd_catalog(data,'S26 Ultra',site,'https://www.jiomart.com/product/',True)
            self.assertFalse(row['inStock'])

    def test_only_retailer_urls_can_enter_output(self):
        row = dict(tracker.DIRECT_ITEMS[0],url='https://example.org/item')
        self.assertFalse(tracker.retailer_url(row))
        self.assertTrue(all(tracker.retailer_url(i) for i in tracker.DIRECT_ITEMS))
    def test_cloud_channel_failures_are_independent(self):
        row = dict(model='Z Fold8',site='Samsung.com',key='Samsung.com:abc',storage='1TB',pid='abc',
                   listed=144999,eff=144999,offers=[],offerStatus='unverified',inStock=True,color='Cream',url='https://www.samsung.com/')
        with patch.object(tracker.sys,'argv',['tracker.py']), patch.dict(tracker.os.environ,{'GMAIL_APP_PASSWORD':'fixture'},clear=True), \
                patch.object(tracker,'collect_all_rows',return_value=[row]),patch.object(tracker,'load_state',return_value={}), \
                patch.object(tracker,'send_ntfy',return_value=False),patch.object(tracker,'send_gmail',return_value=True), \
                patch.object(tracker,'save_state') as save,contextlib.redirect_stdout(io.StringIO()):
            tracker.main()
        self.assertEqual(list(save.call_args.args[0]['buyZoneLastSent']),['Samsung.com:abc|144999|144999|email'])

    def test_local_listing_cache_is_separate(self):
        with patch.dict(tracker.os.environ,{'LOCAL_LISTINGS':'fixture.json'}), patch.object(tracker,'load_state',return_value={}), \
                patch('builtins.open',unittest.mock.mock_open(read_data='[]')) as handle:
            self.assertEqual(tracker.local_listings(), [])
            self.assertEqual(handle.call_args.args[0], 'fixture.json')
    def test_retain_direct_variants_without_prices(self):
        item = dict(tracker.DIRECT_ITEMS[0], storage='512GB', eff=110000, inStock=True)
        saved = tracker.remember_listings([], [item])
        self.assertEqual(saved[0]['storage'], '512GB')
        self.assertNotIn('eff', saved[0])
        self.assertNotIn('inStock', saved[0])
        self.assertEqual(saved, tracker.remember_listings(saved, []))
        self.assertFalse(tracker.remember_listings([], [dict(item,url='https://example.com/phone')]))

    def test_amazon_redirect(self):
        page = '<span id="productTitle">Galaxy Z Fold8 512GB</span><input id="ASIN" value="B012345678">'
        result = tracker.parse_amazon_html(page, 'Z Fold8', True)
        self.assertEqual(result.get('selectedSku'), 'B012345678')
    def test_local_run_never_sends_or_persists_and_reports_gaps(self):
        row = dict(site='Flipkart', model='S26 Ultra', key='Flipkart:abc', pid='abc', storage='512GB',
                   color='White', listed=123999, payable=123999, cashback=4000, eff=119999,
                   offerStatus='verified', inStock=True, url='https://www.flipkart.com/')
        out = io.StringIO()
        with patch.object(tracker.sys, 'argv', ['tracker.py','--local']), patch.object(tracker,'collect_all_rows',return_value=[row]), \
                patch.object(tracker,'send_ntfy') as push, patch.object(tracker,'send_gmail') as mail, \
                patch.object(tracker,'save_state') as save, contextlib.redirect_stdout(out):
            tracker.main()
        for fn in (push, mail, save):
            fn.assert_not_called()
        result = json.loads(out.getvalue())
        self.assertEqual(result['lowest']['S26 Ultra'], ['Flipkart', 'White', '512GB', 119999])
        self.assertIn('512GB', result['body'])
        self.assertEqual(result['signatures'], ['Flipkart:abc|123999|119999'])
        self.assertIn('cashback Rs. 4,000', result['body'])
        self.assertIn('Amazon.in',result.get('missingSites',[]))
        self.assertEqual(result['coverage']['Flipkart:S26 Ultra:512GB'], 1)

    def test_no_false_positive_on_conflicting_flipkart_stock(self):
        product = {'@type':'Product','name':'Samsung Galaxy S26 Ultra 1TB',
                   'offers':{'price':110000,'availability':'https://schema.org/OutOfStock'}}
        page = '<script type="application/ld+json">'+json.dumps(product)+'</script>"text":"Buy now"'
        self.assertFalse(tracker.parse_flipkart_html(page,'S26 Ultra',True)['inStock'])

    def test_unknown_prices_do_not_use_recommendations(self):
        product = {'@type':'Product','name':'Samsung Galaxy S26 Ultra 512GB'}
        page = '<script type="application/ld+json">'+json.dumps(product)+'</script>"text":"Buy now" "text":"₹99,999"'
        self.assertFalse(tracker.parse_flipkart_html(page,'S26 Ultra',True)['ok'])

    def test_storage_and_variant(self):
        for size in ('256GB', '512GB', '1TB'):
            name = 'Galaxy S26 Ultra 12GB RAM ' + size
            self.assertEqual(tracker.storage_of(name), size)
            self.assertTrue(tracker.matches_variant('S26 Ultra', name))
        for bad in ('S26 Ultra 256GB / 512GB', 'S26 Ultra case 1TB', 'S26 Ultra demo 512GB'):
            self.assertFalse(tracker.matches_variant('S26 Ultra', bad))

    def test_partial_delivery_retries_only_missing_channel(self):
        row = dict(model='S26 Ultra', inStock=True, key='store:sku', listed=117999, eff=117999)
        hit, = tracker.select_hits([row], {'store:sku|117999|117999|push': 9900}, 10000, True)
        self.assertFalse(hit['needPush'])
        self.assertTrue(hit['needEmail'])

    def test_variant_catalogue(self):
        p = {'code':'123','name':'Galaxy S26 Ultra 1 TB (Black)', 'price':{'value':185999},'stockFlag':True}
        rows = tracker.parse_croma_search({'products':[p]},'S26 Ultra', all_sizes=True)
        self.assertEqual(rows[0]['storage'], '1TB')

    def test_unpriced_samsung_remains_visible(self):
        data = {'@type':'ProductGroup','hasVariant':[{'sku':'SM-S948BZVQ','name':'Galaxy S26 Ultra 1 TB｜16 GB Violet'}]}
        rows = tracker.parse_samsung_html('<script type="application/ld+json">'+json.dumps(data)+'</script>',
                                          'S26 Ultra','SM-S948','https://www.samsung.com/in/',True)
        self.assertEqual(len(rows), 1)
        self.assertFalse(rows[0]['inStock'])
        self.assertEqual(rows[0]['listed'], 0)

    def test_catalogue_page_requires_matching_product(self):
        row = dict(site='Croma', pid='123', storage='1TB', model='S26 Ultra')
        self.assertTrue(tracker.same_product(row, '<title>Samsung S26 Ultra 1 TB</title>123'))
        self.assertFalse(tracker.same_product(row, '<title>Samsung S26 Ultra 256GB</title>123'))
        self.assertFalse(tracker.same_product(row, '<title>Samsung S26 Ultra 1TB</title>456'))

    def test_no_buyhatke_references_in_tracker(self):
        src = pathlib.Path(tracker.__file__).read_text(encoding="utf-8")
        self.assertNotIn("buyhatke", src.lower())
        self.assertNotIn("bitbns", src.lower())

    def test_strict_thresholds_both_models(self):
        self.assertTrue(tracker.meets_threshold("S26 Ultra", 119999))
        self.assertFalse(tracker.meets_threshold("S26 Ultra", 120000))
        self.assertFalse(tracker.meets_threshold("S26 Ultra", 120001))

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

    def test_croma_parser_filters_256gb_standard_models_stock_and_pincode_price(self):
        payload_s26 = {
            "products": [
                {
                    "code": "321494",
                    "name": "SAMSUNG Galaxy S26 Ultra 5G (12GB RAM, 256GB, Black)",
                    "price": {"value": 139999.0},
                    "pincodePrice": {"value": 139999.0},
                    "url": "/samsung-galaxy-s26-ultra-5g-12gb-ram-256gb-black-/p/321494",
                    "stockFlag": ["SA-A182"],
                    "demoFlag": False,
                    "approvalStatus": "approved",
                },
                {
                    "code": "321499",
                    "name": "SAMSUNG Galaxy S26 Ultra 5G (12GB RAM, 512GB, Black)",
                    "price": {"value": 159999.0},
                    "url": "/samsung-galaxy-s26-ultra-5g-512gb/p/321499",
                    "stockFlag": ["SA-A182"],
                    "demoFlag": False,
                },
                {
                    "code": "321495",
                    "name": "SAMSUNG Galaxy S26 Ultra 5G (12GB RAM, 256GB, White)",
                    "price": {"value": 105000.0},
                    "url": "/samsung-galaxy-s26-ultra-5g-256gb-white/p/321495",
                    "stockFlag": [],
                    "demoFlag": False,
                },
                {
                    "code": "321496",
                    "name": "SAMSUNG Galaxy S26 Ultra 5G (12GB RAM, 256GB, Sky Blue)",
                    "price": {"value": 99000.0},
                    "url": "/demo/p/321496",
                    "stockFlag": ["SA-A182"],
                    "demoFlag": True,
                },
            ]
        }
        rows = tracker.parse_croma_search(payload_s26, "S26 Ultra")
        self.assertEqual(len(rows), 2)
        black = next(r for r in rows if r["pid"] == "321494")
        white = next(r for r in rows if r["pid"] == "321495")
        self.assertTrue(black["inStock"])
        self.assertEqual(black["color"], "Black")
        self.assertEqual(black["eff"], 139999)
        self.assertEqual(black["url"], "https://www.croma.com/samsung-galaxy-s26-ultra-5g-12gb-ram-256gb-black-/p/321494")
        self.assertFalse(white["inStock"])

        payload_fold = {
            "products": [
                {
                    "code": "325177",
                    "name": "SAMSUNG Galaxy Z Fold8 5G (12GB RAM, 256GB, Graphite)",
                    "price": {"value": 179999.0},
                    "url": "/samsung-galaxy-z-fold8-5g-12gb-ram-256gb-graphite-/p/325177",
                    "stockFlag": ["SA-A182"],
                    "demoFlag": False,
                },
                {
                    "code": "325150",
                    "name": "SAMSUNG Galaxy Z Fold8 Ultra 5G (12GB RAM, 256GB, White)",
                    "price": {"value": 199999.0},
                    "url": "/samsung-galaxy-z-fold8-ultra/p/325150",
                    "stockFlag": ["SA-A182"],
                    "demoFlag": False,
                },
            ]
        }
        fold_rows = tracker.parse_croma_search(payload_fold, "Z Fold8")
        self.assertEqual(len(fold_rows), 1)
        self.assertEqual(fold_rows[0]["color"], "Graphite")
        self.assertEqual(fold_rows[0]["eff"], 179999)

    def test_fynd_catalog_parser_works_for_reliance_digital_and_jiomart(self):
        payload = {
            "items": [
                {
                    "uid": 10321901,
                    "name": "Samsung Galaxy Z Fold8 5G 256 GB, 12 GB RAM, Graphite, Mobile Phone",
                    "sellable": True,
                    "slug": "samsung-galaxy-z-fold8-5g-256-gb-12-gb-ram-graphite-mobile-phone-mrxfuy-10321901",
                    "price": {"effective": {"min": 179999, "max": 179999}, "marked": {"min": 204999}},
                },
                {
                    "uid": 10321813,
                    "name": "Samsung Galaxy Z Fold 8 Ultra 5G 256 GB, 12 GB RAM, Violet Shadow, Mobile Phone",
                    "sellable": True,
                    "slug": "fold-8-ultra",
                    "price": {"effective": {"min": 199999, "max": 199999}},
                },
                {
                    "uid": 10321902,
                    "name": "Samsung Galaxy Z Fold8 5G 256 GB, 12 GB RAM, Cream, Mobile Phone",
                    "sellable": False,
                    "slug": "fold-8-cream-oos",
                    "price": {"effective": {"min": 140000, "max": 140000}},
                },
            ]
        }
        rd_rows = tracker.parse_fynd_catalog(payload, "Z Fold8", "Reliance Digital", "https://www.reliancedigital.in/product/")
        self.assertEqual(len(rd_rows), 2)
        g = next(r for r in rd_rows if r["pid"] == "10321901")
        c = next(r for r in rd_rows if r["pid"] == "10321902")
        self.assertTrue(g["inStock"])
        self.assertEqual(g["color"], "Graphite")
        self.assertEqual(g["eff"], 179999)
        self.assertEqual(g["url"], "https://www.reliancedigital.in/product/samsung-galaxy-z-fold8-5g-256-gb-12-gb-ram-graphite-mobile-phone-mrxfuy-10321901")
        self.assertFalse(c["inStock"])

        jm_payload = {
            "items": [
                {
                    "uid": 73992501,
                    "name": "Samsung Galaxy S26 Ultra 5G 256 GB, 12 GB RAM with Built-in Privacy Display, Black, Mobile Phone",
                    "sellable": True,
                    "slug": "s26u-black-73992501",
                    "price": {"effective": {"min": 154999, "max": 154999}},
                }
            ]
        }
        jm_rows = tracker.parse_fynd_catalog(jm_payload, "S26 Ultra", "JioMart", "https://www.jiomart.com/product/")
        self.assertEqual(len(jm_rows), 1)
        self.assertEqual(jm_rows[0]["site"], "JioMart")
        self.assertEqual(jm_rows[0]["color"], "Black")
        self.assertEqual(jm_rows[0]["eff"], 154999)

    def test_pick_test_rows_returns_cheapest_in_stock_row_for_each_site(self):
        rows = [
            {"site": "Flipkart", "inStock": True, "eff": 135999, "model": "S26 Ultra"},
            {"site": "Flipkart", "inStock": True, "eff": 120999, "model": "S26 Ultra"},
            {"site": "Flipkart", "inStock": False, "eff": 100000, "model": "S26 Ultra"},
            {"site": "Croma", "inStock": True, "eff": 139999, "model": "S26 Ultra"},
            {"site": "Amazon.in", "inStock": False, "eff": 0, "model": "S26 Ultra"},
        ]
        picked = tracker.pick_test_rows(rows)
        self.assertEqual([r["site"] for r in picked], ["Croma", "Flipkart"])
        self.assertEqual(next(r for r in picked if r["site"] == "Flipkart")["eff"], 120999)

    def test_missing_test_sites_reports_required_retailers_without_in_stock_rows(self):
        rows = [
            {"site": "Flipkart", "inStock": True},
            {"site": "Croma", "inStock": False},
            {"site": "Vijay Sales", "inStock": True},
        ]
        missing = tracker.missing_test_sites(rows)
        self.assertIn("Croma", missing)
        self.assertIn("Samsung.com", missing)
        self.assertNotIn("Flipkart", missing)
        self.assertNotIn("Vijay Sales", missing)
        self.assertNotIn("JioMart", missing)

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
