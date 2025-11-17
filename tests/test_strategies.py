import unittest
from src.strategies.simple_moving_average import SimpleMovingAverage

class TestSimpleMovingAverage(unittest.TestCase):

    def setUp(self):
        self.sma = SimpleMovingAverage(window=5)

    def test_calculate_sma(self):
        prices = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
        expected_sma = [3, 4, 5, 6, 7, 8, 9]
        result = self.sma.calculate_sma(prices)
        self.assertEqual(result, expected_sma)

    def test_generate_signals(self):
        prices = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
        signals = self.sma.generate_signals(prices)
        expected_signals = ['hold', 'hold', 'hold', 'hold', 'buy', 'hold', 'hold', 'hold', 'sell']
        self.assertEqual(signals, expected_signals)

if __name__ == '__main__':
    unittest.main()