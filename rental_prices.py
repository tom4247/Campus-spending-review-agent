"""Read an indicative same-day cargo van benchmark from a provider's rate guide."""

import re
import ssl
from html import unescape
from pathlib import Path
from urllib.request import Request, urlopen

from review import money


RATE_GUIDE = 'https://www.uhaul.com/Tips/cargo-van-rental-guide-when-a-van-is-better-than-a-moving-truck/'
VAN = re.compile(r'\bvans?\b', re.IGNORECASE)
ONE_DAY = re.compile(r'\b(?:same[- ]day|(?:one|1|single)[- ]day|for (?:a|the) day|24[- ]hours?)\b', re.IGNORECASE)
ROUND_TRIP = re.compile(
    r'\b(?:round[- ]trip|same (?:location|branch)|pick[- ]?up and (?:return|drop[- ]?off) in)\b', re.IGNORECASE,
)
OTHER_RENTAL = re.compile(
    r'\b(?:passenger vans?|passengers?|minivans?|one[- ]way|overnight|multi[- ]day|'
    r'(?:[2-9]|[1-9]\d+|two|three|four|five|six|seven)[- ]days?|weekly|monthly)\b',
    re.IGNORECASE,
)
MILEAGE = re.compile(r'(?<![\w.,-])(\d{1,4}|\d{1,3},\d{3})\s*mi(?:les?)?\b', re.IGNORECASE)
MILEAGE_RANGE = re.compile(r'\b\d[\d,]*\s*(?:-|–|—|to|or)\s*\d[\d,]*\s*mi(?:les?)?\b', re.IGNORECASE)
ROWS = re.compile(r'<tr\b[^>]*>(.*?)</tr\s*>', re.IGNORECASE | re.DOTALL)
CELLS = re.compile(r'<(?:td|th)\b[^>]*>(.*?)</(?:td|th)\s*>', re.IGNORECASE | re.DOTALL)
PRICE = r'\$\s*(\d+(?:\.\d{1,2})?)'


def one_day_van_miles(text):
    if not (VAN.search(text) and ONE_DAY.search(text) and ROUND_TRIP.search(text)):
        return None
    if OTHER_RENTAL.search(text) or MILEAGE_RANGE.search(text):
        return None
    distances = {int(value.replace(',', '')) for value in MILEAGE.findall(text)}
    return distances.pop() if len(distances) == 1 else None


def published_cargo_van_rate(miles):
    """Use the provider's starting-price row and return no figure if it changes format."""
    request = Request(RATE_GUIDE, headers={'User-Agent': 'CampusSpendingReview/1.0'})
    try:
        context = ssl.create_default_context()
        system_bundle = Path('/etc/ssl/cert.pem')
        if not ssl.get_default_verify_paths().cafile and system_bundle.is_file():
            context.load_verify_locations(cafile=str(system_bundle))
        with urlopen(request, timeout=5, context=context) as response:
            page = response.read(2_000_000).decode('utf-8', errors='replace')
    except OSError:
        return None

    reading_starting_rates = False
    for row in ROWS.findall(page):
        cells = [' '.join(unescape(re.sub(r'<[^>]*>', '', cell)).split()) for cell in CELLS.findall(row)]
        if len(cells) != 3:
            continue
        if cells[1:] == ['Starting Price', 'Mileage']:
            reading_starting_rates = True
        elif reading_starting_rates and cells[0] == 'U-Haul':
            daily = re.fullmatch(rf'{PRICE}(?:\s*/\s*day)?', cells[1], re.IGNORECASE)
            mileage = re.fullmatch(rf'\+?\s*{PRICE}\s*(?:/|per\s+)\s*mile', cells[2], re.IGNORECASE)
            if daily and mileage:
                try:
                    day_rate, mileage_rate = money(daily[1]), money(mileage[1])
                except ValueError:
                    return None
                return {
                    'provider': 'U-Haul', 'url': RATE_GUIDE, 'total_usd': '', 'price_type': 'benchmark',
                    'availability': 'unverified', 'location': '',
                    'terms': ('Published U.S. starting rates for a local cargo van. '
                              'Local charges and availability vary. Taxes, fees, fuel, and optional coverage are excluded.'),
                    'rate_components': [
                        {'label': 'Published starting daily rate', 'unit_usd': str(day_rate), 'quantity': 1},
                        {'label': 'Published per-mile rate', 'unit_usd': str(mileage_rate), 'quantity': miles},
                    ],
                }
            return None
    return None
