"""BW-driven 1RX/2RX profiles: Fs = ceil(BW * 1.28), in integer Hz."""
FS_MIN_HZ = 2_560_000
FS_MAX_HZ = 25_600_000
BW_MIN_HZ = 2_000_000
BW_MAX_HZ = 20_000_000
FS_READBACK_TOLERANCE_HZ = 1


def max_bw(channels):
    if channels not in (1, 2):
        raise ValueError('RX channels must be 1 or 2')
    return 20_000_000 if channels == 1 else 10_000_000


def fs_for_bw(bw):
    return (bw * 32 + 24) // 25


def resolve_rx(fs=None, bw=None, current=None, channels=1):
    if bw is None:
        if fs is not None:
            bw = fs * 25 // 32
        elif current is not None:
            bw = current[1]
        else:
            raise ValueError('RF BW or current board settings are required')
    selected_fs = fs_for_bw(bw)
    if fs is not None and fs != selected_fs:
        raise ValueError(f'Fs must equal ceil(RF BW * 1.28) = {selected_fs} Hz')
    fs = selected_fs
    validate_rx(fs, bw, channels)
    return fs, bw


def mhz_text(hz):
    return f'{hz / 1e6:.6f}'.rstrip('0').rstrip('.')


def validate_rx(fs, bw, channels=1, *, readback=False):
    tolerance = FS_READBACK_TOLERANCE_HZ if readback else 0
    limit = max_bw(channels)
    if not isinstance(bw, int) or not BW_MIN_HZ <= bw <= limit:
        raise ValueError(f'{channels}RX RF BW must be between 2 and {limit / 1e6:g} MHz per channel')
    if not isinstance(fs, int) or not FS_MIN_HZ - tolerance <= fs <= FS_MAX_HZ + tolerance:
        raise ValueError('Fs must be between 2.56 and 25.6 MSPS')
    if abs(fs - fs_for_bw(bw)) > tolerance:
        raise ValueError(f'Fs must equal ceil(RF BW * 1.28) = {fs_for_bw(bw)} Hz')


def reply_fields(text):
    fields = {}
    for word in text.split()[1:]:
        if '=' not in word:
            raise ValueError(f'Invalid control reply: {text}')
        key, value = word.split('=', 1)
        if key in fields:
            raise ValueError(f'Duplicate control field: {key}')
        fields[key] = value
    return fields


class RxConfigurationError(RuntimeError):
    def __init__(self, response):
        self.response = response
        self.recoverable = reply_fields(response).get('config_ready') == '1'
        super().__init__(response)
