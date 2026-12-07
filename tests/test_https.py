"""发布模板仅由 Caddy 提供 HTTPS 和反向代理，认证在应用中完成。"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


TEMPLATE = Path(__file__).resolve().parents[1] / 'deploy/egg-ledger.caddy'


class PublicSite(unittest.TestCase):
    def test_template_is_only_a_site_and_loopback_proxy(self):
        lines = [line.strip() for line in TEMPLATE.read_text().splitlines() if line.strip()]
        self.assertEqual(lines, ['ledger.example.com {', 'reverse_proxy 127.0.0.1:18765', '}'])

    def test_site_proxies_every_path_over_https(self):
        caddy = os.getenv('CADDY_BIN') or shutil.which('caddy')
        if not caddy:
            self.skipTest('站点配置验收需要 Caddy，或通过 CADDY_BIN 指定位置')
        with tempfile.TemporaryDirectory() as folder:
            compiled = subprocess.check_output([caddy, 'adapt', '--adapter', 'caddyfile', '--config',
                                                str(TEMPLATE), '--validate'],
                                               env=dict(os.environ, XDG_CONFIG_HOME=folder, XDG_DATA_HOME=folder))
        (server,) = json.loads(compiled)['apps']['http']['servers'].values()
        self.assertEqual(server['listen'], [':443'])
        (site,) = server['routes']
        self.assertEqual(site['match'], [{'host': ['ledger.example.com']}])
        (route,) = site['handle'][0]['routes']
        self.assertNotIn('match', route)
        (handler,) = route['handle']
        self.assertEqual(handler['handler'], 'reverse_proxy')
        self.assertEqual(handler['upstreams'], [{'dial': '127.0.0.1:18765'}])
