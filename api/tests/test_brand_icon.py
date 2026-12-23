"""The interface uses the approved TrailOne GPX Toolkit app icon, byte for byte.

Authority: nestrada88/trailone-brand-context,
brand/visual-identity/iconography/applications/trailone-gpx/
trailone.gpx.app-icon.release.v1.0.0.json (TRAILONE-GPX-APP-ICON-001 v1.0.0,
APPROVED; scope: TrailOne GPX Toolkit application icon master image). The release
approves only the byte-identical master, so no resized derivative is used.
"""

import hashlib
import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / 'frontend'
ICON = 'TRAILONE_GPX_APP_ICON_APPROVED_v1.0.0.png'
APPROVED_SHA256 = 'be19ff29cc63cf4e3615fb9613668334f086cb9a2d879a4bc004eaeefad7be38'


def test_icon_is_the_approved_master_byte_for_byte():
    data = (FRONTEND / 'public' / ICON).read_bytes()
    assert hashlib.sha256(data).hexdigest() == APPROVED_SHA256
    assert data[:8] == b'\x89PNG\r\n\x1a\n'
    assert int.from_bytes(data[16:20], 'big') == 1254 and int.from_bytes(data[20:24], 'big') == 1254


def test_favicon_uses_the_approved_icon():
    html = (FRONTEND / 'index.html').read_text(encoding='utf-8')
    icons = re.findall(r'<link[^>]+rel="icon"[^>]*>', html)
    assert icons == [f'<link rel="icon" type="image/png" href="/{ICON}" />']


def test_header_uses_the_approved_icon():
    app = (FRONTEND / 'src' / 'App.tsx').read_text(encoding='utf-8')
    sources = re.findall(r'<img [^>]*src="([^"]+)"', app)
    assert sources == [f'/{ICON}']


def test_no_unapproved_brand_images_remain():
    """The palette source images (T1001, T1004) and the unapproved monochrome badge
    are no longer shipped; the approved icon is the only image in public/."""
    images = sorted(p.name for p in (FRONTEND / 'public').iterdir() if p.suffix.lower() in {'.png', '.svg', '.ico', '.jpg', '.jpeg', '.webp'})
    assert images == [ICON]
