import unittest
from unittest.mock import patch
from export_demo import agile_prices


class PriceRetryTests(unittest.TestCase):
    @patch('export_demo.fetch_rates')
    def test_exact_only(self,fetch):
        fetch.side_effect=[{0:2},{0:2,1800:-1,3600:7}]
        self.assertEqual(agile_prices([0,1800],'E'),{0:2,1800:-1})
        self.assertEqual(list(fetch.call_args.args[0]),[0,1800,3600])

    @patch('export_demo.fetch_rates')
    def test_remains_pending(self,fetch):
        for retry in (OSError(),{3600:1},{0:4,1800:1}):
            fetch.side_effect=[{0:2},retry]
            self.assertEqual(agile_prices([0,1800],'E'),{0:2})

    @patch('export_demo.fetch_rates',return_value={})
    def test_no_publication(self,fetch):
        self.assertEqual(agile_prices([0,1800],'E'),{})
        fetch.assert_called_once()
