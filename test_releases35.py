"""Provider simulations only. HTTPS is replaced before every poll."""
from datetime import datetime, timezone
from email.utils import format_datetime
from io import BytesIO
import hashlib
import json
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import releases35 as mod


def digest(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


class Reply:
    def __init__(self, value=None, status=200, **headers):
        if not isinstance(value, bytes):
            value = json.dumps(value).encode("utf-8")
        self.body = BytesIO(value)
        self.status = status
        self.headers = headers

    def getheaders(self):
        return list(self.headers.items())

    def read1(self, size):
        return self.body.read(size)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass


def manifest(obj):
    raw = json.dumps({"schemaVersion": 2, **obj}).encode("utf-8")
    return digest(raw), Reply(raw, **{"Docker-Content-Digest": digest(raw)})


def release(name, key, **extra):
    return dict(tag_name=name, id=key, **extra)


def immich(name="v4.0.1", **changes):
    row = release(name, 37, draft=False, prerelease=False,
                  html_url=f"https://github.com/immich-app/immich/releases/tag/{name}")
    return dict(row, **changes)


def git(name, char):
    return dict(name=name, commit=dict(sha=char * 40))


def image(mark, **headers):
    return Reply(**{"Docker-Content-Digest": "sha256:" + mark * 64, **headers})


class Releases35(unittest.TestCase):
    def setUp(self):
        self.queue = []
        self.requests = []
        self.closed = []
        fixture = self

        class Connection:
            def __init__(self, host, timeout):
                self.host = host
                fixture.assertTrue(0 < timeout <= 7)

            def request(self, method, path, headers):
                fixture.requests.append((method, self.host, path, headers))
                fixture.assertTrue(path.startswith("/"))
                fixture.assertNotIn("Cookie", headers)
                fixture.assertEqual(headers["Accept-Encoding"], "identity")

            def getresponse(self):
                if not fixture.queue:
                    fixture.fail("Unexpected provider call")
                reply = fixture.queue.pop(0)
                if isinstance(reply, Exception):
                    raise reply
                return reply

            def close(self):
                fixture.closed.append(self.host)

        self.enterContext(patch.object(mod.http.client, "HTTPSConnection", Connection))

    def tearDown(self):
        self.assertEqual(len(self.closed), len(self.requests))
        self.assertFalse(self.queue)

    def github(self, *replies, previous=None, kind="github", pattern="v*", pre=False):
        self.queue.extend(replies)
        result = mod.poll(kind, "Example/Books", pattern, pre, previous, "github-secret")
        self.assertNotIn("github-secret", json.dumps(result))
        return result

    def image(self, *replies, previous=None, target="alpine", tag="latest"):
        self.queue.extend(replies)
        result = mod.poll("image", target, tag, False, previous, "github-secret")
        self.assertNotIn("github-secret", json.dumps([result, self.requests]))
        self.assertNotIn("registry-secret", json.dumps(result))
        return result

    def test_validation(self):
        for kind, good, pattern in [
            ("github", "A-b/c.d_1", "release/v[1-3].*"), ("tags","a/b",""),
            ("image","library/redis","latest"), ("image","ghcr.io/a/b/c","beta-2.0"),
            ("image","alpine",""), ("image","docker.io/ubuntu","23.10")]:
            self.assertIsNone(mod.validate(kind, good, pattern))
        for kind, bad, pattern in [
            ("other","x/y",""), ("image","example.org/ns/image","latest"),
            ("image","foo:local","latest"),("image","docker.io/library/image@sha256:a","latest"),
            ("image","ghcr.io/../../x","latest"),("image","ghcr.io/x","latest"),
            ("image","host:8080/a/b","latest"),("image","a/b","nightly*"),
            ("image","/image","latest"),("image","image","v\nBAD"),
            ("image","https://ghcr.io/image","latest"), ("github","a/..","*"),
            ("github","a/b?owner=bad","*"), ("tags","a/b/c","*"),
            ("github","x/y","*\r\nSECRET"), ("github","x/y","*"*80),
            ("tags",None,"*"), ("image","a/b",1)]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                mod.validate(kind,bad,pattern)

    def test_first_poll_release_filter_and_promotion(self):
        records = [release("v1",1),release("v2",2,draft=True),release("v3",3,prerelease=True),
                   release("other",4), release("v1",1)]
        old, events, details = self.github(Reply(records, ETag='"old"'))
        self.assertFalse(events)
        self.assertTrue(details["initial"])
        self.assertEqual(details["count"], 1)
        self.assertNotIn("v2", json.dumps(old))
        before = json.dumps(old)
        published = [release("v3",3),release("v2",2), release("v2",2), release("v1",1)]
        new, events, info = self.github(Reply(published), previous=old)
        self.assertEqual([x["message"].splitlines()[0] for x in events],["v3","v2"])
        self.assertTrue(all(x["priority"] == 3 and x["kind"] == "update" for x in events))
        self.assertEqual(info["latest"],"v3")
        self.assertEqual(json.dumps(old),before)
        replay = self.github(Reply(published), previous=old)[1]
        self.assertEqual(events,replay)
        self.assertFalse(self.github(Reply(published[::-1]), previous=new)[1])
        self.assertEqual(self.requests[0][:2],("GET","api.github.com"))
        self.assertIn("/repos/example/books/releases?", self.requests[0][2])
        self.assertEqual(self.requests[0][3]["Authorization"],"Bearer github-secret")

    def test_empty_baseline_and_filter_reset(self):
        baseline, _, _ = self.github(Reply([],ETag='"old"'),pre=True)
        record = release("v0-beta", 1, prerelease=True, body="private note", html_url="https://attacker")
        result = self.github(Reply([record]), previous=baseline, pre=True)
        self.assertEqual(len(result[1]),1)
        self.assertNotIn("attacker",json.dumps(result))
        self.assertNotIn("private note",json.dumps(result))
        first = self.github(Reply([record]), previous=baseline, pattern="v0-*", pre=True)
        self.assertFalse(first[1])
        self.assertTrue(first[2]["initial"])
        self.assertNotIn("If-None-Match",self.requests[-1][3])

    def test_git_tag_moves_and_url_escaping(self):
        first = self.github(Reply([git("release/v3#1","a")]), kind="tags", pattern="release/v[1-3]*")[0]
        self.assertIn("/tags?",self.requests[0][2])
        new, events, _ = self.github(Reply([git("release/v3#1","b"),git("v1","a")]), previous=first,
                                      kind="tags",pattern="release/v[1-3]*")
        self.assertEqual(len(events),1)
        self.assertIn("/tree/release%2Fv3%231",events[0]["message"])
        removed = self.github(Reply([]),previous=new,kind="tags",pattern="release/v[1-3]*")[0]
        self.assertFalse(self.github(Reply([git("release/v3#1","b")]), previous=removed,
                                     kind="tags",pattern="release/v[1-3]*")[1])

    def test_etags_and_independent_pages(self):
        links = '<https://attacker.invalid/whatever>; rel="next"'
        page1 = Reply([release("v2",2)],ETag='W/"a"',Link=links)
        page2 = Reply([release("v1",1)],etag='"b"')
        old = self.github(page1,page2)[0]
        new, events, _ = self.github(Reply(status=304),Reply([release("v1.1",3),release("v1",1)]),
                                     previous=json.loads(json.dumps(old)))
        self.assertEqual(len(events),1)
        self.assertEqual(self.requests[-1][3]["If-None-Match"],'"b"')
        self.assertEqual(self.requests[-2][3]["If-None-Match"],'W/"a"')
        self.assertTrue(all(r[1] == "api.github.com" for r in self.requests))
        self.assertTrue(self.requests[-1][2].endswith("page=2"))
        self.assertEqual(new["pages"][1]["etag"],"")
        self.assertEqual(old["pages"][0],new["pages"][0])

    def test_bounded_window_and_old_tail_not_announced_after_deletion(self):
        link = '<https://api.github.com/>; rel="next"'
        old, _, info = self.github(Reply([release("v3",3),release("v2",2)],Link=link),
                                   Reply([release("v1",1)],Link=link))
        self.assertTrue(info["truncated"])
        _, events, _ = self.github(Reply([release("v2",2)],Link=link),
                                   Reply([release("v1",1),release("v0",4)],Link=link),previous=old)
        self.assertFalse(events)

    def test_large_burst_has_one_remainder_summary(self):
        old = self.github(Reply([]))[0]
        records = [release(f"v{i}",i) for i in range(1,36)]
        new, events, info = self.github(Reply(records),previous=old)
        self.assertEqual(len(events),6)
        self.assertEqual(info["changed"],35)
        self.assertIn("30 weitere",events[-1]["message"])
        self.assertFalse(self.github(Reply(records), previous=new)[1])

    def test_rate_limit_retry_and_poll_interval(self):
        with patch.object(mod.time, "time", return_value=2000):
            when = format_datetime(datetime.fromtimestamp(2180, timezone.utc), usegmt=True)
            for status, headers, wait in [
                (429,{"Retry-After":"120"},120), (429,{},60),
                (403,{"X-RateLimit-Reset":"2600","X-RateLimit-Remaining":"0"},600),
                (503,{"Retry-After":when},180),
                (403,{"Retry-After":"malformed"},60)]:
                with self.subTest(status=status),self.assertRaises(mod.ReleaseError) as err:
                    self.github(Reply(status=status, **headers))
                self.assertEqual(err.exception.retry_after,wait)
            success = self.github(Reply([], **{"X-Poll-Interval":"120"}))
            self.assertEqual(success[2]["retry_after"],120)
            with self.assertRaises(mod.ReleaseError) as err:
                self.github(Reply([],Link='<https://api.github.com/>; rel="next"',
                                  **{"X-RateLimit-Remaining":"0","X-RateLimit-Reset":"2110"}))
            self.assertEqual(err.exception.retry_after,110)

    def test_redirect_invalid_metadata_and_timeout_no_error_leak(self):
        for reply in [Reply(b"private host",status=302,Location="https://private.invalid"),
                      Reply(status=304),Reply(b"{"),Reply({}),Reply([{"tag_name":"v1"}]),
                      Reply([release("v\nbad",1)]),Reply([release("v1",1,draft="false")]),
                      Reply([release("v1",1)]*101),Reply([], **{"Content-Length":"500"}),
                      Reply([], **{"Content-Encoding":"gzip"}),Reply(b"z"*(4*1024**2+1)),
                      Reply([], **{"Content-Length":"90000000"}),OSError("private host github-secret")]:
            with self.subTest(reply=reply),self.assertRaises(ValueError) as err:
                self.github(reply)
            self.assertNotIn("private",str(err.exception))
            self.assertNotIn("github-secret",str(err.exception))
        with self.assertRaises(ValueError):
            self.github(Reply([git("v1","X")]), kind="tags")

    def test_malformed_headers_not_reused(self):
        old = self.github(Reply([], ETag='"ab"\r\nInjected: 1'))[0]
        self.github(Reply([]), previous=old)
        self.assertNotIn("If-None-Match", self.requests[-1][3])
        with self.assertRaises(ValueError):
            mod.poll("github","test/one","",False,None,"secret\nnot-a-header")

    def test_registry_auth_hosts_and_no_blob_downloads(self):
        for target, host, auth, service, repo in [
            ("alpine","registry-1.docker.io","auth.docker.io","registry.docker.io","library/alpine"),
            ("docker.io/library/foo","registry-1.docker.io","auth.docker.io","registry.docker.io","library/foo"),
            ("lscr.io/linuxserver/sonarr","ghcr.io","ghcr.io","ghcr.io","linuxserver/sonarr"),
            ("docker.stirlingpdf.com/stirlingtools/stirling-pdf","registry-1.docker.io","auth.docker.io",
             "registry.docker.io","stirlingtools/stirling-pdf"),
            ("ghcr.io/a/b","ghcr.io","ghcr.io","ghcr.io","a/b")]:
            challenge = {'WWW-Authenticate':'Bearer realm="https://private.invalid/token"'}
            state, events, details = self.image(Reply(status=401,**challenge),
                Reply({"access_token":"registry-secret"}),image("1"),target=target)
            self.assertEqual(state["digest"],"sha256:"+"1"*64)
            self.assertFalse(events)
            self.assertTrue(details["initial"])
            first, grant, check = self.requests[-3:]
            self.assertEqual(first[:3],("HEAD",host,f"/v2/{repo}/manifests/latest"))
            self.assertEqual(grant[:2],("GET",auth))
            self.assertEqual(parse_qs(urlsplit(grant[2]).query),
                             {"scope":["repository:"+repo+":pull"],"service":[service]})
            self.assertNotIn("Authorization",grant[3])
            self.assertNotIn("Authorization",first[3])
            self.assertEqual(check[:3],first[:3])
            self.assertEqual(check[3]["Authorization"],"Bearer registry-secret")
            self.assertIn("image.index",check[3]["Accept"])
            self.assertIn("manifest.list",check[3]["Accept"])

    def test_tag_digest_changes_and_rollbacks(self):
        state = self.image(image("a",ETag='"initial"'))[0]
        new, events, _ = self.image(Reply(status=304), previous=state, target="docker.io/library/alpine")
        self.assertEqual(state,new)
        self.assertFalse(events)
        self.assertEqual(self.requests[-1][3]["If-None-Match"],'"initial"')
        ids = set()
        for mark in ("b","a","b"):
            state, events, details = self.image(image(mark),previous=state)
            self.assertEqual(len(events),1)
            ids.add(events[0]["id"])
            self.assertEqual(details["changed"],1)
            self.assertFalse(self.image(image(mark), previous=state)[1])
        self.assertEqual(len(ids),3)
        self.assertFalse(self.image(image("d"),previous=state,tag="dev")[1])

    def test_registry_fail_closed(self):
        for replies in [
            [Reply(status=301,Location="https://private.invalid")], [Reply(status=304)],
            [Reply(status=401),Reply({"token":"secret\nheader"})], [Reply(status=404)], [Reply({})],
            [Reply(status=401),Reply({"token":"tok"}),Reply(status=401)], [image("q")],
            [Reply(status=401),Reply(status=302,Location="https://private.invalid")]
        ]:
            with self.subTest(replies=replies),self.assertRaises(ValueError):
                self.image(*replies)
        self.assertTrue(all(r[2].startswith(("/token?","/v2/")) for r in self.requests))

    def stable(self, *pages, previous=None, target="alpine", tag="3.7"):
        self.queue.extend(Reply(dict(name="library/alpine", tags=page))
                          if type(page) is list else page for page in pages)
        result = mod.stable(target, tag, previous)
        self.assertNotIn("registry-secret", json.dumps(result))
        return result

    def test_strict_stable_version_scope(self):
        self.assertEqual(mod.version_tag("v1.23.4.0-ubuntu.24-LTS"), ((1,23,4,0),"v","-ubuntu.24-LTS"))
        for invalid in ("", "1", "latest", "1.2.3.4.5", "1.2-alpha", "1.2.3-bEtA.1",
                        "1.2.3.4-RC1", "1.2-dev", "1.2-alpine-nightly", "1.2-123", "v1.2rc1", None):
            with self.subTest(tag=invalid), self.assertRaises(ValueError):
                self.assertIsNone(mod.version_tag(invalid))
                self.stable(tag=invalid)
        self.assertFalse(self.requests)
        old, events, details = self.stable(
            ["v2.19-alpine","v2.9-alpine","v9.0","9.0-alpine","v8.0-Alpine","v9.0-alpine-dev",
             "v8.9-alpine-rc1","v5.0-alpine3.18","latest"], tag="v2.8-alpine")
        self.assertEqual(details["latest"],"v2.19-alpine")
        self.assertTrue(details["newer"] and details["initial"])
        self.assertFalse(events)
        self.assertTrue(self.stable(["3.9"],previous=old)[2]["initial"])

    def test_stable_first_observation_higher_only_and_retraction(self):
        old = self.stable(["3.7.0"])[0]
        self.assertFalse(self.stable(["3.7.0.0","3.6.1"], previous=old)[2]["newer"])
        fresh = ["3.7.1", "3.10.0.1", "3.10", "3.9"]
        high, events, details = self.stable(fresh,previous=old)
        self.assertEqual(details["latest"],"3.10.0.1")
        self.assertEqual(details["changed"],1)
        self.assertEqual(events[0]["kind"],"update")
        self.assertIn("3.10.0.1",events[0]["message"])
        self.assertEqual(events,self.stable(fresh[::-1],previous=old)[1])
        for tags in ([],["3.9"],["3.11-rc"],["3.10.0.1"],["3.010.00.01"]):
            result, events, _ = self.stable(tags,previous=high)
            self.assertEqual(result, high)
            self.assertFalse(events)
        wrong = dict(high, highest="3.11-beta")
        with self.assertRaises(ValueError):
            self.stable(previous=wrong)

    def test_stable_valid_ghcr_link_and_scoped_anonymous_auth(self):
        first = Reply({"name":"a/b","tags":["main","v3.7","nightly"]},
                      Link='</v2/a/b/tags/list?last=nightly&n=3>; rel="next"')
        last = Reply({"name":"a/b","tags":["v3.11","v3.9"]}, **{"X-Poll-Interval":"60"})
        _, events, details = self.stable(Reply(status=401),Reply({"token":"registry-secret"}),first,last,
                                         target="ghcr.io/a/b",tag="v3.7")
        self.assertFalse(events)
        self.assertEqual(details["count"],5)
        self.assertEqual(details["latest"],"v3.11")
        self.assertEqual(details["retry_after"],60)
        self.assertTrue(all(req[1]=="ghcr.io" for req in self.requests))
        self.assertEqual(self.requests[-1][2],"/v2/a/b/tags/list?n=3&last=nightly")
        self.assertEqual(self.requests[-1][3]["Authorization"],"Bearer registry-secret")
        self.assertNotIn("Authorization",self.requests[1][3])

    def test_large_immich_repositories_verify_stable_release_per_image(self):
        for component in ("immich-machine-learning", "immich-server"):
            target = "ghcr.io/immich-app/" + component
            with self.subTest(component=component):
                initial, events, details = self.stable(
                    Reply(immich()), Reply(status=401), Reply({"token": "registry-secret"}),
                    image("a"), target=target, tag="v4.0.1")
                self.assertEqual(self.requests[-4][:3],
                                 ("GET", "api.github.com", "/repos/immich-app/immich/releases/latest"))
                self.assertNotIn("Authorization", self.requests[-4][3])
                self.assertEqual(self.requests[-1][:3],
                                 ("HEAD", "ghcr.io", f"/v2/immich-app/{component}/manifests/v4.0.1"))
                self.assertEqual(self.requests[-1][3]["Authorization"], "Bearer registry-secret")
                self.assertEqual(details["project"], "immich-app/immich")
                self.assertEqual(details["digest"], "sha256:" + "a"*64)
                self.assertFalse(details["newer"] or events)
                updated, events, details = self.stable(Reply(immich("v4.1.0")), image("b"),
                                                       previous=initial, target=target, tag="v4.0.1")
                self.assertTrue(details["newer"])
                self.assertEqual(details["latest"], "v4.1.0")
                self.assertEqual(len(events), 1)
                self.assertEqual(self.requests[-1][2], f"/v2/immich-app/{component}/manifests/v4.1.0")
                self.assertFalse(self.stable(Reply(immich("v4.1.0")), image("b"),
                                             previous=updated, target=target, tag="v4.0.1")[1])
        self.assertFalse(any("/tags/list" in req[2] for req in self.requests))

    def test_only_exact_immich_images_and_release_shape_use_project(self):
        for repo, tag in [
                ("immich-app/immich-server", "v4.0.1-cuda"),
                ("immich-app/immich-machine-learning", "v4.0.1-openvino"),
                ("immich-app/immich-server", "4.0.1"),
                ("immich-app/immich-server", "v4.0"),
                ("immich-app/immich-server-copy", "v4.0.1"),
                ("someone/immich-server", "v4.0.1")]:
            with self.subTest(repo=repo, tag=tag):
                _, _, details = self.stable(Reply(dict(name=repo, tags=[tag])),
                                            target="ghcr.io/" + repo, tag=tag)
                self.assertNotIn("project", details)
                self.assertTrue(self.requests[-1][2].startswith(f"/v2/{repo}/tags/list?"))
        self.assertTrue(all(req[1] == "ghcr.io" for req in self.requests))

    def test_immich_rejects_unconfirmed_mismatched_and_unpublished_releases(self):
        target = "ghcr.io/immich-app/immich-server"
        baseline = self.stable(Reply(immich()), image("a"), target=target, tag="v4.0.1")[0]
        frozen = json.dumps(baseline)
        for row in (immich(prerelease=True), immich(draft=True), immich(html_url="https://invalid.example"),
                    immich("v4.0.2-rc1"), immich("4.1.1"), immich("v3.8.9"), immich("v4.1.1/other"),
                    immich("v4.1.2-cuda"), immich(id=True), {}, []):
            with self.subTest(row=row), self.assertRaises(mod.ReleaseError) as err:
                self.stable(Reply(row), previous=baseline, target=target, tag="v4.0.1")
            self.assertEqual(err.exception.provider, "github")
            self.assertEqual(self.requests[-1][1], "api.github.com")
        for reply in (Reply(status=404), Reply(status=304), Reply(status=200), image("z")):
            with self.subTest(status=reply.status), self.assertRaises(mod.ReleaseError) as err:
                self.stable(Reply(immich("v4.1.0")), reply, previous=baseline, target=target, tag="v4.0.1")
            self.assertEqual(err.exception.provider, "")
        self.assertEqual(json.dumps(baseline), frozen)

    def test_immich_limits_are_provider_scoped(self):
        opts = dict(target="ghcr.io/immich-app/immich-server", tag="v4.0.1")
        limited = Reply(status=429, **{"Retry-After": "120"})
        with self.assertRaises(mod.ReleaseError) as err:
            self.stable(limited, **opts)
        self.assertEqual((err.exception.provider, err.exception.retry_after), ("github", 120))
        with self.assertRaises(mod.ReleaseError) as err:
            self.stable(Reply(immich()), Reply(status=429, **{"Retry-After": "90"}), **opts)
        self.assertEqual((err.exception.provider, err.exception.retry_after), ("", 90))
        _, _, details = self.stable(Reply(immich(), **{"X-RateLimit-Remaining": "0"}),
                                    image("a", **{"X-Poll-Interval": "40"}), **opts)
        self.assertEqual(details["github_retry_after"], 60)
        self.assertEqual(details["retry_after"], 40)

    def test_stable_paging_without_link_and_empty_baseline(self):
        old, _, details = self.stable([])
        self.assertEqual(details["latest"],"")
        with patch.object(mod, "_TAG_PAGE", 2):
            _, events, details = self.stable(["3.7","3.9"],["3.10","3.11"],[],previous=old)
        self.assertEqual(len(events),1)
        self.assertEqual(details["latest"], "3.11")
        self.assertEqual(self.requests[-1][2],"/v2/library/alpine/tags/list?n=2&last=3.11")
        self.assertTrue(all(req[1]=="registry-1.docker.io" for req in self.requests))

    def test_stable_invalid_links_cannot_change_host_repo_or_cursor(self):
        for href in ("https://attacker.invalid/v2/library/alpine/tags/list?last=4.0",
                     "http://registry-1.docker.io/v2/library/alpine/tags/list?last=4.0",
                     "/v2/library/other/tags/list?last=4.0","?last=4.0&x=y","?last=4.1",
                     "?last=4.0&n=0","?last=4.0&last=4.0","?last=4.0&n=9999","https://[bad"):
            first = Reply(dict(name="library/alpine",tags=["4.0"]),Link=f'<{href}>; rel="next"')
            with self.subTest(href=href), self.assertRaisesRegex(ValueError,"Seitenwechsel"):
                self.stable(first)
        self.assertTrue(all(req[1]=="registry-1.docker.io" for req in self.requests))

    def test_stable_bounded_complete_lists_only(self):
        def linked():
            path = "https://registry-1.docker.io/v2/library/alpine/tags/list"
            return Reply(dict(name="library/alpine",tags=["4.0"]),Link=f'<{path}?last=4.0>; rel=next')

        old = self.stable(["3.7"])[0]
        frozen = json.dumps(old)
        for pages in ((linked(),["4.0"]),(["3.7","3.7"],), (["\nbad"],),
                      (Reply({"name":"other","tags":["5.0"]}),), (Reply({"name":"library/alpine"}),),
                      (linked(),Reply(status=302)),(linked(), Reply(status=401), Reply(status=404))):
            with self.subTest(pages=pages), self.assertRaises(ValueError):
                self.stable(*pages,previous=old)
        with patch.object(mod,"_TAG_PAGES",1), self.assertRaisesRegex(ValueError,"Prüflimit"):
            self.stable(linked(),previous=old)
        with patch.object(mod,"_TAG_LIMIT",1), self.assertRaisesRegex(ValueError,"Prüflimit"):
            self.stable(["3.7","4.1"],previous=old)
        with self.assertRaises(mod.ReleaseError) as err:
            self.stable(linked(),Reply(status=429,**{"Retry-After":"120"}),previous=old)
        self.assertEqual(err.exception.retry_after,120)
        self.assertEqual(frozen,json.dumps(old))

    def test_platform_manifest_digest_and_config_match(self):
        config = "sha256:"+"3"*64
        child, payload = manifest({"config":{"digest":config}})
        index, main = manifest({"manifests":[{"digest":child,"platform":{"os":"linux","architecture":"arm64"}}]})
        self.queue.extend([Reply(status=401),Reply({"token":"public"}),main,payload])
        result = mod.compare_image("ghcr.io/a/b","stable","linux","arm64",installed_id=config)
        self.assertEqual(result["digest"],index)
        self.assertFalse(result["changed"])
        self.assertEqual(result["platform_digest"],child)
        self.assertEqual(self.requests[-1][2],"/v2/a/b/manifests/"+child)
        self.assertTrue(all("/blobs/" not in r[2] for r in self.requests))

    def test_host_compares_containerd_index_and_platform_ids_and_classic_config(self):
        import ntfy_host35
        config = "sha256:" + "3" * 64
        stale = "sha256:" + "9" * 64
        child, payload = manifest({"config": {"digest": config}})
        index, main = manifest({"manifests": [{"digest": child, "platform": {"os": "linux", "architecture": "amd64"}}]})
        for local, repo_ids, expected in (
                (index, [index], False), (child, [child], False), (config, [index], False),
                (stale, [stale, index], True), (stale, [index], True)):
            with self.subTest(local=local, repo_ids=repo_ids):
                refs = json.dumps(["ghcr.io/a/b@" + d for d in repo_ids])
                def inspect(args, timeout):
                    return "\t".join((local, "linux", "amd64", "", refs))
                host = ntfy_host35.Observer({"ntfy35": {}}, run=inspect)
                row, = host._images({"app": (local, "ghcr.io/a/b:stable")})
                self.assertEqual(row["id"], "" if local in repo_ids else local)
                self.queue.extend(Reply(r.body.getvalue(), **r.headers) for r in (main, payload))
                result = mod.compare_image(row["target"], row["tag"], row["os"], row["architecture"],
                                           installed_id=row["id"], installed_digest=",".join(row["digests"]))
                self.assertIs(result["changed"], expected)

    def test_platform_ambiguity_and_checksum_mismatch(self):
        child, payload = manifest({"config":{"digest":"sha256:"+"3"*64}})
        entry = {"digest":child,"platform":{"os":"linux","architecture":"arm64"}}
        _, main = manifest({"manifests":[entry,entry]})
        self.queue.append(main)
        with self.assertRaisesRegex(ValueError,"eindeutig"):
            mod.compare_image("alpine","stable","linux","arm64",installed_digest=child)
        payload.headers["Docker-Content-Digest"] = "sha256:"+"4"*64
        self.queue.append(payload)
        with self.assertRaisesRegex(ValueError,"Digest"):
            mod.compare_image("alpine","stable","linux","arm64",installed_digest=child)

