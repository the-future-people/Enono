from django.test import TestCase


class HealthTests(TestCase):
    def test_reports_the_database(self):
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])

    def test_the_frontend_may_call_it(self):
        origin = "http://localhost:5173"
        with self.settings(CORS_ALLOWED_ORIGINS=[origin]):
            response = self.client.get("/api/health", headers={"origin": origin})
        self.assertEqual(response["Access-Control-Allow-Origin"], origin)
