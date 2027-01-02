"""Descriptive evidence from twelve short windows of an already decoded stream."""
import cmath
import math
import re
from collections import Counter

from music_audio import norm

N = 1024
WINDOW = [0.5 - 0.5 * math.cos(2 * math.pi * i / (N - 1)) for i in range(N)]
ROOTS = [cmath.exp(-2j * math.pi * i / N) for i in range(N // 2)]
ORDER = [int(f'{i:010b}'[::-1], 2) for i in range(N)]


def spectrum(values, rate):
    """Hann-windowed FFT. Require energy just below a sharp, sustained cutoff."""
    a = [WINDOW[i] * values[i] for i in ORDER]
    width = 2
    while width <= N:
        step = N // width
        for start in range(0, N, width):
            for i in range(width // 2):
                k = start + i
                t = a[k + width // 2] * ROOTS[i * step]
                a[k + width // 2] = a[k] - t
                a[k] += t
        width *= 2
    power = [abs(v) ** 2 for v in a[:N // 2]]
    total = sum(power)
    if total < 0.001:
        return None
    for hz in range(12000, 17501, 500):
        low, edge, high = (round(f * N / rate) for f in (hz - 1200, hz - 200, hz + 300))
        before = sum(power[low:edge])
        if before > total * 1e-5 and sum(power[high:]) < before * 1e-3:
            return hz
    return 0


class Sampler:
    """Observe the first channel without rereading a file or holding the full stream."""
    def __init__(self):
        self.offset = 0
        self.votes = []
        self.crest = []
        self.positions = None

    def feed(self, chunk, rate, channels, bits, length):
        if not (44100 <= rate <= 96000 and length >= 18):
            return
        size = bits // 8
        stride = channels * size
        if self.positions is None:
            self.positions = [int(rate * length * i / 13) * stride for i in range(1, 13)]
        while self.positions and self.positions[0] < self.offset + len(chunk):
            start = self.positions.pop(0) - self.offset
            if start < 0 or start + N * stride > len(chunk):
                continue
            values = [int.from_bytes(chunk[i:i + size], 'little', signed=True) / (1 << (bits - 1))
                      for i in range(start, start + N * stride, stride)]
            cutoff = spectrum(values, rate)
            if cutoff is not None:
                self.votes.append(cutoff)
                rms = math.sqrt(sum(x * x for x in values) / N)
                self.crest.append(20 * math.log10(max(map(abs, values)) / rms))
        self.offset += len(chunk)

    def report(self, tags):
        n = len(self.votes)
        result = dict(windows=n, state='inconclusive')
        if n < 6:
            return result
        result['crest_db'] = round(sum(self.crest) / n, 2)
        hz, count = Counter(self.votes).most_common(1)[0]
        if hz and count >= 0.75 * n:
            result.update(cutoff_hz=hz, hits=count)
            if tags.get('extension') == '.flac' or tags.get('bitrate', 0) >= 224000:
                result['state'] = 'suspect'
        else:
            result['state'] = 'no_pattern'
        return result


def compare(left, right, same):
    def describe(m):
        tags, checks = m['metadata'], m['checks']
        text = ' '.join(norm(tags.get(k)) for k in ('title', 'album'))
        label = re.search(r'\b(?:\d{4} )?(?:re-?master(?:ed)?|mono|stereo|remix|live)(?: \d{4})?\b', text)
        _, hz, bits, channels, _ = checks['stream40']
        return dict(recording=norm(tags.get('musicbrainz_trackid')), release=tags.get('musicbrainz_albumid'),
                    edition=label[0] if label else '', duration_ms=tags['duration_ms'], codec=tags.get('extension'),
                    rate=hz, bits=bits, channels=channels, bitrate=tags.get('bitrate'), analysis=checks.get('audio66', {}))
    a, b = describe(left), describe(right)
    delta = abs(a['duration_ms'] - b['duration_ms'])
    rec = 'unbekannt'
    if a['recording'] and b['recording']:
        rec = 'gleich' if a['recording'] == b['recording'] else 'abweichend'
    mastering = 'identisches PCM' if same else 'offen'
    if not same:
        ca, cb = (v['analysis'].get('crest_db') for v in (a, b))
        if a['edition'] != b['edition'] or a['channels'] != b['channels']:
            mastering = 'abweichende Fassungsangaben oder Kanäle'
        elif ca is not None and cb is not None and abs(ca - cb) >= 3:
            mastering = 'unterschiedliche Dynamik möglich'
    comparable = (delta <= 2000 and rec != 'abweichend' and (same or mastering == 'offen')
                  and all(v['analysis'].get('state') != 'suspect' for v in (a, b)))
    return dict(first=a, second=b, recording=rec, mastering=mastering, delta_ms=delta, comparable=comparable)
