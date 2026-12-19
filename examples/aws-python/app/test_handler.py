import unittest
from handler import handle


class HandlerTests(unittest.TestCase):
    def test_handler(self):
        self.assertEqual(handle({"name": " Ada "}, None), {"message": "Hello Ada"})
        with self.assertRaises(ValueError):
            handle({"name": " "}, None)
