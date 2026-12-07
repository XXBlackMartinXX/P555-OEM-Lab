"""Native Launcher3 catalog probe in a disposable API 30 guest.

Never changes the physical tablet, replaces the launcher, or grants widget
binding privileges to another app. This is a catalog/discovery gate, not a
widget placement or visual-fidelity qualification.
"""
import hashlib
import os
import re
import struct
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

HOME = "com.android.launcher3"
OEM = "com.nothing.launcher"
LABEL = "Nothing OEM clocks (test candidate)"
PROVIDERS = {
    "com.nothing.widget.collection.clock.DigitalClockWidgetProvider",
    "com.nothing.widget.collection.clock.AnalogClockDateWeekWidgetProvider",
}

def require(condition, message):
    if not condition:
        raise RuntimeError(message)

def bounds(node):
    m = re.fullmatch(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", node.get("bounds", ""))
    if not m:
        return None
    a, b, c, d = map(int, m.groups())
    return (a, b, c, d) if 0 <= a < c <= 768 and 0 <= b < d <= 1024 else None

def center(rect):
    a, b, c, d = rect
    return ((a+c)//2, (b+d)//2)

def own_nodes(root):
    return [n for n in root.iter("node") if n.get("package") == HOME and bounds(n)]

def labels(node):
    return [node.get("text", "").strip(), node.get("content-desc", "").strip()]

def target(root, label):
    result = []
    for n in own_nodes(root):
        if any(s == label or (label == LABEL and s.startswith(label + ",")) for s in labels(n)):
            result.append(n)
    return result

def available_points(root):
    nodes = own_nodes(root)
    work = [n for n in nodes if n.get("resource-id", "").endswith(":id/workspace")]
    require(len(work) == 1, "native workspace accessibility node unavailable or ambiguous")
    workspace = work[0]
    a,b,c,d = bounds(workspace)
    blocked = []
    for n in workspace.iter("node"):
        if n is workspace or not bounds(n):
            continue
        if n.get("clickable") == "true" or any(labels(n)):
            blocked.append(bounds(n))
    result = []
    for y in range(b+48, d-96, 48):
        for x in range(a+48, c-48, 48):
            if not any(l-24 <= x <= r+24 and t-24 <= y <= bot+24 for l,t,r,bot in blocked):
                result.append((x,y))
    result.sort(key=lambda p: (abs(p[0]-(a+c)//2)+abs(p[1]-(b+d)//2),p))
    return result

def scroll_rect(root):
    candidates = []
    for n in own_nodes(root):
        if n.get("scrollable") == "true":
            a,b,c,d = bounds(n)
            if d-b > 180 and c-a > 100:
                candidates.append(((d-b)*(c-a),(a,b,c,d)))
    require(candidates, "native widget picker scroll container unavailable")
    return max(candidates)[1]

def provider_set(raw):
    return set(re.findall(r"com\.nothing\.launcher/(com\.nothing\.widget\.collection\.clock\.[A-Za-z0-9_]+WidgetProvider)", raw))

def self_test():
    root = ET.fromstring('''<hierarchy>
      <node package="com.android.launcher3" resource-id="com.android.launcher3:id/workspace" bounds="[0,0][768,800]">
        <node package="com.android.launcher3" clickable="true" text="Camera" bounds="[200,200][500,500]"/>
      </node>
      <node package="com.android.launcher3" text="Widgets" bounds="[10,800][200,850]"/>
      <node package="unrelated" text="Widgets" bounds="[20,850][100,900]"/>
      <node package="com.android.launcher3" scrollable="true" bounds="[0,100][768,900]"/>
    </hierarchy>''')
    assert len(target(root,"Widgets")) == 1
    assert center(bounds(target(root,"Widgets")[0])) == (105,825)
    assert all(not (176 <= x <= 524 and 176 <= y <= 524) for x,y in available_points(root))
    assert scroll_rect(root) == (0,100,768,900)
    assert provider_set("com.nothing.launcher/com.nothing.widget.collection.clock.DigitalClockWidgetProvider") == {next(p for p in PROVIDERS if "Digital" in p)}
    assert not provider_set("com.example/com.nothing.widget.collection.clock.DigitalClockWidgetProvider")
    print("PASS: native-home selector, bounds, scroll and provider fixtures")

def run():
    require(os.environ.get("GITHUB_ACTIONS") == "true" and
            os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted",
            "disposable hosted guest required")
    adb = str(Path(os.environ["ANDROID_HOME"])/"platform-tools"/"adb")
    work = Path(os.environ["RUNNER_TEMP"])/"p555-oem-qualified"
    def e(*args, binary=False):
        return subprocess.check_output([adb,"-s","emulator-5554",*args], timeout=60,
                                       text=not binary)
    def shell(*args):
        return e("shell",*args).strip()
    require(shell("getprop","ro.build.version.sdk")=="30" and
            shell("getprop","ro.kernel.qemu")=="1" and
            shell("getprop","sys.boot_completed")=="1","wrong runtime")
    def resolve():
        response = shell("cmd","package","resolve-activity","--brief","--user","0",
                         "-a","android.intent.action.MAIN","-c","android.intent.category.HOME")
        matches = [x.strip() for x in response.splitlines() if x.strip().startswith(HOME+"/")]
        require(len(matches)==1,"expected native Launcher3 default home")
        return matches[0]
    original_home = resolve()
    subprocess.run(["sha256sum","-c","prepared.sha256"],cwd=work,check=True)
    require("Success" in e("install",str(work/"oem.apk")), "OEM test APK install failed")
    require(resolve() == original_home,"default home changed after OEM installation")
    require(provider_set(shell("dumpsys","appwidget")) == PROVIDERS,
            "exact original provider registry not established")
    print("PASS: unchanged Launcher3 home and both exact OEM widget providers registered")
    def focus():
        raw = shell("dumpsys","window")
        return any(HOME+"/" in line for line in raw.splitlines() if "mCurrentFocus" in line)
    def hierarchy():
        require(focus(),"native Launcher3 is not foreground")
        shell("uiautomator","dump","/data/local/tmp/p555-native-home.xml")
        return ET.fromstring(e("shell","cat","/data/local/tmp/p555-native-home.xml"))
    def home():
        shell("input","keyevent","3")
        for _ in range(20):
            if focus():
                time.sleep(1)
                return
            time.sleep(1)
        raise RuntimeError("native home did not gain focus")
    def tap(node):
        require(bounds(node),"target lacks verified bounds")
        x,y=center(bounds(node))
        shell("input","tap",str(x),str(y))
        time.sleep(1)
    home()
    opened=False
    for x,y in available_points(hierarchy())[:4]:
        shell("input","swipe",str(x),str(y),str(x),str(y),"1000")
        time.sleep(1)
        if focus():
            choices=target(hierarchy(),"Widgets")
            if len(choices)==1:
                tap(choices[0])
                opened=True
                break
        shell("input","keyevent","4")
        home()
    require(opened,"could not open native Widgets picker from verified empty workspace")
    print("PASS: native widget picker opened")
    found=False
    prior=set()
    for _ in range(12):
        root=hierarchy()
        choices=target(root,LABEL)
        if len(choices)==1:
            found=True
            break
        require(len(choices)==0,"ambiguous OEM widget catalog entry")
        snapshot=hashlib.sha256(ET.tostring(root)).hexdigest()
        require(snapshot not in prior,"widget picker scroll made no progress")
        prior.add(snapshot)
        a,b,c,d=scroll_rect(root)
        x=(a+c)//2
        shell("input","swipe",str(x),str(d-32),str(x),str(b+32),"450")
        time.sleep(1)
    require(found,"OEM clocks absent from native Launcher3 widget catalog")
    data=e("exec-out","screencap","-p",binary=True)
    require(len(data)>4096 and data[:8]==b"\x89PNG\r\n\x1a\n" and
            data[12:16]==b"IHDR" and struct.unpack(">II",data[16:24])==(768,1024),
            "catalog framebuffer invalid")
    print("PASS: genuine OEM app group visible in native Launcher3 widget catalog; screenshot SHA-256="+hashlib.sha256(data).hexdigest())
    require(resolve()==original_home,"default home changed during discovery")
    home()
    require("Success" in e("uninstall",OEM),"temporary OEM package removal failed")
    require(resolve()==original_home,"default home changed during cleanup")
    require(not provider_set(shell("dumpsys","appwidget")),"OEM providers remain after uninstall")
    print("PASS: catalog-only native home probe; no launcher replacement. Widget placement, visual fidelity and tablet acceptance remain unqualified.")

if __name__=="__main__":
    self_test()
    if sys.argv[1:] != ["--self-test"]:
        require(not sys.argv[1:],"unexpected arguments")
        run()
