from django.test import TestCase


class DemoRouteTests(TestCase):
    def test_required_routes_load(self):
        for route in (
            '/coding/', '/coding/exercises/io01/', '/coding/submissions/', '/coding/ranking/', '/progress/', '/account/login/',
        ):
            with self.subTest(route=route):
                self.assertEqual(self.client.get(route).status_code, 200)
