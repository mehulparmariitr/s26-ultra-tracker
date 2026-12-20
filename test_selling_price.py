import contextlib
import io
import unittest
from unittest.mock import patch

import tracker as t


class SellingPriceTests(unittest.TestCase):
    sites = ('Amazon.in', 'Croma', 'Flipkart', 'JioMart', 'Reliance Digital', 'Samsung.com', 'Vijay Sales')

    def row(self, site='Flipkart', **changes):
        item = dict(t.DIRECT_ITEMS[0], site=site, key=site + ':item', storage='256GB',
                    inStock=True, listed=120999, eff=120999, offers=[], offerStatus='incomplete',
                    unknownFees=['Other Fee'])
        return dict(item, **changes)

    def scan(self, rows, state=None, push_ok=True, **env):
        state = state or {}
        with patch.object(t.sys, 'argv', ['tracker.py']), \
             patch.dict(t.os.environ, dict(GMAIL_APP_PASSWORD='fixture', **env), clear=True), \
             patch.object(t, 'collect_all_rows', return_value=rows), patch.object(t.time, 'sleep'), \
             patch.object(t, 'load_state', return_value=state), patch.object(t, 'save_state') as save, \
             patch.object(t, 'send_ntfy', return_value=push_ok) as push, \
             patch.object(t, 'send_gmail', return_value=True) as mail, \
             contextlib.redirect_stdout(io.StringIO()) as log:
            t.main()
        self.log = log.getvalue()
        self.push, self.mail, self.save = push, mail, save
        return save.call_args.args[0] if save.called else state

    def test_all_sites_inclusive_before_offers_and_fees(self):
        self.scan([self.row(site) for site in self.sites])
        self.push.assert_called_once()
        title, body = self.push.call_args.args
        self.mail.assert_called_once_with(title, body)
        self.assertIn('Selling price', title)
        self.assertIn('1,20,999', title)
        self.assertIn('256GB', title)
        self.assertIn(self.row()['url'], body)
        for site in self.sites:
            self.assertIn(site + ' Black', body)
        self.scan([self.row(site, listed=121000, eff=108804) for site in self.sites])
        self.push.assert_not_called()
        self.mail.assert_not_called()

    def test_skip_invalid_unavailable_wrong_variant_and_stale(self):
        changes = [dict(listed=0), dict(listed=79999), dict(inStock=False), dict(storage='512GB'),
                   dict(model='Z Fold8'), dict(observedAt=int(t.time.time()) - 901)]
        self.scan([self.row(**change) for change in changes])
        self.push.assert_not_called()
        self.mail.assert_not_called()

    def test_dry_run_reports_missing_prices_without_delivery(self):
        self.scan([self.row()], DRY_RUN='true')
        self.assertIn('[selling] Flipkart: priced=1 lowest=120999 matches=1', self.log)
        self.assertIn('[selling] Amazon.in: priced=0 lowest=none matches=0', self.log)
        self.assertEqual(self.log.count('[selling] '), 7)
        for fn in (self.push, self.mail, self.save):
            fn.assert_not_called()

    def test_independent_channels_price_changes_gaps_and_reentry(self):
        state = self.scan([self.row()], push_ok=False)
        self.mail.assert_called_once()
        state = self.scan([self.row()], state)
        self.push.assert_called_once()
        self.mail.assert_not_called()
        state = self.scan([], state)
        state = self.scan([self.row(eff=111999)], state)
        self.push.assert_not_called()
        self.mail.assert_not_called()
        state = self.scan([self.row(listed=120000)], state)
        self.push.assert_called_once()
        state = self.scan([self.row(listed=121000)], state)
        self.push.assert_not_called()
        self.scan([self.row(listed=120000)], state)
        self.mail.assert_called_once()
        self.push.assert_called_once()

    def test_both_alerts_can_fire_independently(self):
        row = self.row(unknownFees=[], eff=107999)
        state = self.scan([row])
        self.assertEqual(self.push.call_count, 2)
        self.assertEqual(self.mail.call_count, 2)
        self.assertEqual(sum('Selling price' in c.args[0] for c in self.push.call_args_list), 1)
        self.scan([dict(row, eff=108999)], state)
        self.push.assert_called_once()
        self.assertNotIn('Selling price', self.push.call_args.args[0])

    def test_test_mode_never_adds_a_selling_price_send(self):
        self.scan([self.row()], TEST_ALERT='true')
        self.push.assert_called_once()
        self.assertIn('[TEST]', self.push.call_args.args[0])
        self.save.assert_not_called()
