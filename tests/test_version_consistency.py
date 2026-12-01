# -*- coding: utf-8 -*-
"""Version consistency across the files that declare it (release guard).

The version is written by hand in four places: `bl_info` in `__init__.py`,
`blender_manifest.toml`, the top heading of `CHANGELOG.md` and the README badge
plus download link. A release that bumps three of them ships an artifact whose
number disagrees with its own changelog, and Blender Extensions rejects a
version that already exists, so the drift is not cosmetic.

No Blender import and no network: the file is plain text parsing, so it also
runs outside Blender with any Python 3.
"""

import io
import os
import re
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(path):
    with io.open(path, 'r', encoding='utf-8') as handle:
        return handle.read()


def manifest_version():
    text = _read(os.path.join(ROOT, 'blender_manifest.toml'))
    match = re.search(r'(?m)^version\s*=\s*"(\d+\.\d+\.\d+)"', text)
    assert match, 'blender_manifest.toml has no version line'
    return match.group(1)


def bl_info_version():
    text = _read(os.path.join(ROOT, '__init__.py'))
    match = re.search(r'"version"\s*:\s*\((\d+)\s*,\s*(\d+)\s*,\s*(\d+)\)', text)
    assert match, 'bl_info in __init__.py has no version tuple'
    return '.'.join(match.groups())


def changelog_version():
    text = _read(os.path.join(ROOT, 'CHANGELOG.md'))
    match = re.search(r'(?m)^##\s+(\d+\.\d+\.\d+)\s', text)
    assert match, 'CHANGELOG.md has no release heading'
    return match.group(1)


def readme_text():
    return _read(os.path.join(ROOT, 'README.md'))


def test_manifest_matches_bl_info():
    assert manifest_version() == bl_info_version(), (
        'manifest says {0}, bl_info says {1}'.format(
            manifest_version(), bl_info_version()))


def test_changelog_heading_matches_manifest():
    assert changelog_version() == manifest_version(), (
        'CHANGELOG top heading is {0}, manifest is {1}'.format(
            changelog_version(), manifest_version()))


def test_readme_badge_matches_manifest():
    text = readme_text()
    match = re.search(r'badge/version-(\d+\.\d+\.\d+)-brightgreen', text)
    assert match, 'README has no version badge'
    assert match.group(1) == manifest_version(), (
        'README badge says {0}, manifest says {1}'.format(
            match.group(1), manifest_version()))


def test_readme_release_links_match_manifest():
    text = readme_text()
    version = manifest_version()
    tags = set(re.findall(r'releases/tag/v(\d+\.\d+\.\d+)', text))
    assert tags == {version}, (
        'README links release tags {0}, manifest says {1}'.format(
            sorted(tags), version))
    zips = set(re.findall(r'intelligent_uv-(\d+\.\d+\.\d+)\.zip', text))
    assert zips == {version}, (
        'README names ZIP versions {0}, manifest says {1}'.format(
            sorted(zips), version))


TESTS = (
    test_manifest_matches_bl_info,
    test_changelog_heading_matches_manifest,
    test_readme_badge_matches_manifest,
    test_readme_release_links_match_manifest,
)


if __name__ == '__main__':
    passed = failed = 0
    for test in TESTS:
        try:
            test()
            print('CHECK {0} OK'.format(test.__name__))
            passed += 1
        except Exception as exc:
            print('CHECK {0} FAIL {1}'.format(test.__name__, exc))
            traceback.print_exc()
            failed += 1
    print('RISULTATO passati={} falliti={} totale={}'.format(
        passed, failed, len(TESTS)))
