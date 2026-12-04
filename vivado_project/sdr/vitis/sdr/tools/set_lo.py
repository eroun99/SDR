"""TCP LO control client; frequencies are integer Hz."""
import argparse
import socket

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('host', help='Board IPv4 address, e.g. 192.168.10.2')
parser.add_argument('frequency', nargs='?', type=int, help='RX LO in Hz; omit for STATUS')
parser.add_argument('--port', type=int, default=5001)
args = parser.parse_args()
if args.frequency is not None and not 70_000_000 <= args.frequency <= 6_000_000_000:
    parser.error('frequency must be between 70000000 and 6000000000 Hz')
command = 'STATUS' if args.frequency is None else f'SET_LO {args.frequency}'
with socket.create_connection((args.host, args.port), timeout=5) as connection:
    connection.sendall((command + '\n').encode('ascii'))
    with connection.makefile('rb') as reply:
        response = reply.readline(512).decode('ascii').strip()
    if not response:
        raise SystemExit('Board closed without a response')
    print(response)
    if not response.startswith('OK '):
        raise SystemExit(1)
