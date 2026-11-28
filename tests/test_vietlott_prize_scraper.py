"""Parser test for backend/vietlott_prize_scraper.py using markup copied from vietlott.vn (Power 6/55, draw #01417)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'backend'))

try:
    from vietlott_prize_scraper import parse_prize_page
except ImportError:  # requests/bs4 not installed locally; CI installs them
    parse_prize_page = None

PAGE_655 = """
<h5>Kỳ quay thưởng <b>#01417</b> ngày <b>29/10/2026</b></h5>
<table><tbody>
<tr> <td>Jackpot 1</td> <td class="color_red" nowrap><b>O O O O O O</b></td> <td class="text-right">0</td> <td class="color_red text-right"><b>33.944.640.150</b></td> </tr>
<tr> <td>Jackpot 2</td> <td class="color_red" nowrap><b>O O O O O | <span class="active">O</span></b></td> <td class="text-right">0</td> <td class="color_red text-right"><b>4.675.557.550</b></td> </tr>
<tr> <td>Giải Nhất</td> <td class="color_red" nowrap><b>O O O O O</b></td> <td class="text-right">18</td> <td class="color_red text-right"><b>40.000.000</b></td> </tr>
<tr> <td>Giải Nhì</td> <td class="color_red" nowrap><b>O O O O</b></td> <td class="text-right">837</td> <td class="color_red text-right"><b>500.000</b></td> </tr>
<tr> <td>Giải Ba</td> <td class="color_red" nowrap><b>O O O</b></td> <td class="text-right">16.183</td> <td class="color_red text-right"><b>50.000</b></td> </tr>
</tbody></table>
"""


@unittest.skipIf(parse_prize_page is None, 'requests/beautifulsoup4 not installed')
class ParsePrizePageTest(unittest.TestCase):
    def test_parses_draw_id_and_every_tier(self):
        parsed = parse_prize_page(PAGE_655)
        self.assertEqual(parsed['draw_id'], '01417')
        self.assertEqual(parsed['tiers']['jackpot'], {'winners': 0, 'prize': 33_944_640_150})
        self.assertEqual(parsed['tiers']['jackpot2']['prize'], 4_675_557_550)
        self.assertEqual(parsed['tiers']['third'], {'winners': 16_183, 'prize': 50_000})

    def test_parses_lotto535_jackpot_and_consolation_tiers(self):
        page = """
        <tr> <td>Giải Độc Đắc</td> <td><b>O O O O O + O</b></td> <td class="text-right">0</td> <td><b>7.221.525.000</b></td> </tr>
        <tr> <td>Giải Ba</td> <td><b>O O O O</b></td> <td class="text-right">108</td> <td><b>500.000</b></td> </tr>
        <tr> <td>Giải Khuyến Khích</td> <td><b>OO + O / O + O / O</b></td> <td class="text-right">18.005</td> <td><b>10.000</b></td> </tr>
        """
        tiers = parse_prize_page(page)['tiers']
        self.assertEqual(tiers['jackpot']['prize'], 7_221_525_000)
        self.assertEqual(tiers['consolation'], {'winners': 18_005, 'prize': 10_000})

    def test_page_without_table_has_no_tiers(self):
        self.assertEqual(parse_prize_page('<html><body>maintenance</body></html>')['tiers'], {})


if __name__ == '__main__':
    unittest.main()
