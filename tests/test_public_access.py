import os
import unittest
import hashlib
from werkzeug.security import generate_password_hash
from unittest.mock import patch
import app as backend
from public_access import create_gateway, fetch_readings, NoRedirects


class PublicBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.mode = patch.dict(backend.app.config, PUBLIC_DASHBOARD_ONLY=True, SECRET_KEY="x"*40)
        self.mode.start()
        self.env = patch.dict(os.environ, PUBLIC_READ_TOKEN="test-only-token", PUBLIC_BACKEND_URL="https://example.ts.net", DASHBOARD_PASSWORD_HASH=generate_password_hash("test-only"))
        self.env.start()
        self.client = backend.app.test_client()
        with self.client.session_transaction() as session:
            session["authenticated"] = True
            session["credential_version"] = hashlib.sha256(os.environ["DASHBOARD_PASSWORD_HASH"].encode()).hexdigest()
            session["csrf"] = "test-csrf"
        self.db = patch.object(backend, "connect_database", side_effect=AssertionError("Public app must not use database"))
        self.db.start()

    def tearDown(self):
        self.db.stop()
        self.env.stop()
        self.mode.stop()

    def test_uploads_and_other_mutating_methods_blocked(self):
        for path in ("/", "/api/readings", "/api/device-readings", "/api/readings/latest"):
            for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS"):
                self.assertEqual(self.client.open(path, method=method, json={"co2_ppm":800}, headers={"X-CSRF-Token":"test-csrf"}).status_code, 405)

    def test_dashboard_renders_without_database_or_secret(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn(b"test-only-token", r.data)
        self.assertEqual(r.headers["Cache-Control"], "no-store")

    def test_only_allowlisted_paths_and_no_query_forwarding(self):
        with patch("public_access.fetch_readings", return_value=({"co2_ppm":800},200)) as fetch:
            self.assertEqual(self.client.get("/api/readings/latest?target=http://evil").status_code, 200)
            fetch.assert_called_once_with("https://example.ts.net", "/api/readings/latest", token="test-only-token")
            self.assertEqual(self.client.get("/api/device-readings").status_code, 404)

    def test_missing_config_and_offline_upstream_fail_closed(self):
        with patch.dict(os.environ, PUBLIC_READ_TOKEN=""):
            self.assertEqual(self.client.get("/api/readings").status_code, 503)
        with patch("public_access.fetch_readings", side_effect=OSError("private upstream details")):
            r=self.client.get("/api/readings/latest")
            self.assertEqual(r.status_code, 503)
            self.assertNotIn(b"private upstream details",r.data)

    def test_gateway_requires_token_and_blocks_uploads(self):
        c=create_gateway().test_client()
        with patch("public_access.fetch_readings", return_value=({"co2_ppm":900},200)) as fetch:
            self.assertEqual(c.get("/api/readings/latest").status_code,401)
            self.assertEqual(c.get("/api/readings/latest",headers={"Authorization":"Bearer wrong"}).status_code,401)
            self.assertEqual(c.post("/api/readings",headers={"Authorization":"Bearer test-only-token"}).status_code,405)
            self.assertEqual(c.get("/api/device-readings",headers={"Authorization":"Bearer test-only-token"}).status_code,404)
            self.assertEqual(c.get("/api/readings/latest",headers={"Authorization":"Bearer test-only-token"}).status_code,200)
            fetch.assert_called_once_with("http://127.0.0.1:5000","/api/readings/latest",local=True,token="test-only-token")

    def test_gateway_missing_secret_fails_closed(self):
        with patch.dict(os.environ,PUBLIC_READ_TOKEN=""):
            self.assertEqual(create_gateway().test_client().get("/api/readings").status_code,503)

    def test_upstream_url_must_be_fixed_https_origin(self):
        for base in ("http://example.com", "https://user:pass@example.com", "https://example.com/api", "https://example.com?x=1"):
            with self.assertRaises(ValueError): fetch_readings(base,"/api/readings")
        self.assertIsNone(NoRedirects().redirect_request(None,None,302,"",{},"https://other.example"))

    def test_mass_survives_pairing_and_outlet_response(self):
        with patch.dict(backend.app.config, PUBLIC_DASHBOARD_ONLY=False), patch.object(backend, "save_reading", side_effect=lambda x:dict(x)):
            backend.pending_device_readings.clear()
            self.assertEqual(self.client.post("/api/readings", json={"co2_ppm":900,"mass_g":8.33}).status_code, 201)
            r=self.client.post("/api/device-readings", json={"side":"outlet","co2_ppm":800})
            self.assertEqual(r.status_code, 201)
            self.assertEqual(r.json["mass_g"], 8.33)

    def test_local_sensor_uploads_still_work(self):
        with patch.dict(backend.app.config,PUBLIC_DASHBOARD_ONLY=False), patch.object(backend,"save_reading", side_effect=lambda x:dict(x)):
            backend.pending_device_readings.clear()
            self.assertEqual(self.client.post("/api/readings",json={"co2_ppm":900}).status_code,201)
            r=self.client.post("/api/device-readings",json={"side":"outlet","co2_ppm":800})
            self.assertEqual(r.status_code,201)
            self.assertEqual(r.json["outlet_co2_ppm"],800)


if __name__ == "__main__": unittest.main()
