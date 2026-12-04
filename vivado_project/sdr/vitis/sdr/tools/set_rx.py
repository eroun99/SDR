"""Set RF BW and 1RX/2RX mode. Fs follows BW * 1.28; limits 20/10 MHz per channel."""
import argparse
from iq_control import SnapshotClient
from rf_settings import resolve_rx

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('host')
    parser.add_argument('--port', type=int, default=5001)
    parser.add_argument('--channels', type=int, choices=(1, 2))
    parser.add_argument('--fs', type=int, help='Optional Fs in Hz; must equal BW * 1.28')
    parser.add_argument('--bw', type=int, help='RF BW in Hz/channel: 1RX 2..20 MHz, 2RX 2..10 MHz')
    args = parser.parse_args()
    client = None
    try:
        client = SnapshotClient(args.host, args.port)
        if args.fs is not None or args.bw is not None or args.channels is not None:
            current = client.status() if args.channels is None or args.bw is None else None
            channels = args.channels if args.channels is not None else client.status_channels
            _, bw = resolve_rx(args.fs, args.bw, current=current, channels=channels)
            print(client.set_profile(channels, bw))
        fs, bw = client.status()
        print(client.status_response)
        print(f'CI16_payload_MBps={fs * 4 * client.status_channels / 1e6:g}')
        return 0
    except (OSError, ValueError, RuntimeError) as error:
        print(f'ERROR: {error}')
        return 1
    finally:
        if client is not None:
            client.close()


if __name__ == '__main__':
    raise SystemExit(main())
