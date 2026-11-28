import unittest

from pasada import fares


class RegularFareTest(unittest.TestCase):
    def test_minimum_fare_covers_the_first_four_km(self):
        for km in (0.5, 1, 3.9, 4):
            with self.subTest(km=km):
                self.assertEqual(fares.regular_fare(km), 13.00)

    def test_each_started_km_after_four_adds_the_per_km_rate(self):
        self.assertEqual(fares.regular_fare(4.1), 14.75)   # 13 + 1.80 = 14.80 -> nearest 0.25
        self.assertEqual(fares.regular_fare(10), 23.75)    # 13 + 6 x 1.80 = 23.80
        self.assertEqual(fares.regular_fare(18), 38.25)    # 13 + 14 x 1.80 = 38.20

    def test_zero_or_negative_distance_is_rejected(self):
        with self.assertRaises(ValueError):
            fares.regular_fare(0)
        with self.assertRaises(ValueError):
            fares.regular_fare(-3)


class DiscountTest(unittest.TestCase):
    def test_discount_is_twenty_percent_rounded_to_25_centavos(self):
        self.assertEqual(fares.discounted_fare(4), 10.50)      # 13 x 0.8 = 10.40
        self.assertEqual(fares.discounted_fare(18), 30.50)     # 38.25 x 0.8 = 30.60

    def test_discounted_is_never_more_than_regular(self):
        for km in range(1, 80):
            self.assertLessEqual(fares.discounted_fare(km), fares.regular_fare(km))


class CollectionTest(unittest.TestCase):
    def test_expected_collection_adds_both_kinds_of_passenger(self):
        self.assertEqual(fares.expected_collection(4, 10, 2), 10 * 13.00 + 2 * 10.50)

    def test_negative_passengers_are_rejected(self):
        with self.assertRaises(ValueError):
            fares.expected_collection(4, -1, 0)

    def test_fare_matrix_rows(self):
        matrix = fares.fare_matrix(10)
        self.assertEqual(len(matrix), 10)
        self.assertEqual(matrix[0], (1, 13.00, 10.50))
        self.assertTrue(all(isinstance(row, tuple) and len(row) == 3 for row in matrix))

    def test_round_quarter(self):
        self.assertEqual(fares.round_quarter(14.80), 14.75)
        self.assertEqual(fares.round_quarter(14.88), 15.00)


if __name__ == "__main__":
    unittest.main()
