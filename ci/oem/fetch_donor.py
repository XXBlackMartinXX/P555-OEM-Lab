"""Fetch only the already validated donor. Never persist it in Git or artifacts."""
import hashlib
import subprocess
import sys
import tempfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit

SIZE = 23545730
DIGEST = "2600b08224d2877ccf2b09ac84bebb1ce02374956a2ff1748817f69761506a1e"
PRIMARY = "https://dumps.tadiphone.dev/dumps/nothing/spacewar/plain/system_ext/priv-app/SearchLauncherQuickStep/SearchLauncherQuickStep.apk?h=qssi-user-12-SKQ1.211230.001-1657023912-release-keys"
MIRROR = "https://www.apkmirror.com/apk/nothing-technology-limited/nothing-launcher-beta/nothing-launcher-beta-1-0-0-release/nothing-launcher-beta-1-0-0-2-android-apk-download/"

def verified(p):
    return p.is_file() and p.stat().st_size == SIZE and hashlib.sha256(p.read_bytes()).hexdigest() == DIGEST

def mirror_url(url):
    p = urlsplit(url)
    h = p.hostname or ""
    return p.scheme == "https" and not p.username and not p.password and p.port in (None,443) and (h == "apkmirror.com" or h.endswith(".apkmirror.com"))

class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links=[]
    def handle_starttag(self, tag, attrs):
        if tag == "a":
            a=dict(attrs)
            if a.get("href"):
                self.links.append(a)

def find_link(data, base, stage):
    parser=Links()
    parser.feed(data)
    matches=set()
    for a in parser.links:
        href=urljoin(base,a["href"])
        if not mirror_url(href):
            continue
        p=urlsplit(href)
        if stage == "landing":
            # Only the explicit public download link for this exact variant.
            ok=p.path.endswith("/nothing-launcher-beta-1-0-0-2-android-apk-download/download/") and "key=" in p.query
        else:
            # Only the normal download control, never challenge or ad links.
            ok=a.get("id","").lower()=="downloadbutton" or ("downloadbutton" in a.get("class","").lower().split() and "/download.php" in p.path)
        if ok:
            matches.add(href)
    if len(matches)!=1:
        raise RuntimeError("mirror did not expose exactly one normal download link")
    return matches.pop()

def get(url,p,limit,expected_mirror=False):
    result=subprocess.run(["curl","--fail","--silent","--show-error","--location",
        "--max-redirs","5","--connect-timeout","12","--max-time","75",
        "--max-filesize",str(limit),"--proto","=https","--proto-redir","=https",
        "--output",str(p),"--write-out","%{url_effective}",url],
        capture_output=True,text=True,timeout=85)
    if result.returncode != 0:
        raise RuntimeError("HTTP download failed (curl exit %s)" % result.returncode)
    final=result.stdout.strip()
    if expected_mirror and not mirror_url(final):
        raise RuntimeError("unexpected mirror redirect")
    if p.stat().st_size>limit:
        raise RuntimeError("response exceeds permitted size")
    return final

def fetch(output):
    if output.exists():
        if verified(output):
            print("PASS: existing ephemeral donor matches size and SHA-256")
            return
        raise RuntimeError("refusing to replace unexpected donor file")
    with tempfile.TemporaryDirectory(prefix="fetch-oem-",dir=output.parent) as d:
        d=Path(d)
        candidate=d/"download.apk"
        try:
            get(PRIMARY,candidate,SIZE)
            if not verified(candidate):
                raise RuntimeError("primary bytes differ from pinned donor")
            candidate.replace(output)
            print("PASS: primary donor SHA-256 and size verified")
            return
        except (OSError,RuntimeError,subprocess.TimeoutExpired) as exc:
            print("Primary source unavailable:",str(exc),flush=True)
        try:
            a=d/"landing.html";b=d/"download.html"
            base=get(MIRROR,a,4000000,True)
            link=find_link(a.read_text(encoding="utf-8",errors="replace"),base,"landing")
            base=get(link,b,SIZE,True)
            if verified(b):
                b.replace(output)
            else:
                if b.stat().st_size>4000000:
                    raise RuntimeError("mirror returned unexpected large response")
                link=find_link(b.read_text(encoding="utf-8",errors="replace"),base,"download")
                get(link,candidate,SIZE,True)
                if not verified(candidate):
                    raise RuntimeError("mirror bytes differ from pinned donor")
                candidate.replace(output)
            print("PASS: alternate donor SHA-256 and size verified")
        except (OSError,RuntimeError,subprocess.TimeoutExpired) as exc:
            raise RuntimeError("Both donor routes unavailable; no emulator run or substitute APK accepted: "+str(exc)) from None

def self_test():
    l=MIRROR+"download/?key=example"
    assert find_link('<a href="'+l+'">Download APK</a><a href="https://example.com/fake">ad</a>',MIRROR,"landing")==l
    assert find_link('<a id="downloadButton" href="/wp-content/themes/APKMirror/download.php?id=42">Download</a>',MIRROR,"download").startswith("https://www.apkmirror.com/")
    for html,stage in [('<a id="downloadButton" href="https://example.com/a">other</a>',"download"),('<html>Challenge</html>',"landing")]:
        try:find_link(html,MIRROR,stage)
        except RuntimeError:pass
        else:raise AssertionError("ambiguous or invalid download accepted")
    assert not mirror_url("https://apkmirror.com.example.org/a")
    print("PASS: donor-link parser fixtures; exact size/hash gate remains mandatory")

if __name__=="__main__":
    if sys.argv[1]=="--self-test":self_test()
    else:fetch(Path(sys.argv[1]))
