"""真实浏览器验收。需要本机 Chrome（或 CHROME_BIN）和支持 WebSocket 的 Node。"""
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import unittest
from datetime import date, timedelta

import auth
from app import make_server


class BrowserFlow(unittest.TestCase):
    def test_ledger_in_browser_and_restart(self):
        node = shutil.which('node')
        chrome = os.getenv('CHROME_BIN') or shutil.which('google-chrome') or shutil.which('chromium')
        if not chrome:
            chrome = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
        if not node or not Path(chrome).is_file():
            self.skipTest('本机需有 Chrome 与 Node 才能运行真实浏览器验收')
        if subprocess.run([node, '-e', 'process.exit(typeof WebSocket === "function" ? 0 : 1)']).returncode:
            self.skipTest('当前 Node 缺少 WebSocket')
        month_end = date.today().replace(day=1) - timedelta(days=1)
        script = Path(__file__).with_name('browser_flow.cjs')
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / 'sample.sqlite3'
            auth.init_user(db, 'clerk', 'browser-test-password')
            for stage in ('entry', 'restart', 'legacy'):
                if stage == 'legacy':
                    with sqlite3.connect(db) as fixture:
                        fixture.execute("""INSERT INTO docs(kind,date,posted_at,store_id,qty,value,amount,freight,detail)
                            VALUES ('return',?,?,1,3,0,0,0,'{"source":"纸单","delivery_id":null,"line_index":null}')""",
                            (month_end.isoformat(), month_end.isoformat()))
                server = make_server(db, 0)
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    call = subprocess.run([node, str(script), chrome, folder, str(server.server_port), stage,
                                           (month_end - timedelta(days=2)).isoformat(), month_end.isoformat(),
                                           date.today().isoformat()], text=True, capture_output=True, timeout=70)
                    self.assertEqual(call.returncode, 0, call.stdout + call.stderr)
                finally:
                    server.shutdown()
                    server.server_close()
                    thread.join()
