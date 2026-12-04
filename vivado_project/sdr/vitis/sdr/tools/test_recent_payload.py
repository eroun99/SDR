"""Last-second payload display: window boundaries, pauses, and idle GUI updates."""
import queue
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from iq_stream import RecentPayloadRate


class RecentPayloadTests(unittest.TestCase):
    def test_one_second_window_and_pause(self):
        rate = RecentPayloadRate()
        self.assertEqual(rate.mbps(0), 0)
        rate.add(1_000_000, 0)
        rate.add(2_000_000, .5)
        rate.add(4_000_000, .999)
        self.assertEqual(rate.mbps(.999), 7)
        self.assertEqual(rate.mbps(1.0), 6)
        self.assertEqual(rate.mbps(1.5), 4)
        self.assertEqual(rate.mbps(1.999), 0)
        rate.add(8_000_000, 5.0)
        self.assertEqual(rate.mbps(5.0), 8)
        self.assertEqual(rate.mbps(6.0), 0)

    def test_history_is_bounded_to_recent_receipts(self):
        rate = RecentPayloadRate()
        for block in range(4000):
            rate.add(262144, block * .00256)
        self.assertLessEqual(len(rate._events), 391)
        self.assertAlmostEqual(rate.mbps(3999 * .00256), 391 * 262144 / 1e6)

    def test_gui_rate_updates_without_new_iq_or_fft(self):
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        from iq_view import SnapshotView, demo_snapshot
        worker = SimpleNamespace(receive_MBps=70.1, receive_1s_MBps=102.4,
                                 frames=queue.Queue(), message='Receiving',
                                 failed=False, settings_error='', stop=lambda: None)
        view = SnapshotView(worker, continuous=True)
        try:
            view.draw_frame(demo_snapshot())
            self.assertIn('PC payload (1 s) 102.4 MB/s', view.stats.get_text())
            worker.receive_1s_MBps = 0.0
            with patch('iq_view.spectrum', side_effect=AssertionError('Unexpected FFT during a rate-only update')):
                view.update()
            self.assertIn('PC payload (1 s) 0.0 MB/s', view.stats.get_text())
        finally:
            plt.close(view.figure)


if __name__ == '__main__':
    unittest.main(verbosity=2)
