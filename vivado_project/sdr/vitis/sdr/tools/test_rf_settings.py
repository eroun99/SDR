"""Local TCP fixtures for Fs/BW transactions and thread/spawned-process changes."""
import contextlib
import io
import socket
import threading
import time
import unittest
from unittest.mock import Mock

from iq_stream import ContinuousWorker, ProcessReceiver, apply_rx
from iq_view import SnapshotClient
from rf_settings import validate_rx, RxConfigurationError, resolve_rx, fs_for_bw
from test_iq_stream import packet


class Board:
    def __init__(self, failure=None, busy=False, readback_delta=0):
        self.fs, self.bw = 25_600_000, 20_000_000
        self.channels=1
        self.readback_delta=readback_delta
        self.failure, self.busy = failure, busy
        self.active = threading.Event()
        self.done = threading.Event()
        self.operations, self.errors, self.threads = [], [], []
        self.data, self.control = socket.socket(), socket.socket()
        for listener in (self.data, self.control):
            listener.bind(('127.0.0.1', 0))
            listener.listen(4)
            listener.settimeout(.1)
        self.data_port = self.data.getsockname()[1]
        self.control_port = self.control.getsockname()[1]

    def __enter__(self):
        for function in (self.serve_data, self.serve_control):
            thread = threading.Thread(target=function, daemon=True)
            thread.start()
            self.threads.append(thread)
        return self

    def __exit__(self, *args):
        self.done.set()
        for thread in self.threads:
            thread.join(timeout=6)
        self.data.close()
        self.control.close()
        if self.errors:
            raise self.errors[0]
        assert all(not thread.is_alive() for thread in self.threads)

    def accept(self, listener):
        while not self.done.is_set():
            try:
                return listener.accept()[0]
            except socket.timeout:
                pass
        return None

    def serve_control(self):
        try:
            while not self.done.is_set():
                connection = self.accept(self.control)
                if connection is None:
                    break
                with connection, connection.makefile('rb') as stream:
                    connection.settimeout(5)
                    while True:
                        command = stream.readline().decode().strip()
                        if not command:
                            break
                        if command == 'STATUS':
                            answer = f'OK rx=RX1 fs_hz={self.fs} bw_hz={self.bw} config_ready=1 rx_channels={self.channels}'
                        elif command.startswith(('SET_RX ', 'SET_RF ')):
                            first, bw = map(int, command.split()[1:])
                            channels=first if command.startswith('SET_RF ') else self.channels
                            fs=fs_for_bw(bw) if command.startswith('SET_RF ') else first
                            if self.busy or self.active.is_set():
                                self.busy = False
                                answer = 'ERR status=-16 operation=SET_RX rollback=0 config_ready=1'
                            elif self.failure:
                                answer = f'ERR status=-5 operation=SET_RX rollback={-5 if self.failure == "fatal" else 0} config_ready={0 if self.failure == "fatal" else 1}'
                            else:
                                try:
                                    validate_rx(fs, bw, channels)
                                except ValueError:
                                    answer='ERR status=-34 operation=SET_RF rollback=0 config_ready=1'
                                else:
                                    self.operations.append((fs, bw))
                                    self.fs, self.bw, self.channels = fs+self.readback_delta, bw, channels
                                    answer = f'OK fs_hz={self.fs} bw_hz={bw} rx_channels={channels} config_ready=1'
                        else:
                            raise AssertionError(command)
                        connection.sendall((answer+'\n').encode())
        except BaseException as error:
            self.errors.append(error)

    def serve_data(self):
        try:
            session = 0
            while not self.done.is_set():
                connection = self.accept(self.data)
                if connection is None:
                    break
                with connection:
                    session += 1
                    self.active.set()
                    fs, bw, channels, sequence = self.fs, self.bw, self.channels, 0
                    try:
                        while not self.done.is_set():
                            connection.sendall(packet(sequence, samples=128, session=session, fs=fs, bw=bw,channels=channels))
                            sequence += 1
                            time.sleep(.002)
                    except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
                        pass
                    finally:
                        self.active.clear()
        except BaseException as error:
            self.errors.append(error)


