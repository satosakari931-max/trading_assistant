import unittest
from src.data.loader import load_data, preprocess_data

class TestDataLoading(unittest.TestCase):

    def test_load_data(self):
        data = load_data('path/to/data.csv')
        self.assertIsNotNone(data)
        self.assertGreater(len(data), 0)

    def test_preprocess_data(self):
        raw_data = load_data('path/to/data.csv')
        processed_data = preprocess_data(raw_data)
        self.assertIsNotNone(processed_data)
        self.assertEqual(len(processed_data), len(raw_data))  # Assuming no data is lost in preprocessing

if __name__ == '__main__':
    unittest.main()