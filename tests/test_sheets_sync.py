import unittest
from datetime import datetime
from unittest.mock import patch
import sheets_sync as sync
from app import READING_LIMITS


def record(i=1):
    return dict(id=i, recorded_at=datetime(2026, 12, 9, 16), **{k: (0.0 if k == 'co2_ppm' else None) for k in READING_LIMITS})


class SheetsSyncTests(unittest.TestCase):
    def test_time_units_missing_and_zero(self):
        row = sync.build_row(record(), 'co2-monitor')
        self.assertEqual(len(row), 15)
        self.assertEqual(row[3], '2026-12-10T00:00:00+08:00')
        self.assertEqual(row[4], 0.0)
        self.assertEqual(row[5], '')
        self.assertEqual(row[12], '')

    def test_acknowledged_checkpoint_and_start_bound(self):
        calls = []
        def send(data, url):
            calls.append(data)
            return {'ok': True, 'last_id': 7 if data['action'] == 'status' else 11}
        def read(after):
            self.assertEqual(after, 10)
            return [record(11)]
        self.assertEqual(sync.sync_once(('url', 'secret', 'co2-monitor', 10), send, read), 1)
        self.assertEqual(calls[1]['rows'][0][1], 11)

    def test_unconfirmed_batch_fails_for_retry(self):
        def send(data, url):
            return {'ok': True, 'last_id': 0}
        with self.assertRaises(ValueError):
            sync.sync_once(('url', 'secret', 'co2-monitor', 0), send, lambda _: [record()])

    def test_offline_does_not_read_or_modify_database(self):
        def send(*args):
            raise OSError('offline')
        def read(_):
            self.fail('Database should not be touched without endpoint status')
        with self.assertRaises(OSError):
            sync.sync_once(('url', 'secret', 'co2-monitor', 0), send, read)

    def test_invalid_checkpoint(self):
        with self.assertRaises(ValueError):
            sync.sync_once(('url', 'secret', 'co2-monitor', 0), lambda *_: {'last_id': True})

    def test_nonfinite_cell_rejected(self):
        r = record()
        r['mass_g'] = float('nan')
        with self.assertRaises(ValueError):
            sync.build_row(r, 'co2-monitor')


if __name__ == '__main__':
    unittest.main()
