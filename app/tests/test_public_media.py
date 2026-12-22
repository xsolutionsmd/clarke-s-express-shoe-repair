"""Test caching with the URLs a visitor actually gets from the built page."""
import re
from pathlib import Path

import pytest


@pytest.mark.skipif(not (Path(__file__).resolve().parents[1]/"dist/index.html").is_file(),
                    reason="Requires the Vite build from the integrated test image")
def test_cache_only_versioned_public_media(client):
    home = client.get('/')
    assert home.headers['Cache-Control'] == 'no-store'
    urls = set(re.findall(r'/(?:media|fonts)/[\w-]+\.(?:webp|png|woff2)[^ "]*', home.text))
    assert any('.webp' in url for url in urls) and any('.woff2' in url for url in urls)
    for url in urls:
        asset = client.get(url)
        assert asset.status_code == 200
        assert asset.cache_control.public and asset.cache_control.immutable
        assert 'Set-Cookie' not in asset.headers and 'Cookie' not in asset.vary
        original = url.split('?')[0]
        old = client.get(original)
        assert old.data == asset.data and old.cache_control.no_store
        assert client.get(original + '?v=stale').cache_control.no_store
    styles = re.findall(r'href="(/assets/[^"]+\.css)"', home.text)
    css = ''.join(client.get(url).text for url in styles)
    assert all(url in css for url in urls if '.woff2' in url)
    for path in ['/api/v1/bootstrap', '/admin/login', '/uploads/private.webp', '/media/missing.webp']:
        assert client.get(path + '?v=stale').cache_control.no_store
