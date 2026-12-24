from django.test import TestCase


class DemoRouteTests(TestCase):
    def test_required_routes_load(self):
        for route in ('/', '/coding/', '/languages/', '/study/', '/progress/'):
            with self.subTest(route=route):
                self.assertEqual(self.client.get(route).status_code, 200)
