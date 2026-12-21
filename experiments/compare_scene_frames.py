#!/usr/bin/env python3
"""Compare structures and lighting in local APK screenshots with approved camera views."""

import argparse
import json
from math import isclose, isfinite, sqrt
from pathlib import Path

from PIL import Image, ImageOps, ImageStat

PATCH_SIZE = 32
MIN_LUMA = 8


def load_frame(path):
    with Image.open(path) as frame:
        return ImageOps.grayscale(frame)


def load_observations(paths):
    """Reject repeated files while allowing separate captures of a static scene."""
    seen = set()
    frames = []
    for path in paths:
        stat = path.stat()
        identity = (stat.st_dev, stat.st_ino) if stat.st_ino else path.resolve()
        if identity in seen:
            raise ValueError('Capture frames must be distinct files')
        seen.add(identity)
        frames.append(load_frame(path))
    if not frames:
        raise ValueError('No capture frames')
    return frames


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
    if len(recent) < 2:
        return 'unstable'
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
    """Distinguish local lighting changes from a common brightness scale.

    Dark patches cannot give reliable ratios. Check their absolute residual
    against the scale measured on brighter patches instead.

    Args:
        reference: Grayscale reference frame.
        captures: Grayscale observations in chronological order.
        options: Regions and the permitted absolute luminance difference.

    Returns:
        Region measurements, individual classifications and the final status.
    """
    regions = options['regions']
    tolerance = options['max_luma_delta']
    if len(regions) < 2 or not 0 < tolerance <= 255:
        raise ValueError('Lighting needs at least two regions and a valid luminance tolerance')
    for region in regions:
        check_box(reference, region['box'], region['label'])

    def levels(frame):
        """Measure mean luminance in profile order."""
        return [ImageStat.Stat(frame.crop(region['box'])).mean[0] for region in regions]

    expected = levels(reference)
    observations = []
    for frame in captures:
        measured = levels(frame)
        shifts = [observed / baseline for baseline, observed in zip(expected, measured) if baseline >= MIN_LUMA]
        if max(measured) < MIN_LUMA <= max(expected):
            state = 'insufficient_light'
        elif all(abs(a - b) <= tolerance for a, b in zip(expected, measured)):
            state = 'stable'
        elif len(shifts) >= 2 and max(shifts) - min(shifts) <= 0.06:
            scale = sum(shifts) / len(shifts)
            shadows_match = all(abs(observed - baseline * scale) <= tolerance
                                for baseline, observed in zip(expected, measured) if baseline < MIN_LUMA)
            state = 'uniform_brightness_shift' if shadows_match else 'local_lighting_change'
        else:
            state = 'local_lighting_change'
        observations.append({'state': state, 'luma': [round(value, 2) for value in measured]})
    return {'label': 'lighting', 'regions': [region['label'] for region in regions],
            'reference_luma': [round(value, 2) for value in expected], 'max_luma_delta': tolerance,
            'observations': observations,
            'status': match_status([row['state'] in ('stable', 'uniform_brightness_shift') for row in observations])}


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


def compare_entry_timeline(reference, directory, capture, profile):
    if capture['class_id'] != profile['scene_class']:
        raise ValueError('Capture does not match the profile scene class')
    if not all(isclose(actual, expected, rel_tol=0, abs_tol=0.05)
               for actual, expected in zip(capture['entry'], profile['entry_xyz'], strict=True)):
        raise ValueError('Capture does not match the profile entry position')

    timeline = capture['entry_timeline']
    previous_end = 0
    paths = []
    for frame in timeline['frames']:
        start, end = frame['start_seconds'], frame['end_seconds']
        if not (previous_end <= start <= end and isfinite(end)):
            raise ValueError('Capture frames must have ordered time windows')
        paths.append(directory / frame['file'])
        previous_end = end
    regions = compare(reference, load_observations(paths), profile)
    structures = regions[:len(profile['regions'])]
    observations = [
        {**frame, 'matched': all(region['scores'][index] >= region['min_score'] for region in structures)}
        for index, frame in enumerate(timeline['frames'])
    ]
    unmatched = next((index for index in reversed(range(len(observations)))
                      if not observations[index]['matched']), -1)
    first_match = unmatched + 1
    visible = None
    if first_match + 1 < len(observations):
        visible = {
            'last_nonmatch_start_seconds': observations[unmatched]['start_seconds'] if unmatched >= 0 else None,
            'first_match_end_seconds': observations[first_match]['end_seconds'],
            'confirmation_end_seconds': observations[first_match + 1]['end_seconds'],
        }
    return {'relative_to': timeline['relative_to'], 'gles': capture.get('gles'), 'frames': observations,
            'regions': regions, 'visible_geometry': visible}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', type=Path, required=True)
    parser.add_argument('--reference', type=Path, required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--frames', type=Path, nargs='+', help='observations ordered by capture time')
    source.add_argument('--capture', type=Path, help='timed scene JSON from capture_global_map_views.py')
    args = parser.parse_args()
    try:
        profile = json.loads(args.profile.read_text(encoding='utf-8'))
        reference = load_frame(args.reference)
        if args.capture is not None:
            capture = json.loads(args.capture.read_text(encoding='utf-8'))
            report = compare_entry_timeline(reference, args.capture.parent, capture, profile)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return int(report['visible_geometry'] is None)
        results = compare(reference, load_observations(args.frames), profile)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(2, f'{error}\n')
    print(json.dumps(results, ensure_ascii=False, indent=2))
    return int(any(result['status'] != 'matched' for result in results))


if __name__ == '__main__':
    raise SystemExit(main())
