import json
import unittest
from datetime import date
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock, patch

from httpx import Request
from openai import APITimeoutError

from agent import review_chat
from market_prices import search_market_prices
from rental_prices import RATE_GUIDE, one_day_van_miles
from review import load_records


RENTAL_PROMPT = ('Is $200 reasonable for a van for our club event on December 4, with pickup and return '
                 'in Pittsburgh the same day and about 100 miles?')
MESSAGES = [{'role': 'user', 'text': RENTAL_PROMPT}]
RENTAL_REQUEST = {
    'description': 'Same-day van rental', 'amount': '200', 'purpose': 'Club event', 'category': 'Travel',
    'vendor': '', 'quote': '', 'deadline': '2026-12-04',
}
RATE_PAGE = b"""
<table><tbody>
<tr><td>&nbsp;</td><td>Starting Price&nbsp;</td><td>Mileage</td></tr>
<tr><td><span>U-Haul</span></td><td>$19.95</td><td>+ $0.99/mile</td></tr>
</tbody></table>
"""


def response(fields, output=()):
    return SimpleNamespace(status='completed', output_text=json.dumps(fields), output=output)


class RentalPriceTests(unittest.TestCase):
    def test_demo_prompt_recovers_provider_benchmark_after_search_failures(self):
        decision = {'decision': 'DEFER', 'reason': 'The estimate excludes fees and availability is unverified.',
                    'follow_up': 'Which vendor are you considering?'}
        timeout = APITimeoutError(request=Request('POST', 'https://api.openai.com/v1/responses'))
        with patch('openai.OpenAI') as openai, patch('rental_prices.urlopen', return_value=BytesIO(RATE_PAGE)) as fetch:
            create = openai.return_value.__enter__.return_value.responses.create
            create.side_effect = [response(RENTAL_REQUEST), timeout, SimpleNamespace(status='incomplete'),
                                  response(decision)]

            result = review_chat(MESSAGES, 'mock-key', *load_records(), date(2026, 12, 1))

            self.assertEqual(create.call_count, 4)
            self.assertIn('For this retry', create.call_args_list[2].kwargs['instructions'])
            self.assertEqual(fetch.call_args.args[0].full_url, RATE_GUIDE)
            self.assertEqual(result['evidence']['available'], '300.00')
            self.assertEqual(result['request']['deadline'], '2026-12-04')
            market = result['evidence']['market_price']
            self.assertEqual(market['status'], 'benchmark')
            self.assertEqual(market['options'][0]['total_usd'], '118.95')
            self.assertEqual(market['options'][0]['availability'], 'unverified')
            self.assertIn('200.00 is above the published benchmark of $118.95', market['summary'])
            self.assertNotIn('APPROVE', json.loads(create.call_args.kwargs['input'])['allowed_outcomes'])

    def test_search_retry_preserves_daily_prices_and_excludes_weekly_rates(self):
        daily_url, weekly_url = 'https://daily.example/van', 'https://weekly.example/van'
        research = {
            'scope': 'Same-day Pittsburgh van, 100 miles.', 'assumptions': '', 'missing_details': '',
            'routine_estimate': False,
            'prices': [
                {'provider': 'Daily van', 'total_usd': '125', 'url': daily_url, 'price_type': 'benchmark',
                 'availability': 'unverified', 'rate_components': [], 'terms': 'Published day and mileage estimate.'},
                {'provider': 'Weekly van', 'total_usd': '575', 'url': weekly_url, 'price_type': 'benchmark',
                 'availability': 'unverified', 'rate_components': [], 'terms': 'Weekly rate for a commercial van.'},
            ],
        }
        sources = SimpleNamespace(type='web_search_call', action=SimpleNamespace(
            sources=[SimpleNamespace(url=url) for url in (daily_url, weekly_url)],
        ))
        client = Mock()
        client.responses.create.side_effect = [SimpleNamespace(status='incomplete'), response(research, [sources])]
        with patch('market_prices.published_cargo_van_rate', return_value=None):
            market = search_market_prices(client, 'mock-model', {}, RENTAL_REQUEST, MESSAGES)
        self.assertEqual(client.responses.create.call_count, 2)
        self.assertEqual(market['status'], 'benchmark')
        self.assertEqual([option['total_usd'] for option in market['options']], ['125.00'])

    def test_public_provider_benchmark_replaces_a_provisional_search_rate(self):
        guide = 'https://example.com/program-rates'
        research = {
            'scope': 'Same-day Pittsburgh van, 100 miles.', 'assumptions': 'Past program rate.',
            'missing_details': '', 'routine_estimate': False,
            'prices': [
                {'provider': 'Rental program', 'total_usd': '68.50', 'url': guide, 'price_type': 'benchmark',
                 'availability': 'unverified', 'rate_components': [], 'terms': 'Archived program benchmark.'},
            ],
        }
        source = SimpleNamespace(type='web_search_call', action=SimpleNamespace(sources=[SimpleNamespace(url=guide)]))
        client = Mock()
        client.responses.create.return_value = response(research, [source])
        with patch('rental_prices.urlopen', return_value=BytesIO(RATE_PAGE)):
            market = search_market_prices(client, 'mock-model', {}, RENTAL_REQUEST, MESSAGES)
        self.assertEqual(client.responses.create.call_count, 1)
        self.assertEqual([option['url'] for option in market['options']], [RATE_GUIDE])
        self.assertEqual(market['options'][0]['total_usd'], '118.95')

    def test_daily_rate_fallback_requires_compatible_rental_terms(self):
        self.assertEqual(one_day_van_miles(RENTAL_PROMPT), 100)
        for prompt in (
            RENTAL_PROMPT.replace('the same day', 'over two days'),
            RENTAL_PROMPT.replace('a van', 'a passenger van'),
            RENTAL_PROMPT.replace('pickup and return in Pittsburgh', 'one-way from Pittsburgh to Cleveland'),
            RENTAL_PROMPT.replace('100 miles', '100 to 120 miles'),
        ):
            with self.subTest(prompt=prompt):
                self.assertIsNone(one_day_van_miles(prompt))


if __name__ == '__main__':
    unittest.main()
