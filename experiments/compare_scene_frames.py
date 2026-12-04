#!/usr/bin/env python3
"""Compare structures and lighting in local APK screenshots with approved camera views."""

import argparse
import json
from math import sqrt
from pathlib import Path

from PIL import Image, ImageOps, ImageStat


PATCH_SIZE = 32


def load_frame(path):
    with Image.open(path) as frame:
        return ImageOps.grayscale(frame)


def gradient_patch(frame, box):
    patch = frame.crop(box).resize((PATCH_SIZE, PATCH_SIZE), Image.Resampling.BOX)
    pixels = patch.tobytes()
    edges = []
    for row in range(PATCH_SIZE - 1):
        for column in range(PATCH_SIZE - 1):
            offset = row * PATCH_SIZE + column
            edges.extend((pixels[offset] - pixels[offset + 1], pixels[offset] - pixels[offset + PATCH_SIZE]))
    return edges, sqrt(sum(edge * edge for edge in edges))


def match_status(matches):
    recent = matches[-2:]
    if all(recent):
        return 'matched'
    return 'unstable' if any(recent) else 'mismatch'


def check_box(frame, box, label):
    left, top, right, bottom = box
    width, height = frame.size
    if not (0 <= left < right <= width and 0 <= top < bottom <= height):
        raise ValueError(f'Invalid region: {label}')


def score_region(reference, captures, view, offset):
    label, box, threshold = view['label'], view['box'], view['min_score']
    left, top, right, bottom = box
    width, height = reference.size
    check_box(reference, box, label)
    if not 0 < threshold <= 1:
        raise ValueError(f'Invalid score threshold: {label}')
    expected, expected_norm = gradient_patch(reference, box)
    if expected_norm / sqrt(len(expected)) < 3:
        raise ValueError(f'Insufficient structure in reference region: {label}')

    shifts = sorted({0, *range(-offset, offset + 1, 2)})
    boxes = [(left + x, top + y, right + x, bottom + y) for x in shifts for y in shifts
             if 0 <= left + x < right + x <= width and 0 <= top + y < bottom + y <= height]
    scores = []
    for frame in captures:
        correlations = []
        for shifted in boxes:
            observed, observed_norm = gradient_patch(frame, shifted)
            correlation = (sum(a * b for a, b in zip(expected, observed)) / (expected_norm * observed_norm)
                           if observed_norm else 0.0)
            correlations.append(correlation)
        scores.append(round(min(1.0, max(correlations)), 4))
    status = match_status([score >= threshold for score in scores])
    return {'label': label, 'scores': scores, 'min_score': threshold, 'status': status}


def compare_lighting(reference, captures, options):
    regions = options['regions']
    tolerance = options['max_luma_delta']
    if len(regions) < 2 or not 0 < tolerance <= 255:
        raise ValueError('Lighting needs at least two regions and a valid luminance tolerance')
    for region in regions:
        check_box(reference, region['box'], region['label'])

    def levels(frame):
        return [ImageStat.Stat(frame.crop(region['box'])).mean[0] for region in regions]

    expected = levels(reference)
    observations = []
    for frame in captures:
        measured = levels(frame)
        shifts = [observed / baseline for baseline, observed in zip(expected, measured) if baseline >= 8]
        if all(abs(a - b) <= tolerance for a, b in zip(expected, measured)):
            state = 'stable'
        elif len(shifts) >= 2 and max(shifts) - min(shifts) <= 0.06:
            state = 'uniform_brightness_shift'
        else:
            state = 'local_lighting_change'
        observations.append({'state': state, 'luma': [round(value, 2) for value in measured]})
    return {'label': 'lighting', 'regions': [region['label'] for region in regions],
            'reference_luma': [round(value, 2) for value in expected], 'max_luma_delta': tolerance,
            'observations': observations,
            'status': match_status([row['state'] != 'local_lighting_change' for row in observations])}


def compare(reference, captures, profile):
    if any(frame.size != reference.size for frame in captures):
        raise ValueError('Reference and observations need the same image dimensions')
    pixel_offset = profile.get('pixel_offset', 6)
    if not isinstance(pixel_offset, int) or not 0 <= pixel_offset <= 16:
        raise ValueError('pixel_offset must be an integer from 0 to 16')
    if not profile['regions']:
        raise ValueError('The profile needs at least one approved reference region')
    results = [score_region(reference, captures, region, pixel_offset) for region in profile['regions']]
    if 'lighting' in profile:
        results.append(compare_lighting(reference, captures, profile['lighting']))
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', type=Path, required=True)
    parser.add_argument('--reference', type=Path, required=True)
    parser.add_argument('--frames', type=Path, nargs='+', required=True, help='observations ordered by capture time')
    args = parser.parse_args()
    try:
        profile = json.loads(args.profile.read_text(encoding='utf-8'))
        results = compare(load_frame(args.reference), [load_frame(path) for path in args.frames], profile)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(2, f'{error}\n')
    print(json.dumps(results, ensure_ascii=False, indent=2))
    return int(any(result['status'] != 'matched' for result in results))


if __name__ == '__main__':
    raise SystemExit(main())