def wait_for(worker, condition):
    deadline = time.monotonic()+7
    while worker.is_alive() and time.monotonic() < deadline:
        if hasattr(worker, 'refresh'):
            worker.refresh()
        if condition():
            return
        time.sleep(.01)
    raise AssertionError(f'Receiver did not reach expected state: {worker.message}')


class SettingsTests(unittest.TestCase):
    def test_quantized_readback_over_network(self):
        with Board(readback_delta=-1) as board:
            reply,fs,bw=apply_rx('127.0.0.1',board.control_port,bw=4_000_000,channels=2)
            self.assertEqual((fs,bw),(5_119_999,4_000_000))
            worker=ContinuousWorker('127.0.0.1',board.data_port,board.control_port,
                                    seconds=.05,bw=4_000_000,channels=2)
            with contextlib.redirect_stdout(io.StringIO()):
                worker.run()
            self.assertFalse(worker.failed,worker.message)
            self.assertGreater(worker.blocks,0)
            self.assertEqual(worker.last_header.fs,5_119_999)
            self.assertEqual(worker.report()['capture_sessions'][0]['fs_hz'],5_119_999)

    def test_quantized_readback_preserves_actual_fs(self):
        from iq_stream import decode_header
        client=SnapshotClient.__new__(SnapshotClient)
        client.socket=Mock();client.socket.gettimeout.return_value=5
        for channels in (1,2):
            for nominal,bw in ((2_560_000,2_000_000),(5_120_000,4_000_000)):
                for delta in (-1,1):
                    actual=nominal+delta
                    validate_rx(actual,bw,channels,readback=True)
                    with self.assertRaises(ValueError):
                        validate_rx(actual,bw,channels)
                    with self.assertRaises(ValueError):
                        resolve_rx(actual,bw,channels=channels)
                    client.stream=io.BytesIO(f'OK fs_hz={actual} bw_hz={bw} rx_channels={channels} config_ready=1\n'.encode())
                    self.assertIn(f'fs_hz={actual}',client.set_profile(channels,bw))
                    header=decode_header(packet(channels=channels,fs=actual,bw=bw)[:64])
                    self.assertEqual(header.fs,actual)
                for delta in (-2,2):
                    with self.assertRaises(ValueError):
                        decode_header(packet(channels=channels,fs=nominal+delta,bw=bw)[:64])

    def test_two_rx_display_selection_and_shared_frames(self):
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        import multiprocessing as mp
        import numpy as np
        from iq_view import SnapshotView, Snapshot
        from iq_stream import SharedDisplayFrames
        fs,n=12_800_000,8192
        a=300*np.exp(2j*np.pi*1_000_000*np.arange(n)/fs)
        b=200*np.exp(-2j*np.pi*2_000_000*np.arange(n)/fs)
        frame=Snapshot(1,fs,10_000_000,2_400_000_000,np.column_stack((a.real,a.imag,b.real,b.imag)).astype('<i2'))
        shared=SharedDisplayFrames(mp.get_context('spawn'));shared.put_nowait(frame);copied=shared.get_nowait()
        self.assertEqual(copied.channels,2);np.testing.assert_array_equal(copied.iq,frame.iq)
        view=SnapshotView(None,continuous=True)
        try:
            view.draw_frame(copied)
            self.assertEqual((view.rx_mode,view.bw_box.text,view.fs_box.text),(2,'10','12.8'))
            self.assertTrue(view.plot_both)
            self.assertEqual(view.plot_choice.value_selected,'Plot Both')
            self.assertAlmostEqual(view.fft_line.get_xdata()[np.argmax(view.fft_line.get_ydata())],2401)
            self.assertAlmostEqual(view.fft_line2.get_xdata()[np.argmax(view.fft_line2.get_ydata())],2398)
            self.assertIs(view.fft_line.axes,view.fft_axes)
            self.assertIs(view.fft_line2.axes,view.fft_axes2)
            self.assertTrue(view.fft_axes2.get_visible())
            self.assertGreater(view.fft_axes.get_position().y0,view.fft_axes2.get_position().y1)
            self.assertAlmostEqual(view.fft_axes.get_position().height,view.fft_axes2.get_position().height)
            self.assertGreater(view.time_axes.get_position().y0,view.fft_axes.get_position().y1)
            self.assertEqual(view.fft_axes.get_xlim(),view.fft_axes2.get_xlim())
            self.assertEqual(view.fft_axes.get_ylim(),view.fft_axes2.get_ylim())
            self.assertIn('plot RX1+RX2',view.info.get_text())
            np.testing.assert_array_equal(view.i_line2.get_ydata(),frame.iq[:2048,2])
            np.testing.assert_array_equal(view.points2.get_offsets(),frame.iq[:4096,2:4])
            view.plot_choice.set_active(1)
            self.assertFalse(view.plot_both)
            self.assertAlmostEqual(view.fft_line.get_xdata()[np.argmax(view.fft_line.get_ydata())],2398)
            self.assertIn('plot RX2',view.info.get_text())
            self.assertFalse(view.fft_line2.get_visible())
            self.assertFalse(view.fft_axes2.get_visible())
            view.plot_choice.set_active(2)
            self.assertTrue(view.fft_line2.get_visible())
            self.assertTrue(view.fft_axes2.get_visible())
            # Remove DC on each channel independently without changing received samples.
            biased=Snapshot(2,fs,frame.bw_hz,frame.lo_hz,frame.iq+np.array([50,-30,-80,60],dtype='<i2'))
            view.draw_frame(biased)
            view.dc_toggle.set_active(0)
            for line in (view.fft_line,view.fft_line2):
                self.assertLess(line.get_ydata()[n//2],-60)
            np.testing.assert_array_equal(copied.iq,frame.iq)
            # Returning to 1RX hides RX2 and rejects an unavailable display choice.
            single=Snapshot(3,fs,frame.bw_hz,frame.lo_hz,frame.iq[:,:2])
            view.draw_frame(single)
            view.plot_choice.set_active(2)
            self.assertEqual(view.plot_choice.value_selected,'Plot RX1')
            self.assertFalse(view.plot_both)
            self.assertFalse(view.points2.get_visible())
            self.assertFalse(view.i_line2.get_visible())
            self.assertFalse(view.fft_axes2.get_visible())
            view.draw_frame(copied)
            self.assertTrue(view.plot_both)
            self.assertTrue(view.points2.get_visible())
        finally:
            plt.close(view.figure)
    def test_set_rx_reads_board_rx_mode_first(self):
        # SET_RX keeps the board's RX mode; a 2RX board must not be checked as 1RX.
        client = SnapshotClient.__new__(SnapshotClient)
        client.socket = Mock()
        client.socket.gettimeout.return_value = 5
        client.stream = io.BytesIO(
            b'OK rx=RX1+RX2 lo_hz=1000000000 fs_hz=25600000 bw_hz=20000000 rx_channels=2 config_ready=1\n'
            b'OK fs_hz=12800000 bw_hz=10000000 rx_channels=2 config_ready=1\n')
        client.set_rx(12_800_000, 10_000_000)
        sent = [call.args[0] for call in client.socket.sendall.call_args_list]
        self.assertEqual(sent, [b'STATUS\n', b'SET_RX 12800000 10000000\n'])
        self.assertEqual(client.status_channels, 2)

    def test_request_rx_checks_current_rx_mode(self):
        for receiver in (ContinuousWorker, ProcessReceiver):
            with self.subTest(receiver=receiver.__name__):
                worker = receiver('127.0.0.1', channels=2)
                with self.assertRaisesRegex(ValueError, '2RX RF BW'):
                    worker.request_rx(fs_for_bw(15_000_000), 15_000_000)

    def test_control_readback_is_required(self):
        client = SnapshotClient.__new__(SnapshotClient)
        client.socket = Mock()
        client.socket.gettimeout.return_value = 5
        client.status_channels = 1  # RX mode already read: only SET_RX replies follow.
        for response in (b'OK config_ready=1\n', b'OK fs_hz=12800000 bw_hz=9999999 config_ready=1\n',
                         b'OK fs_hz=12800000 bw_hz=10000000 config_ready=0\n', b'garbage\n'):
            client.stream = io.BytesIO(response)
            with self.subTest(response=response), self.assertRaises((ValueError, RuntimeError)):
                client.set_rx(12_800_000, 10_000_000)
        client.stream = io.BytesIO(b'OK config_ready=1\n')
        with self.assertRaises(ValueError):
            client.status()
        client.stream = io.BytesIO(b'ERR status=-5 operation=SET_RX rollback=0 config_ready=1\n')
        with self.assertRaises(RxConfigurationError) as error:
            client.set_rx(12_800_000, 10_000_000)
        self.assertTrue(error.exception.recoverable)

    def test_gui_units_and_reject_invalid_input_without_retuning(self):
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        from iq_view import SnapshotView, Snapshot, spectrum
        import numpy as np
        worker = Mock()
        worker.receive_MBps = 0.0
        worker.receive_1s_MBps = 0.0
        view = SnapshotView(worker, continuous=True)
        try:
            view.bw_box.set_val('5')
            self.assertEqual(view.fs_box.text, '6.4')
            view.change_rx()
            worker.request_profile.assert_called_once_with(1, 5_000_000)
            view.bw_box.set_val('0')
            view.change_rx()
            self.assertEqual(worker.request_profile.call_count, 1)
            self.assertIn('RF BW', view.message.get_text())
            view.bw_box.set_val('10')
            self.assertEqual(view.fs_box.text, '12.8')
            view.change_rx()
            worker.request_profile.assert_called_with(1, 10_000_000)
            view.bw_box.set_val('2')
            view.change_rx()
            worker.request_profile.assert_called_with(1, 2_000_000)
            view.bw_box.set_val('20');view.mode_choice.set_active(1)
            self.assertEqual((view.bw_box.text,view.fs_box.text),('10','12.8'))
            view.change_rx();worker.request_profile.assert_called_with(2,10_000_000)
            fs, n, offset = 12_800_000, 16384, 1_000_000
            tone = 600*np.exp(2j*np.pi*offset*np.arange(n)/fs)
            frame = Snapshot(1, fs, 10_000_000, 1_000_000_000, np.column_stack((tone.real, tone.imag)))
            view.draw_frame(frame)
            self.assertEqual(view.bw_box.text, '10')
            self.assertIn('BW span 12.8 MHz', view.info.get_text())
            self.assertIn('RF filter 10 MHz', view.info.get_text())
            self.assertEqual(frame.bw_hz, 10_000_000)  # Preserve actual readback in saved data.
            axis, db = spectrum(frame)
            self.assertAlmostEqual(axis[np.argmax(db)], 1001)
            self.assertAlmostEqual(axis[0], 993.6)
        finally:
            plt.close(view.figure)

    def test_ranges(self):
        for fs, bw in ((2_560_000, 2_000_000), (25_600_000, 20_000_000), (12_800_000, 10_000_000)):
            validate_rx(fs, bw)
        for fs, bw in ((2_559_999, 200_000), (25_600_001, 200_000), (12_800_000, 12_800_001),
                       (25_600_000, 25_600_000), (12_800_000, 9_999_999),
                       (12_800_000, 199_999), (float('nan'), 200_000)):
            with self.assertRaises(ValueError):
                validate_rx(fs, bw)

    def test_bw_only_derives_fs_and_busy_retry(self):
        with Board(busy=True) as board:
            response, fs, bw = apply_rx('127.0.0.1', board.control_port, bw=5_000_000)
            self.assertEqual((fs, bw), (6_400_000, 5_000_000))
            self.assertIn('config_ready=1', response)
            client = SnapshotClient('127.0.0.1', board.control_port)
            try:
                self.assertEqual(client.status(), (fs, bw))
            finally:
                client.close()
            self.assertEqual(board.operations, [(fs, bw)])

    def test_mode_limits_and_rate_ratio(self):
        for channels in (1,2):
            for bw in (2_000_000,5_000_000,10_000_000):
                self.assertEqual(resolve_rx(bw=bw,channels=channels),(fs_for_bw(bw),bw))
        self.assertEqual(resolve_rx(bw=20_000_000,channels=1),(25_600_000,20_000_000))
        with self.assertRaises(ValueError):
            resolve_rx(bw=10_000_001,channels=2)
        with self.assertRaises(ValueError):
            resolve_rx(fs=25_600_000,bw=5_000_000)

    def check_bw_sweep(self, receiver):
        with Board() as board:
            worker = receiver('127.0.0.1', board.data_port, board.control_port,
                              bw=20_000_000, channels=1)
            worker.start()
            try:
                wait_for(worker, lambda: worker.blocks >= 3)
                for channels,width in ((2,10_000_000),(2,5_000_000),(1,20_000_000)):
                    worker.request_profile(channels, width)
                    wait_for(worker, lambda: worker.last_header.bw == width and worker.last_header.channels == channels)
                    self.assertEqual(worker.last_header.fs, fs_for_bw(width))
                    self.assertEqual(worker.report()['target_MBps'], fs_for_bw(width)*4*channels/1e6)
            finally:
                worker.stop()
                worker.join(timeout=7)
            self.assertFalse(worker.failed, worker.message)
            self.assertEqual(board.operations, [(fs_for_bw(bw),bw) for bw in (20_000_000,10_000_000,5_000_000,20_000_000)])
            self.assertEqual([s['rx_channels'] for s in worker.report()['capture_sessions']],[1,2,2,1])

    def test_thread_bw_sweep_keeps_fs(self):
        self.check_bw_sweep(ContinuousWorker)

    def test_process_bw_sweep_keeps_fs(self):
        self.check_bw_sweep(ProcessReceiver)

    def check_change(self, receiver):
        with Board(busy=True) as board:
            worker = receiver('127.0.0.1', board.data_port, board.control_port,
                              fs=12_800_000, bw=10_000_000)
            worker.start()
            try:
                wait_for(worker, lambda: worker.blocks >= 3)
                with self.assertRaises(ValueError):
                    worker.request_rx(6_400_000, 10_000_000)
                worker.request_rx(6_400_000, 5_000_000)
                wait_for(worker, lambda: worker.sessions == 2 and worker.last_header.fs == 6_400_000)
            finally:
                worker.stop()
                worker.join(timeout=7)
            self.assertFalse(worker.failed, worker.message)
            self.assertEqual(worker.report()['target_MBps'], 25.6)
            self.assertEqual(board.operations, [(12_800_000, 10_000_000), (6_400_000, 5_000_000)])
            self.assertTrue(worker.report()['capture_sessions'][1]['intentional_gap_for_retune'])

    def test_thread_changes_settings_between_sessions(self):
        self.check_change(ContinuousWorker)

    def test_process_changes_settings_between_sessions(self):
        self.check_change(ProcessReceiver)

    def test_failed_change_restores_previous_profile(self):
        with Board(failure='rollback') as board:
            worker = ContinuousWorker('127.0.0.1', board.data_port, board.control_port)
            worker.start()
            try:
                wait_for(worker, lambda: worker.blocks >= 3)
                worker.request_rx(12_800_000, 10_000_000)
                wait_for(worker, lambda: worker.sessions == 2 and worker.last_header.session == 2)
            finally:
                worker.stop()
                worker.join(timeout=7)
            self.assertFalse(worker.failed, worker.message)
            self.assertIn('previous settings restored', worker.settings_error)
            self.assertEqual(worker.last_header.fs, 25_600_000)

    def test_failed_rollback_stops_capture(self):
        with Board(failure='fatal') as board:
            worker = ContinuousWorker('127.0.0.1', board.data_port, board.control_port)
            worker.start()
            wait_for(worker, lambda: worker.blocks >= 3)
            worker.request_rx(12_800_000, 10_000_000)
            worker.join(timeout=7)
            self.assertFalse(worker.is_alive())
            self.assertTrue(worker.failed)
            self.assertEqual(worker.sessions, 1)
            self.assertIn('config_ready=0', worker.message)

    def test_initial_rejected_settings_do_not_stream_another_profile(self):
        with Board(failure='rollback') as board:
            worker = ContinuousWorker('127.0.0.1', board.data_port, board.control_port,
                                      fs=12_800_000, bw=10_000_000)
            worker.start()
            worker.join(timeout=7)
            self.assertFalse(worker.is_alive())
            self.assertTrue(worker.failed)
            self.assertEqual(worker.sessions, 0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
