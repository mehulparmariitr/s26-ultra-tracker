import contextlib
import io
import json
import unittest
from pathlib import Path
from unittest.mock import patch

import tracker as t
import offers


class TestObservations(unittest.TestCase):
    def setUp(self):
        self.now = 1797689264
        self.amazon = dict(next(it for it in t.DIRECT_ITEMS if it['pid']=='B0GL8G49LV'),
                           storage='256GB', selectedSku='B0GL8G49LV', inStock=True, listed=119999,
                           key='Amazon.in:B0GL8G49LV', fees=0, eff=119999, seller='private', offers=[])
        self.jio = dict(site='JioMart', model='Z Fold8', color='Cream', storage='256GB',
                        key='JioMart:135672494', pid='135672494', inStock=True, listed=145100,
                        url='https://www.jiomart.com/product/samsung-galaxy-z-fold8-5g-256-gb-12-gb-ram-cream-mobile-phone-mrxfux-135672494',
                        catalogueTeaser={'uid':'135672494', 'teaser-tag':'Apply JM10|Get 10% Upto Rs.200 off',
                                         'teaser-tag-todate':'2026-12-31'}, eff=144900, totalDisc=200, offerStatus='incomplete')
        date = patch('offers._today', return_value=t.datetime.date(2026,12,19))
        date.start()
        self.addCleanup(date.stop)
        self.jio = offers.enrich(self.jio, '')
        # Keep variant validation, but never inherit prior deliveries from a live scan.
        index = {r['key']: [r['model'], r['storage'], r['color']] for r in (self.amazon, self.jio)}
        state = patch.object(t, 'load_state', return_value={'index': index})
        state.start()
        self.addCleanup(state.stop)

    def run_cloud(self, snapshot, direct=(), mode='--json', dry=True):
        with patch.object(t.sys, 'argv', ['tracker.py', mode]), \
             patch.dict(t.os.environ, {'TRACKER_OBSERVATIONS': snapshot, 'DRY_RUN':str(dry)}, clear=True), \
             patch.object(t.time, 'time', return_value=self.now), \
             patch.object(t, 'collect_all_rows', return_value=list(direct)), \
             patch.object(t, 'send_ntfy') as push, patch.object(t, 'send_gmail') as mail, \
             patch.object(t, 'save_state') as save, contextlib.redirect_stdout(io.StringIO()) as out:
            t.main()
        if dry:
            for call in (push, mail, save):
                call.assert_not_called()
        return (json.loads(out.getvalue()) if mode.startswith('--') else out.getvalue()), push

    def snapshot(self, *rows):
        from observations import encode
        return encode(rows or [self.amazon, self.jio], self.now - 60)

    def test_cloud_fills_missing_exact_variants_only(self):
        raw = json.dumps({'version':1, 'checked':self.now-60, 'rows':[self.amazon]})
        data, _ = self.run_cloud(raw)
        self.assertEqual(data['counts']['Amazon.in'], 1)
        direct = t.apply_offers(dict(self.amazon, inStock=False, listed=0), '')
        data, _ = self.run_cloud(self.snapshot(), [direct])
        self.assertEqual(data['counts']['Amazon.in'], 1)
        self.assertEqual(data['counts']['AmazonInStock'], 0)
        self.assertEqual([r['pid'] for r in data['hits']], ['135672494'])
        self.assertEqual(data['hits'][0]['eff'], 144900)

    def test_expired_future_broken_and_duplicate_data_do_not_alert(self):
        payload = json.loads(self.snapshot(self.amazon))
        for raw in ['{', 'null', '[]', 'x'*50000, json.dumps(dict(payload, rows=[None])),
                    json.dumps(dict(payload, version=True)),
                    json.dumps(dict(payload, rows=[dict(self.amazon, unknownFees=['charge']), self.amazon])),
                    json.dumps(dict(payload, rows=payload['rows']*2)),
                    *(json.dumps(dict(payload, checked=x)) for x in [self.now-901, self.now+1, True, '0'])]:
            with self.subTest(raw=raw[:35]):
                self.assertEqual(self.run_cloud(raw)[0]['parsedCount'], 0)

    def test_rejects_wrong_product_and_ambiguous_stock(self):
        for seed, edits in [(self.amazon, [dict(selectedSku='B0GL8FNY5G'), dict(pid='B0GL8FNY5G'),
                                           dict(storage='1TB'), dict(color='Black'), dict(model='Z Fold8'),
                                           dict(listed=0),dict(listed=1),dict(inStock='false'),dict(fees=-1)]),
                            (self.jio, [dict(url=self.jio['url']+'1'), dict(storage='512GB'), dict(color='Black'),
                                        dict(url='https://www.jiomart.com/product/case-135672494')])]:
            payload = json.loads(self.snapshot(seed))
            for edit in edits:
                with self.subTest(edit=edit):
                    raw = json.dumps(dict(payload, rows=[dict(payload['rows'][0], **edit)]))
                    self.assertEqual(self.run_cloud(raw)[0]['parsedCount'], 0)

    def test_limit_fees_and_stock(self):
        for seed in (dict(self.amazon, fees=1), dict(self.amazon, inStock=False, listed=0),
                     dict(self.amazon, unknownFees=['charge']), dict(self.jio, offerStatus='blocked'),
                     dict(self.jio, catalogueTeaser=dict(self.jio['catalogueTeaser'], uid='123')),
                     dict(self.jio, catalogueTeaser=dict(self.jio['catalogueTeaser'], **{'teaser-tag-todate':'2026-01-01'}))):
            self.assertFalse(self.run_cloud(self.snapshot(seed))[0]['hits'])

    def test_match_specific_coupon_not_bank_saving_and_price_fees_once(self):
        bank = {'eligible':True, 'kind':'instant_bank','issuer':'HDFC Bank','amount':200}
        expired = dict(self.jio['offers'][0], eligible=False, validity='2026-01-01')
        row = dict(self.jio, offers=[bank, expired])
        self.assertFalse(self.run_cloud(self.snapshot(row))[0]['hits'])
        valid = offers.enrich(self.jio,'+₹99 Handling Fee')
        result = self.run_cloud(self.snapshot(valid))[0]['hits'][0]
        self.assertEqual(result['eff'],144999)
        self.assertEqual(result['paymentOptions'][0]['net'],144999)
        self.assertEqual(result['paymentOptions'][0]['fees'],99)

    def test_fee_breakdown_and_unavailable(self):
        result = self.run_cloud(self.snapshot(dict(self.amazon, listed=118000, fees=1200)))[0]['hits'][0]
        self.assertEqual(result['paymentOptions'][0]['payable'],119200)
        self.assertEqual(result['offerDesc'],'+Rs. 1,200 fees')
        raw = self.snapshot(dict(self.amazon, listed=0, inStock=False, fees=500))
        from observations import supplement
        row, = supplement(raw, [], self.now,t.load_state()['index'],t.PRICE_BOUNDS)
        self.assertEqual((row['payable'],row['eff'],row['fees']),(0,0,0))

    def test_reject_unsupported_models_in_slug(self):
        for term in ['ultra','refurbished','case-cover','512-gb']:
            url = self.jio['url'].replace('12-gb-ram',term)
            self.assertFalse(self.run_cloud(self.snapshot(dict(self.jio,url=url)))[0]['hits'])
        url = self.jio['url'].replace('z-fold8-5g-256-gb','z-fold-8-1024-gb')
        with patch.object(t, 'load_state', return_value={}):
            self.assertTrue(self.run_cloud(self.snapshot(dict(self.jio,url=url,storage='1TB')))[0]['hits'])

    def test_uses_seed_when_index_missing(self):
        with patch.object(t, 'load_state',return_value={}):
            self.assertEqual(self.run_cloud(self.snapshot(self.amazon))[0]['counts']['Amazon.in'],1)

    def test_empty_scan_preserves_previous_observations(self):
        import publish_observations as pub
        with patch.object(t,'collect_all_rows',return_value=[]), patch.object(pub,'publish') as write:
            with self.assertRaises(RuntimeError):
                pub.scan('owner/phones')
            write.assert_not_called()
        self.assertTrue(Path(t.STATE_FILE).is_absolute())

    def test_private_fields_excluded_and_local_never_reimports(self):
        raw = self.snapshot(dict(self.amazon, html='raw-html', cookie='sensitive', eff=20000),
                            dict(self.amazon, site='Flipkart'))
        for value in ('private','raw-html','sensitive','20000','Flipkart'):
            self.assertNotIn(value,raw)
        data, _ = self.run_cloud(raw, mode='--local')
        self.assertEqual(data['parsed'],0)
        data, _ = self.run_cloud(raw)
        self.assertEqual(data['hits'][0]['eff'],119999)

    def test_source_time_dedup_and_dry_run(self):
        raw = self.snapshot()
        log, _ = self.run_cloud(raw, mode='cloud')
        self.assertIn('direct_parsed=0', log)
        self.assertIn('Amazon.in: direct=0, local=1',log)
        self.assertIn('JioMart: direct=0, local=1',log)
        self.assertIn('known fees=2',log)
        _, push = self.run_cloud(raw, mode='cloud', dry=False)
        self.assertEqual(push.call_count, 2)
        for call in push.call_args_list:
            self.assertIn('local scan', call.args[1])
            self.assertIn('IST', call.args[1])
        selling, = [call for call in push.call_args_list if 'Selling price' in call.args[0]]
        self.assertIn('Amazon.in', selling.args[1])
        self.assertNotIn('Z Fold8', selling.args[1])
        rows = self.run_cloud(raw)[0]['hits']
        hits = t.select_hits(rows, {}, self.now, True)
        sent = {r['sig']+'|push':self.now for r in hits}
        self.assertFalse(t.select_hits(rows, sent, self.now+60, False))
        self.assertFalse(t.select_hits(rows, {}, self.now+901, True))

    def test_recheck_age_before_each_channel_and_keep_direct_hits(self):
        raw = self.snapshot(self.amazon)
        direct = dict(t.DIRECT_ITEMS[0], key='Flipkart:price', storage='256GB', listed=119800,
                      eff=119800, inStock=True, offers=[], offerStatus='verified')
        with patch.object(t.sys,'argv',['tracker.py']), patch.dict(t.os.environ,
             {'TRACKER_OBSERVATIONS':raw, 'GMAIL_APP_PASSWORD':'fixture'},clear=True), \
             patch.object(t, 'collect_all_rows',return_value=[direct]), \
             patch.object(t.time,'time',return_value=self.now) as clock, \
             patch.object(t, 'send_ntfy') as push, patch.object(t, 'send_gmail') as mail, \
             patch.object(t, 'save_state'), contextlib.redirect_stdout(io.StringIO()):
            def advance(*args, **kwargs):
                clock.return_value += 900
                return True
            push.side_effect = advance
            t.main()
        self.assertEqual(push.call_count, 2)
        self.assertIn('Amazon.in',push.call_args_list[0].args[1])
        self.assertNotIn('Amazon.in',push.call_args_list[1].args[1])
        self.assertIn('Flipkart',mail.call_args.args[1])
        self.assertNotIn('Amazon.in',mail.call_args.args[1])

    def test_only_requested_retailers_are_scanned(self):
        saved = dict(t.DIRECT_ITEMS[0], pid='MOBHKGAPBMXRGGXZ', storage='512GB')
        with patch.object(t, 'local_listings', return_value=[saved]), \
             patch.object(t, 'check_amazon_items', side_effect=lambda items:[]) as amazon, \
             patch.object(t, 'check_jiomart_queries', return_value=[]) as jio, \
             patch.object(t, 'check_direct_item', return_value=None) as other, patch.object(t, 'check_samsung_page') as samsung, \
             patch.object(t, 'check_croma_queries') as croma, patch.object(t, 'check_reliance_queries') as reliance, \
             patch('discovery.discover') as discovery, contextlib.redirect_stdout(io.StringIO()):
            t.collect_all_rows(supplement_only=True)
        for call in (discovery, samsung, croma, reliance):
            call.assert_not_called()
        self.assertTrue(amazon.called and jio.called)
        items = [call.args[0] for call in other.call_args_list]
        self.assertEqual({it['site'] for it in items}, {'Flipkart'})
        self.assertEqual({it['model'] for it in items}, {'S26 Ultra', 'Z Fold8'})
        self.assertIn(saved['pid'], {it['pid'] for it in items})

    def flipkart(self, seed=0, listed=120999):
        item = t.DIRECT_ITEMS[seed]
        pill = dict(offerTitle='Flipkart Axis', discountedPriceText='₹4,000 off',
                    offerSubTitleRC={'value':{'contentList':[{'contentValue':'Credit Card • Cashback'}]}})
        grid = {'offerType':'PBO', 'bankOfferGrid':[{'value':pill}]}
        widget = {'type':'ATLAS_NEP_V2', 'data':{'offers':[{'value':{'offerSummariesRC':[{'value':grid}]}}]}}
        row = dict(item, key='Flipkart:'+item['pid'], selectedSku=item['pid'], storage='256GB',
                   inStock=True, listed=listed, seller='private')
        return t.apply_offers(row, '+₹299 Protect Promise Fee | +₹ Secured Packaging Fee ' + json.dumps(widget, ensure_ascii=False))

    def test_flipkart_fills_missing_only_and_preserves_estimates_and_selling_alerts(self):
        fk = self.flipkart()
        raw = self.snapshot(dict(fk, eff=1, html='private', cookie='private'), self.amazon, self.jio)
        self.assertNotIn('private', raw)
        self.assertNotIn('"eff"', raw)
        data, _ = self.run_cloud(raw)
        self.assertEqual(data['counts']['Flipkart'], 1)
        row, = data['estimates']
        self.assertEqual((row['listed'], row['fees'], row['payable'], row['cashback'], row['eff']),
                         (120999, 299, 121298, 4000, 117298))
        self.assertEqual(row['unknownFees'], ['Secured Packaging Fee'])
        _, push = self.run_cloud(self.snapshot(fk), mode='cloud', dry=False)
        self.assertEqual(push.call_count, 2)
        for call in push.call_args_list:
            self.assertIn('local scan', call.args[1])
        self.assertIn('Check fees', push.call_args_list[0].args[0])
        self.assertIn('Selling price', push.call_args_list[1].args[0])
        for direct in (dict(fk, inStock=False), self.flipkart(listed=139999)):
            data, _ = self.run_cloud(raw, [direct])
            self.assertEqual(data['counts']['Flipkart'], 1)
            self.assertEqual(data['estimates'], [])

    def test_flipkart_preserves_compatible_discounts_and_known_fees_for_fold(self):
        fk = self.flipkart(5, 149999)
        card = next(o for o in fk['offers'] if o['kind']=='cashback')
        instant = dict(card, kind='instant_bank', amount=9000, cap=9000, compatibleWith=['cashback'])
        fk.update(fees=865, unknownFees=[], offers=[card, instant, dict(instant, amount=30000, eligible=False)])
        data, _ = self.run_cloud(self.snapshot(fk))
        row, = data['hits']
        self.assertEqual((row['model'],row['payable'],row['eff']), ('Z Fold8',141864,137864))
        instant['issuer'] = 'SBI'
        data, _ = self.run_cloud(self.snapshot(fk))
        self.assertEqual(data['hits'][0]['eff'], 141864)

    def test_flipkart_stacked_savings_and_coupon_keep_effective_alert(self):
        for kind in ('instant_saving', 'coupon'):
            fk = self.flipkart(listed=132999)
            cashback = next(o for o in fk['offers'] if o['kind']=='cashback')
            bank = dict(cashback, kind='instant_bank', amount=9000, compatibleWith=['cashback', kind])
            saving = dict(cashback, kind=kind, issuer='', cardType='', amount=11000,
                          compatibleWith=['cashback'], title='private', evidence='private')
            fk.update(fees=865, unknownFees=[], offers=[bank, cashback, saving])
            raw = self.snapshot(fk)
            self.assertNotIn('private', raw)
            with self.subTest(kind=kind):
                data, _ = self.run_cloud(raw)
                self.assertEqual([(r['payable'],r['cashback'],r['eff']) for r in data['hits']],
                                 [(113864,4000,109864)])
            saving['incompatible'] = True
            self.assertFalse(self.run_cloud(self.snapshot(fk))[0]['hits'])

    def test_flipkart_payment_instruments_match_direct_scan(self):
        for method in ('', 'UPI', 'Net Banking', 'Wallet'):
            with self.subTest(method=method):
                pill = dict(offerTitle='SBI', discountedPriceText='₹5,000 off',
                            offerSubTitleRC={'value':{'contentList':[{'contentValue':method+' Instant Discount'}]}})
                grid = {'offerType':'PBO', 'bankOfferGrid':[{'value':pill}]}
                widget = {'type':'ATLAS_NEP_V2', 'data':{'offers':[{'value':{'offerSummariesRC':[{'value':grid}]}}]}}
                fk = offers.enrich(self.flipkart(listed=123999), json.dumps(widget, ensure_ascii=False))
                self.assertEqual((fk['eff'],fk['paymentOptions'][0]['cardType']), (118999,method or 'Card'))
                data, _ = self.run_cloud(self.snapshot(fk))
                self.assertEqual([r['eff'] for r in data['hits']], [118999])

    def test_flipkart_unidentified_payment_is_never_a_public_saving(self):
        fk = self.flipkart(listed=123999)
        card = next(o for o in fk['offers'] if o['kind']=='cashback')
        fk.update(offers=[dict(card, issuer='', kind=kind, amount=9000)
                          for kind in ('instant_bank','cashback','coupon')], unknownFees=[])
        self.assertFalse(self.run_cloud(self.snapshot(fk))[0]['hits'])

    def test_flipkart_rejects_stale_unidentifiable_and_conflicting_observations(self):
        fk = self.flipkart()
        raw = json.loads(self.snapshot(fk))
        item, = raw['rows']
        for edit in (dict(selectedSku='wrong'), dict(color='White'), dict(storage='1TB'),
                     dict(url=fk['url']+'&extra=1'), dict(url=fk['url'].replace('flipkart','example')),
                     dict(pid='MOBHKGAPAUFFEHR5'), dict(fees=-1), dict(inStock=1)):
            self.assertEqual(self.run_cloud(json.dumps(dict(raw, rows=[dict(item, **edit)])))[0]['parsedCount'], 0)
        for payload in (dict(raw, checked=self.now-901), dict(raw, checked=self.now+1), dict(raw, rows=[item,item])):
            self.assertEqual(self.run_cloud(json.dumps(payload))[0]['parsedCount'], 0)
        self.assertFalse(self.run_cloud(self.snapshot(dict(fk, observedAt=self.now)))[0]['parsedCount'])

    def test_flipkart_other_unknown_fees_only_allow_selling_price(self):
        fk = dict(self.flipkart(), unknownFees=['Platform Fee'])
        _, push = self.run_cloud(self.snapshot(fk), mode='cloud', dry=False)
        push.assert_called_once()
        self.assertIn('Selling price', push.call_args.args[0])

    def test_dry_run_replays_outage_separately_from_direct_result(self):
        direct = self.flipkart(listed=139999)
        log, _ = self.run_cloud(self.snapshot(self.flipkart()), [direct], mode='cloud')
        self.assertIn('[source] Flipkart: direct=1, local=0', log)
        self.assertIn('[fallback check] Flipkart: recoverable=1 in_stock=1', log)
        self.assertIn('[selling] Flipkart: priced=1 lowest=139999 matches=0', log)

    def test_flipkart_oversized_card_feed_keeps_all_three_sites(self):
        fk = self.flipkart()
        base = self.snapshot(dict(fk, offers=[]), self.amazon, self.jio)
        with patch('observations.MAX_BYTES', len(base)+1):
            raw = self.snapshot(fk, self.amazon, self.jio)
            self.assertNotIn('"cards"', raw)
            data, _ = self.run_cloud(raw)
            self.assertEqual(data['parsedCount'], 3)
            self.assertEqual(data['estimates'], [])

    def test_flipkart_keeps_price_but_drops_yesterdays_card_terms(self):
        self.now = int(t.datetime.datetime(2026,12,20,0,0,30,tzinfo=t.IST).timestamp())
        result, _ = self.run_cloud(self.snapshot(self.flipkart()))
        self.assertEqual(result['lowestS26']['eff'], 121298)
        self.assertEqual(result['estimates'], [])

    def test_flipkart_unavailable_without_offer_fields_is_retained(self):
        item = t.DIRECT_ITEMS[4]
        row = dict(item, storage='256GB', selectedSku=item['pid'], listed=139999, inStock=False)
        data, _ = self.run_cloud(self.snapshot(row))
        self.assertEqual((data['parsedCount'], data['inStockCount']), (1,0))

    def test_publish_requires_isolated_owner_and_readback(self):
        import publish_observations as pub
        payload = self.snapshot()
        def cli(args, **kwargs):
            profile = Path(kwargs['env']['GH_CONFIG_DIR']) / 'hosts.yml'
            self.assertIn('user: owner',profile.read_text())
            if 'user' in args:
                return 'owner\n'
            if 'set' in args:
                self.assertEqual(kwargs['input'], payload)
                self.assertIn('owner/phones',args)
                return ''
            return payload+'\n'
        with patch.object(pub.subprocess, 'check_output', side_effect=cli) as gh:
            pub.publish('owner/phones',payload)
            self.assertEqual(gh.call_count,3)
            self.assertFalse(Path(gh.call_args.kwargs['env']['GH_CONFIG_DIR']).exists())
        with patch.object(pub.subprocess, 'check_output',return_value='different') as gh:
            with self.assertRaises(RuntimeError):
                pub.publish('owner/phones',payload)
            self.assertEqual(gh.call_count,1)
        with patch.object(pub.subprocess, 'check_output',side_effect=['owner','','wrong']):
            with self.assertRaises(RuntimeError):
                pub.publish('owner/phones',payload)

    def test_expired_scan_cannot_be_published(self):
        import publish_observations as pub
        with patch.object(t, 'collect_all_rows', return_value=[self.amazon]), \
             patch.object(pub.time, 'time',side_effect=[self.now,self.now+901]), \
             patch.object(pub,'publish') as write:
            with self.assertRaises(RuntimeError):
                pub.scan('owner/phones')
            write.assert_not_called()
