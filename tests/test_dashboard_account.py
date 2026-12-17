import os
import unittest
from datetime import datetime
from unittest.mock import patch, MagicMock
from werkzeug.security import generate_password_hash
import app as backend
from public_access import create_gateway

HASH=generate_password_hash('test-password-only')

class DashboardAccountTests(unittest.TestCase):
    def setUp(self):
        self.env=patch.dict(os.environ,DASHBOARD_PASSWORD_HASH=HASH,DASHBOARD_USERNAME='CO2Admin',PUBLIC_READ_TOKEN='test-token')
        self.env.start()
        self.config=patch.dict(backend.app.config,SECRET_KEY='x'*40,PUBLIC_DASHBOARD_ONLY=False,TESTING=True)
        self.config.start()
        import dashboard_auth
        dashboard_auth._attempts.clear()
        self.client=backend.app.test_client()
    def tearDown(self):
        self.config.stop();self.env.stop()
    def csrf(self):
        self.client.get('/login')
        with self.client.session_transaction() as s:return s['csrf']
    def login(self):
        return self.client.post('/login',data={'username':'CO2Admin','password':'test-password-only','csrf_token':self.csrf()})
    def test_anonymous_pages_and_data_are_protected(self):
        for mode in (True,False):
            with patch.dict(backend.app.config,PUBLIC_DASHBOARD_ONLY=mode):
                self.assertEqual(self.client.get('/').status_code,302)
                self.assertEqual(self.client.get('/saved-readings').status_code,302)
                for path in ('/api/readings','/api/readings/latest','/api/saved-readings'):
                    self.assertEqual(self.client.get(path).status_code,401)
                self.assertEqual(self.client.post('/api/saved-readings',json={}).status_code,401)
    def test_login_logout_and_csrf(self):
        self.assertEqual(self.client.post('/login',data={}).status_code,403)
        self.assertEqual(self.login().status_code,302)
        self.assertEqual(self.client.get('/').status_code,200)
        self.assertEqual(self.client.get('/saved-readings').status_code,200)
        self.assertEqual(self.client.post('/logout').status_code,403)
        with self.client.session_transaction() as s:token=s['csrf'];self.assertNotIn(HASH,str(dict(s)))
        self.assertEqual(self.client.post('/logout',data={'csrf_token':token}).status_code,302)
        self.assertEqual(self.client.get('/api/readings').status_code,401)
    def test_failed_login_and_rate_limit(self):
        token=self.csrf()
        for _ in range(5):
            self.assertEqual(self.client.post('/login',data={'username':'CO2Admin','password':'wrong','csrf_token':token}).status_code,401)
        self.assertEqual(self.client.post('/login',data={'csrf_token':token}).status_code,429)
    def test_password_change_invalidates_old_session(self):
        self.login()
        with patch.dict(os.environ,DASHBOARD_PASSWORD_HASH=generate_password_hash('changed')):
            self.assertEqual(self.client.get('/api/readings').status_code,401)
    def test_save_requires_csrf_and_fetches_real_record(self):
        self.login()
        self.assertEqual(self.client.post('/api/saved-readings',json={}).status_code,403)
        with self.client.session_transaction() as s:token=s['csrf']
        connection=MagicMock();cursor=connection.cursor.return_value
        row=dict(id=4,recorded_at=datetime(2026,12,17),**{k:None for k in backend.READING_LIMITS});row['co2_ppm']=800
        cursor.fetchone.side_effect=[None,row]
        cursor.lastrowid=9
        payload={'reading_id':4,'request_id':'12345678-1234-4234-8234-123456789012','label':'<script>','note':'Trial 1'}
        with patch('app.mysql.connector.connect',return_value=connection), patch.dict(os.environ,DB_USER='test',DB_PASSWORD='test'):
            result=self.client.post('/api/saved-readings',json=payload,headers={'X-CSRF-Token':token})
        self.assertEqual(result.status_code,201)
        insert=cursor.execute.call_args_list[-1].args
        self.assertIn('INSERT INTO saved_readings',insert[0])
        self.assertNotIn('UPDATE',insert[0])
        self.assertIn('800',insert[1][4])
        connection.commit.assert_called_once()
    def test_gateway_rejects_unauthenticated_save_and_sensor_upload(self):
        c=create_gateway().test_client()
        self.assertEqual(c.post('/api/saved-readings',json={}).status_code,401)
        self.assertEqual(c.post('/api/device-readings',headers={'Authorization':'Bearer test-token'},json={}).status_code,405)
        with patch('public_access.fetch_readings',return_value=({'id':1},201)) as fetch:
            result=c.post('/api/saved-readings',json={'reading_id':4},headers={'Authorization':'Bearer test-token'})
            self.assertEqual(result.status_code,201)
            self.assertEqual(fetch.call_args.kwargs['method'],'POST')
    def test_vercel_save_proxies_instead_of_using_database(self):
        self.login()
        with self.client.session_transaction() as s:token=s['csrf']
        with patch.dict(backend.app.config,PUBLIC_DASHBOARD_ONLY=True), patch.dict(os.environ,PUBLIC_BACKEND_URL='https://example.ts.net'), patch('public_access.fetch_readings',return_value=({'id':1},201)) as fetch:
            result=self.client.post('/api/saved-readings',json={'reading_id':4},headers={'X-CSRF-Token':token})
            self.assertEqual(result.status_code,201)
            self.assertEqual(fetch.call_args.kwargs['method'],'POST')

    def test_retried_save_returns_existing_snapshot(self):
        self.login()
        with self.client.session_transaction() as s:token=s['csrf']
        connection=MagicMock();cursor=connection.cursor.return_value
        cursor.fetchone.return_value={'id':15}
        payload={'reading_id':4,'request_id':'12345678-1234-4234-8234-123456789012'}
        with patch('app.mysql.connector.connect',return_value=connection), patch.dict(os.environ,DB_USER='test',DB_PASSWORD='test'):
            response=self.client.post('/api/saved-readings',json=payload,headers={'X-CSRF-Token':token})
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json['id'],15)
        self.assertEqual(cursor.execute.call_count,1)
        connection.commit.assert_not_called()

    def test_unconfigured_login_fails_closed_but_ingestion_remains(self):
        with patch.dict(os.environ,DASHBOARD_PASSWORD_HASH=''):
            self.assertEqual(self.client.get('/login').status_code,503)
            with patch.object(backend,'save_reading',side_effect=lambda r:dict(r)):
                backend.pending_device_readings.clear()
                self.assertEqual(self.client.post('/api/readings',json={'co2_ppm':800}).status_code,201)

    def test_icon_and_anonymous_requests_preserve_login_form(self):
        token=self.csrf()
        self.assertEqual(self.client.get('/favicon.ico').status_code,204)
        self.assertEqual(self.client.get('/api/readings').status_code,401)
        self.assertEqual(self.client.get('/').status_code,302)
        with self.client.session_transaction() as session:
            self.assertEqual(session['csrf'],token)
        result=self.client.post('/login',data={'username':'CO2Admin','password':'test-password-only','csrf_token':token})
        self.assertEqual(result.status_code,302)

    def test_public_static_stylesheet_is_available(self):
        with patch.dict(backend.app.config,PUBLIC_DASHBOARD_ONLY=True):
            response=self.client.get('/static/dashboard.css')
            self.assertEqual(response.status_code,200)
            self.assertIn(b'.sidebar-hidden',response.data)
            response.close()

    def test_chart_script_is_served_locally(self):
        self.login()
        html=self.client.get('/').data
        self.assertIn(b'/static/vendor/chart-4.6.3.umd.min.js',html)
        self.assertNotIn(b'cdn.jsdelivr.net',html)
        with patch.dict(backend.app.config,PUBLIC_DASHBOARD_ONLY=True):
            response=self.client.get('/static/vendor/chart-4.6.3.umd.min.js')
            self.assertEqual(response.status_code,200)
            self.assertGreater(len(response.data),100000)
            response.close()

    def test_concurrent_retry_returns_snapshot_without_update_permission(self):
        from mysql.connector import IntegrityError
        self.login()
        with self.client.session_transaction() as session:token=session['csrf']
        connection=MagicMock();cursor=connection.cursor.return_value
        row=dict(id=4,recorded_at=datetime(2026,12,17),**{k:None for k in backend.READING_LIMITS});row['co2_ppm']=800
        cursor.fetchone.side_effect=[None,row,{'id':19}]
        cursor.execute.side_effect=[None,None,IntegrityError('Duplicate request identifier',errno=1062),None]
        payload={'reading_id':4,'request_id':'12345678-1234-4234-8234-123456789012'}
        with patch('app.mysql.connector.connect',return_value=connection), patch.dict(os.environ,DB_USER='test',DB_PASSWORD='test'):
            response=self.client.post('/api/saved-readings',json=payload,headers={'X-CSRF-Token':token})
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json['id'],19)
        connection.rollback.assert_called_once()
        connection.commit.assert_not_called()
        self.assertEqual(cursor.execute.call_args.args[1],(payload['request_id'],))

    def test_saved_list_uses_bounded_index_pagination(self):
        self.login()
        connection=MagicMock();cursor=connection.cursor.return_value
        cursor.fetchall.return_value=[]
        with patch('app.mysql.connector.connect',return_value=connection), patch.dict(os.environ,DB_USER='test',DB_PASSWORD='test'):
            response=self.client.get('/api/saved-readings')
            self.assertEqual(response.status_code,200)
            self.assertNotIn('WHERE',cursor.execute.call_args.args[0])
            response=self.client.get('/api/saved-readings?before=42')
            self.assertEqual(response.status_code,200)
            self.assertIn('WHERE id < %s',cursor.execute.call_args.args[0])
            self.assertEqual(cursor.execute.call_args.args[1],(42,))
            self.assertEqual(self.client.get('/api/saved-readings?before=99999999999999999999999999').status_code,400)

if __name__=='__main__':unittest.main()
