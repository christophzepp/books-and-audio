"""The real executor path is exercised without calling any server helper."""
from pathlib import Path
import tempfile
import datetime as dt
import unittest
from unittest.mock import patch, Mock
from zoneinfo import ZoneInfo
import host22
import host_profile40 as p
import host_activity40
import night36


def config():
    return dict(zone="Europe/Berlin",gid=1000,owner="",execution38=True,night36=True,watch36=True,compare_only40=True,
        resources="live40",approved=night36.approvals(),media_devices=[],guards=dict(backup="stacks-backup.service",
        snapraid="snapraid-guard.service",storage="storage-maintenance-retry.service"),
        locks=["/run/stacks-backup.lock","/run/lock/storage-maintenance.lock",
               "/run/lock/snapraid-guard.lock","/run/docker-layout-migration.lock"],
        night_report="/var/lib/media-nightly/active.json",backup_receipt="/var/lib/stacks-backup/last-success.json",
        stack_root="/opt/stacks",download_ports40={"sabnzbd":8000,"tidarr":8001},
        native_hashes40={name+".py":"a"*64 for name in ("runner","night_host","jellyfin_adapter",
                                                    "jellyfin_playback","audiobookshelf_playback")})


class Contract(unittest.TestCase):
    def setUp(self):
        self.base=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.execute=dict(config(),compare_only40=False,owner="3"*64)

    def test_explicit_mode_and_reviewed_template_contract(self):
        p.profile(config(),False)
        p.profile(self.execute,True)
        for config_,execute in ((config(),True),(self.execute,False),(dict(self.execute,owner=""),True),
                                (dict(config(),owner="a"*64),False),(dict(config(),locks=[]),False),
                                (dict(config(),watch36=False),False),(dict(config(),replacement=[]),False)):
            with self.assertRaises(ValueError):
                p.profile(config_,execute)
        invalid=config()
        invalid["approved"][0]["argv"]=["script"]
        with self.assertRaises(ValueError):
            p.profile(invalid,False)

    def test_real_request_uses_exact_owner_session_and_idle_protection(self):
        now=dt.datetime.now(ZoneInfo("Europe/Berlin"))
        night=str(now.date()-dt.timedelta(days=int(now.hour<12)))
        proof=dict(timestamp=now.timestamp(),timer_active=False,inflight=False,snapraid=False,
                   backup=False,storage=False,busy=[],free_gib=300)
        locks=[self.base/"a",self.base/"b"]
        for path in locks:
            path.touch()
        settings=dict(self.execute,locks=locks)
        bridge=p.NativeBridge(settings,self.base/"jobs",lambda cfg:dict(proof))
        name="neutarr_evening"
        job=host22.digest([night,name,1])
        request=dict(op="execute",task=name,attempt=1,night=night,minutes=1,deadline=now.timestamp()+60,
                     before=now.timestamp()+10,id=job,plan=settings["owner"],fingerprint=bridge.approved[name],
                     authority38=bridge.authority["session"])
        with patch.object(p,"native"),patch.object(p,"check_files"),patch.object(host22,"_run_media",return_value="done") as adapter, \
                patch.object(host22.threading,"Thread") as thread:
            thread.side_effect=lambda target,args,daemon:Mock(start=lambda:target(*args))
            for bad in (dict(id="f"*64),dict(plan="a"*64),dict(argv=["/bin/true"]),
                        dict(authority38="f"*32),dict(fingerprint="5"*64)):
                self.assertEqual(bridge.dispatch(dict(request,**bad)),{})
            adapter.assert_not_called()
            self.assertEqual(bridge.dispatch(request),{"state":"running"})
            self.assertEqual(bridge.dispatch(dict(op="result",id=job)),{"state":"done"})
            self.assertEqual(bridge.dispatch(request),{"state":"done"})
            adapter.assert_called_once()
            self.assertEqual(adapter.call_args.args[0]["id"],job)

    def test_compare_and_ownerless_paths_are_read_only(self):
        bridge=p.NativeBridge(config(),self.base/"jobs",lambda cfg:dict())
        self.assertTrue(bridge.snapshot()["compare_only40"])
        for action in ("execute","replacement","ntfy35","night36","result"):
            self.assertEqual(bridge.dispatch(dict(op=action,task="ta_metadata")),{})

    def test_native_locks_reject_other_writers_and_aliases(self):
        paths=[(self.base/name).resolve() for name in ('one','two')]
        for path in paths:
            path.touch()
        paths[1].chmod(0o666)
        with self.assertRaises(ValueError),host22.guards(paths,trusted=True):
            self.fail("Writable lock admitted")
        paths[1].chmod(0o600)
        (self.base/'alias').hardlink_to(paths[0])
        with self.assertRaises(ValueError),host22.guards(paths,trusted=True):
            self.fail("Hardlinked lock admitted")

    def test_unknown_download_state_prevents_search_only(self):
        players={k:Mock() for k in p.PLAYBACK}
        for player in players.values():
            player.read_sessions.return_value=[]
        monitor=p.Monitoring(players,{})
        monitor.update(dt.datetime(2026,1,1,22,tzinfo=p.ZONE).timestamp())
        self.assertEqual(monitor.sample["busy"],["downloads"])
        self.assertFalse(monitor.sample["heavy_busy"])
        self.assertEqual(monitor.sample["downloads40"],dict(tidarr="unknown",sabnzbd="unknown"))

    def test_only_real_device_activity_counts(self):
        mounts={"/mnt/disk1":"a1234567","/mnt/disk2":"a1234568"}
        raw={"/mnt/disk1":("a","8:1",1,2),"/mnt/disk2":("b","8:2",3,4)}
        after={"/mnt/disk1":("a","8:1",2,3),"/mnt/disk2":("b","8:2",3,4)}
        self.assertEqual(set(host_activity40.activity(mounts,raw,after).values()),{"running","unknown"})
        for changes in (("x","8:2",3,4),("b","8:2",0,4)):
            with self.assertRaises(ValueError):
                host_activity40.activity(mounts,raw,dict(after,**{"/mnt/disk2":changes}))
