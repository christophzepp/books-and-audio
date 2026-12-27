"""Adapted from Beets-Flask audio_peaks in library/audio.py (MIT, see LICENSE).
Bounded 15-second snippets. Use standard-library PCM handling and peak magnitude.
"""
import array
import sys


def audio_peaks(raw_samples):
    samples = array.array('h')
    samples.frombytes(raw_samples)
    if sys.byteorder=='big':
        samples.byteswap()
    window_size = 2056
    return [round(max(map(abs,samples[start:start+window_size]))/32768.0,4)
            for start in range(0,len(samples),window_size)]

