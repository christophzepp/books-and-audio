"""Black-box startup on a private loopback port with new, disposable state."""
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
import unittest

import requests
import dockge_init


class Runtime(unittest.TestCase):
    def test_isolated_startup_module_rpc_and_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for name in ("config","keys","state/control","web"):
                (root/name).mkdir(mode=0o700,parents=True)
            dockge_init.prepare(root/"config",root/"keys",root/"state")
            # Mount-equivalent shared control path. Do not symlink the private store.
            with socket.socket() as test:
                test.bind(("127.0.0.1",0))
                port=test.getsockname()[1]
            hook=root/"key"
            hook.write_text(secrets.token_hex(32))
            hook.chmod(0o600)
            env=dict(os.environ,ADMIN_STATE_DIR=str(root/"state"),ADMIN_PORT=str(port),
                     ADMIN_ALLOWED_HOSTS="127.0.0.1",ADMIN_HOST="127.0.0.1",ADMIN_COOKIE_SECURE="0",
                     ADMIN_KEY_FILE=str(root/"keys/secret.key"),BA22_CONFIG=str(root/"config/current"),
                     BA22_ROOT=str(root/"state/automation22"),BA22_STATE=str(root/"state"),
                     BOOK_PROGRESS_ADMIN_CONTROL="1",SERIES_STATE=str(root/"state/series-status"),
                     SERIES_SETTINGS=str(root/"state/series-control/settings.json"),SERIES_IMPORT_KEY_FILE="",
                     MUSIC_WEBHOOK_KEY_FILE=str(hook),BA22_HOST_SOCKET=str(root/"absent.sock"))
            origin=f"http://127.0.0.1:{port}"
            auth={"username":"testing","password":secrets.token_urlsafe(24)}
            for iteration in range(2):
                with requests.Session() as s:
                    s.trust_env=False
                    proc=subprocess.Popen([sys.executable,"runtime22.py"],env=env,stdout=subprocess.DEVNULL)
                    try:
                        for _ in range(100):
                            self.assertIsNone(proc.poll())
                            try:
                                if s.get(origin+"/health",timeout=1).ok:
                                    break
                            except requests.ConnectionError:
                                pass
                            time.sleep(.1)
                        self.assertEqual(s.get(origin+"/api/modules",timeout=2).status_code,401)
                        for script in re.findall(r'<script src="(/[^"]+)"',s.get(origin+"/",timeout=2).text):
                            self.assertEqual(s.get(origin+script,timeout=2).status_code,200,script)
                        r=s.get(origin+"/api/session",timeout=2).json()
                        self.assertEqual(r["initialized"],bool(iteration))
                        def post(path,body):
                            return s.post(origin+path,json=body,headers={"Origin":origin,
                                "X-CSRF-Token":s.cookies["sync_admin_csrf"]},timeout=3)
                        if iteration:
                            result=post("/api/login",auth)
                        else:
                            result=post("/api/setup",dict(auth,confirmation=auth["password"],
                                token=(root/"state/web-auth/setup-token").read_text().strip()))
                        self.assertEqual(result.status_code,200)
                        for _ in range(100):
                            status=s.get(origin+"/api/status",timeout=2).json()
                            self.assertIs(status.get("paused"), True)
                            if status.get("published_at"):
                                break
                            time.sleep(.1)
                        self.assertIn("published_at",status)
                        ids=[]
                        for module,action in (("maintenance22","status"), ("series22","status"),
                                              ("music22","status"), ("ai22","state"),
                                              ("music22","discovery_provider31_state"),
                                              ("music22","discovery_arr31_state"),
                                              ("music22","cleanup_care_plus_beets25_work31_status")):
                            job=dict(module=module,id=secrets.token_hex(16),action=action,payload={})
                            ids.append(job["id"])
                            self.assertEqual(s.post(origin+"/api/modules",json=job,timeout=2).status_code,403)
                            self.assertEqual(post("/api/modules",job).status_code,202)
                            self.assertEqual(post("/api/modules",job).status_code,202)
                        for job in ids:
                            for _ in range(75):
                                info=s.get(origin+"/api/modules/"+job,timeout=2).json()
                                if info["state"] not in ("queued","running"):
                                    break
                                time.sleep(.1)
                            self.assertEqual(info["state"],"done")
                        url=origin+"/api/music/webhook"
                        self.assertEqual(s.post(url,json={},timeout=2).status_code,403)
                        headers={"Authorization":"Bearer "+hook.read_text()}
                        event={"eventType":"ImportFailure","downloadId":"fixture"}
                        first=s.post(url,json=event,headers=headers,timeout=2)
                        self.assertEqual(first.status_code,202)
                        self.assertEqual(first.json(),s.post(url,json=event,headers=headers,timeout=2).json())
                        subprocess.run([sys.executable,"runtime22.py","--health"],env=env,check=True,timeout=18)
                    finally:
                        proc.terminate()
                        proc.wait(timeout=55)
