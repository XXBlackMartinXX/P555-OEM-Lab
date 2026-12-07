"""Native Launcher3 widget placement and recovery tests in a disposable API 30 guest.

Never changes the physical tablet, replaces the launcher, clears launcher
data, or grants widget binding privileges to another app. No physical-device
or human visual-fidelity acceptance is implied.
"""
import hashlib
import io
from collections import Counter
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
        if n.get("clickable") == "true" or any(labels(n)) or n.get("class","").endswith("AppWidgetHostView"):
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
    placement_fixtures()


# Read real provider labels and image IDs from the pinned APK's resource
# table rather than inventing a widget name or relying on picker row order.
RESOURCE_LABELS = {
    "com.nothing.widget.collection.clock.AnalogClockDateWeekWidgetProvider": "7f1101cf",
    "com.nothing.widget.collection.clock.DigitalClockWidgetProvider": "7f1101d3",
}
IMAGE_IDS = {"7f0a00c4", "7f0a0301"}

def resources(raw):
    import json
    table = {}
    current = None
    for line in raw.splitlines():
        m = re.match(r"^\s*resource\s+0x([0-9a-fA-F]{8})\s+(?:[^:\s]+:)?([a-zA-Z0-9_]+/[^\s]+)", line)
        if m:
            current=m.group(1).lower()
            require(current not in table,"duplicate resource entry")
            table[current]={"name":m.group(2),"default":[]}
            continue
        if re.match(r"^\s*(?:Package|type)\s",line):
            current=None
        if current is not None:
            m=re.match(r'^\s*\((?:default)?\)\s+(?:\(string\)\s*)?("(?:\\.|[^"\\])*")\s*$',line)
            if m:
                table[current]["default"].append(json.loads(m.group(1)))
    labels_by_provider={}
    for provider,rid in RESOURCE_LABELS.items():
        require(rid in table and table[rid]["name"].startswith("string/"),"expected OEM label resource absent")
        values=table[rid]["default"]
        require(len(values)==1 and values[0].strip(),"default OEM label unavailable or ambiguous")
        labels_by_provider[provider]=values[0].strip()
    require(len(set(labels_by_provider.values()))==2,"OEM labels not unique")
    require(all(i in table and table[i]["name"].startswith("id/") for i in IMAGE_IDS),"expected OEM image IDs absent")
    return labels_by_provider,{OEM+":"+table[i]["name"] for i in IMAGE_IDS}

def bindings(raw):
    # API 30 AppWidgetServiceImpl.dumpWidget: parse its Widgets section,
    # not the Providers catalog or host summaries.
    match=re.search(r"(?ms)^Widgets:\s*\n(.*?)^Hosts:\s*$",raw)
    require(match is not None,"API 30 appwidget binding section unavailable")
    result={}
    for item in re.split(r"(?m)^\s*\[\d+\]\s+id=",match.group(1))[1:]:
        wid=re.match(r"(\d+)\s*\n",item)
        host=re.search(r"(?m)^\s*host=HostId\{user:0, app:\d+, hostId:\d+, pkg:([^}]+)\}",item)
        provider=re.search(r"(?m)^\s*provider=ProviderId\{user:0, app:\d+, cmp:ComponentInfo\{([^/}]+)/([^}]+)\}\}",item)
        if not (wid and host and provider):
            require(OEM+"/" not in item,"unrecognized OEM binding format")
            continue
        if provider.group(1)!=OEM:
            continue
        name=provider.group(2)
        if name.startswith("."):
            name=OEM+name
        require(name in PROVIDERS,"unexpected OEM binding")
        wid=int(wid.group(1))
        require(wid not in result,"duplicate binding ID")
        result[wid]=(host.group(1),name,bool(re.search(r"(?m)^\s*views=(?!null\s*$).+",item)))
    return result

def picker_preview(root, label):
    # Resolve a visible widget preview from its actual widget label and
    # shared cell. Reject accidental matches elsewhere in the picker.
    parents={child:parent for parent in root.iter() for child in parent}
    name_nodes=[n for n in own_nodes(root) if n.get("resource-id","").endswith(":id/widget_name")
                and label in labels(n)]
    previews=set()
    for node in name_nodes:
        cell=node
        for _ in range(5):
            cell=parents.get(cell)
            if cell is None:
                break
            matches=[n for n in cell.iter("node") if bounds(n) and n.get("package")==HOME and
                     n.get("resource-id","").endswith(":id/widget_preview")]
            if len(matches)==1:
                previews.add(bounds(matches[0]))
                break
            if len(matches)>1:
                break
    # Some Launcher3 variants expose the preview as a labeled node directly.
    for n in own_nodes(root):
        if n.get("resource-id","").endswith(":id/widget_preview") and any(
                x in (label,label+" widget") for x in labels(n)):
            previews.add(bounds(n))
    require(len(previews)<=1,"ambiguous native widget preview for "+label)
    return next(iter(previews),None)

def image_region(root,image_ids):
    regions=set()
    for n in root.iter("node"):
        if n.get("resource-id") not in image_ids or not bounds(n):
            continue
        if n.get("package") not in (HOME,OEM):
            continue
        a,b,c,d=bounds(n)
        if c-a>=32 and d-b>=32:
            regions.add((a,b,c,d))
    if not regions:
        return None
    ranked=sorted(regions,key=lambda r:(r[2]-r[0])*(r[3]-r[1]),reverse=True)
    if len(ranked)>1:
        # A widget can contain more than one image; choose the largest only
        # when its area uniquely identifies the rendering surface.
        area=lambda r:(r[2]-r[0])*(r[3]-r[1])
        require(area(ranked[0])>area(ranked[1]),"ambiguous native widget image region")
    return ranked[0]


def native_image_candidates(root, image_ids):
    """Keep exact resource IDs, allowing a Launcher3 host's own package prefix.

    RemoteViews inflation uses the provider's resources, but Android's
    accessibility layer can report the host package as the view package.
    An alias is accepted only for an actual ImageView under a single native
    AppWidgetHostView; arbitrary same-named launcher icons are not accepted.
    """
    parents={child:parent for parent in root.iter() for child in parent}
    accepted={}
    suffixes={s.partition(":")[2] for s in image_ids}
    for n in root.iter("node"):
        rect=bounds(n)
        if not rect or n.get("package") not in (HOME,OEM):
            continue
        a,b,c,d=rect
        if c-a<32 or d-b<32:
            continue
        rid=n.get("resource-id","")
        if rid in image_ids:
            accepted[rect]="exact-provider-image-id"
            continue
        if rid not in {HOME+":"+s for s in suffixes} or not n.get("class","").endswith("ImageView"):
            continue
        parent=parents.get(n)
        while parent is not None:
            if parent.get("package")==HOME and parent.get("class","").endswith("AppWidgetHostView"):
                host_rect=bounds(parent)
                if host_rect and host_rect[0]<=a<c<=host_rect[2] and host_rect[1]<=b<d<=host_rect[3]:
                    accepted[rect]="host-scoped-image-id-alias"
                break
            parent=parents.get(parent)
    return accepted

def diagnostic_fixtures():
    ids={OEM+":id/clock_image"}
    root=ET.fromstring('''<hierarchy>
      <node package="com.android.launcher3" class="android.widget.ImageView" resource-id="com.android.launcher3:id/clock_image" bounds="[0,0][50,50]"/>
      <node package="com.android.launcher3" class="com.android.launcher3.widget.LauncherAppWidgetHostView" bounds="[50,100][350,300]">
        <node package="com.android.launcher3" class="android.widget.ImageView" resource-id="com.android.launcher3:id/clock_image" bounds="[70,120][320,280]"/>
        <node package="com.nothing.launcher" class="android.widget.ImageView" resource-id="com.nothing.launcher:id/clock_image" bounds="[70,120][320,280]"/>
      </node>
    </hierarchy>''')
    found=native_image_candidates(root,ids)
    assert set(found)=={(70,120,320,280)}
    assert not native_image_candidates(ET.fromstring('<hierarchy><node package="com.android.launcher3" class="android.widget.ImageView" resource-id="com.android.launcher3:id/clock_image" bounds="[0,0][50,50]"/></hierarchy>'),ids)
    print("PASS: native host scoped resource-alias positive and negative fixtures")

def launcher_hosts(root):
    return {bounds(n) for n in own_nodes(root)
            if n.get("class","").endswith("LauncherAppWidgetHostView")}

def contains(outer,inner):
    return outer[0]<=inner[0]<inner[2]<=outer[2] and outer[1]<=inner[1]<inner[3]<=outer[3]

def overlaps(a,b):
    return min(a[2],b[2])>max(a[0],b[0]) and min(a[3],b[3])>max(a[1],b[1])

def host_regions(root,image_ids,hosts):
    candidates=native_image_candidates(root,image_ids)
    result={}
    for wid,host in hosts.items():
        scoped={r:mode for r,mode in candidates.items() if contains(host,r)}
        if not scoped:
            return None
        area=lambda r:(r[2]-r[0])*(r[3]-r[1])
        region=max(scoped,key=area)
        require(sum(area(r)==area(region) for r in scoped)==1,"ambiguous native host image surfaces")
        require(sum(contains(h,region) for h in hosts.values())==1,"image belongs to multiple widget hosts")
        result[wid]=(region,scoped[region])
    return result

def pair_fixtures():
    ids={OEM+":id/clock_image"}
    root=ET.fromstring('''<hierarchy>
      <node package="com.android.launcher3" class="android.appwidget.AppWidgetHostView" bounds="[0,0][768,200]"/>
      <node package="com.android.launcher3" class="com.android.launcher3.widget.LauncherAppWidgetHostView" bounds="[20,200][260,380]">
        <node package="com.nothing.launcher" class="android.widget.ImageView" resource-id="com.nothing.launcher:id/clock_image" bounds="[40,220][240,360]"/>
      </node>
      <node package="com.android.launcher3" class="com.android.launcher3.widget.LauncherAppWidgetHostView" bounds="[280,200][520,380]">
        <node package="com.android.launcher3" class="android.widget.ImageView" resource-id="com.android.launcher3:id/clock_image" bounds="[300,220][500,360]"/>
      </node></hierarchy>''')
    hosts={3:(20,200,260,380),4:(280,200,520,380)}
    assert launcher_hosts(root)==set(hosts.values())
    regions=host_regions(root,ids,hosts)
    assert regions[3][0]==(40,220,240,360) and regions[4][0]==(300,220,500,360)
    assert not overlaps(regions[3][0],regions[4][0])
    assert host_regions(root,ids,{3:(20,200,260,380),4:(530,200,750,380)}) is None
    try:
        host_regions(root,ids,{3:hosts[3],4:hosts[3]})
    except RuntimeError:
        pass
    else:
        raise AssertionError("ambiguous host association accepted")
    print("PASS: separate native widget host association, overlap and missing-image rejection fixtures")

def placement_fixtures():
    raw='''  resource 0x7f1101cf string/clock_a
    () "Analog clock"
  resource 0x7f1101d3 string/clock_d
    () "Digital clock"
  resource 0x7f0a00c4 id/clock_image
    () (id)
  resource 0x7f0a0301 id/clock_render
    () (id)
'''
    names,ids=resources(raw)
    assert len(names)==2 and ids=={OEM+":id/clock_image",OEM+":id/clock_render"}
    fixture='''Widgets:
  [0] id=7
    host=HostId{user:0, app:10045, hostId:1024, pkg:com.android.launcher3}
    provider=ProviderId{user:0, app:10060, cmp:ComponentInfo{com.nothing.launcher/com.nothing.widget.collection.clock.DigitalClockWidgetProvider}}
    host.callbacks=android.app.IAppWidgetHost$Stub$Proxy@abcd
    views=android.widget.RemoteViews@abcd
Hosts:
'''
    assert bindings(fixture)=={7:(HOME,next(x for x in PROVIDERS if "Digital" in x),True)}
    assert not bindings(fixture.replace(OEM+"/", "example.invalid/"))
    assert list(bindings(fixture.replace("android.widget.RemoteViews@abcd","null")).values())[0][2] is False
    root=ET.fromstring('''<hierarchy><node package="com.android.launcher3">
      <node package="com.android.launcher3" resource-id="com.android.launcher3:id/widget_preview" bounds="[30,200][220,350]" content-desc="Digital clock widget"/>
      <node package="com.android.launcher3" resource-id="com.android.launcher3:id/widget_name" bounds="[30,350][220,390]" text="Digital clock"/>
    </node><node package="com.android.launcher3" resource-id="com.nothing.launcher:id/clock_image" bounds="[10,40][110,140]"/></hierarchy>''')
    assert picker_preview(root,"Digital clock")== (30,200,220,350)
    assert image_region(root,ids)==(10,40,110,140)
    assert picker_preview(root,"Analog clock") is None
    print("PASS: native placement resource, binding and preview fixtures")
    diagnostic_fixtures()
    pair_fixtures()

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
    # Only this disposable emulator: prevent display timeout from invalidating
    # a multi-minute native-home observation. No physical-device writes.
    shell("settings","put","global","stay_on_while_plugged_in","7")
    shell("settings","put","system","screen_off_timeout","1800000")
    shell("input","keyevent","224")
    require(shell("settings","get","system","screen_off_timeout")=="1800000","emulator timeout not applied")
    shell("logcat","-c")
    placement=os.environ.get("P555_NATIVE_PLACEMENT")=="1"
    if placement:
        from PIL import Image
        aapt2=Path(os.environ["ANDROID_HOME"])/"build-tools"/"35.0.0"/"aapt2"
        provider_labels,image_ids=resources(subprocess.check_output([str(aapt2),"dump","resources",str(work/"oem.apk")],text=True,timeout=60))
        print("PASS: provider labels and rendering image IDs resolved from qualified OEM APK")
        help_result=subprocess.run([adb,"-s","emulator-5554","shell","input"],capture_output=True,text=True,timeout=30)
        require("draganddrop" in help_result.stdout+help_result.stderr,"API 30 draganddrop unavailable")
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
    def open_picker():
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
        return root,choices[0]
    def screenshot():
        data=e("exec-out","screencap","-p",binary=True)
        require(len(data)>4096 and data[:8]==b"\x89PNG\r\n\x1a\n" and
                data[12:16]==b"IHDR" and struct.unpack(">II",data[16:24])==(768,1024),
                "native framebuffer invalid")
        return data
    def scroll(root):
        a,b,c,d=scroll_rect(root)
        x=(a+c)//2
        shell("input","swipe",str(x),str(d-32),str(x),str(b+32),"450")
        time.sleep(1)
    def install_oem():
        require("Success" in e("install",str(work/"oem.apk")), "OEM test APK install failed")
        require(resolve()==original_home,"default home changed after OEM installation")
        require(provider_set(shell("dumpsys","appwidget"))==PROVIDERS,"provider registration failed")
    def uninstall_oem():
        home()
        require("Success" in e("uninstall",OEM),"temporary OEM package removal failed")
        require(resolve()==original_home,"default home changed during cleanup")
        require(not provider_set(shell("dumpsys","appwidget")),"OEM providers remain after uninstall")
        require(not bindings(shell("dumpsys","appwidget")),"OEM bindings remain after uninstall")
    def configure_if_required():
        raw=shell("dumpsys","window")
        active=[line for line in raw.splitlines() if "mCurrentFocus" in line]
        if not any(OEM+"/" in x and "DigitalClockConfigureActivity" in x for x in active):
            return False
        shell("uiautomator","dump","/data/local/tmp/p555-native-home.xml")
        root=ET.fromstring(e("shell","cat","/data/local/tmp/p555-native-home.xml"))
        title=[n for n in root.iter("node") if n.get("package")==OEM and
               n.get("text","").upper()=="CHOOSE A CLOCK STYLE"]
        style=[n for n in root.iter("node") if n.get("package")==OEM and
               n.get("resource-id")==OEM+":id/style1" and n.get("clickable")=="true" and
               n.get("enabled")=="true" and bounds(n)]
        require(len(title)==len(style)==1,"unexpected native widget configuration")
        tap(style[0])
        print("PASS: genuine digital clock configuration completed from Launcher3")
        return True
    def sample_widgets(expected,hosts,counts,observations):
        # Both image regions must be visible in one native-home hierarchy
        # and sampled from the very same framebuffer.
        if not focus():
            counts["not_foreground"]+=1
            return None
        if bindings(shell("dumpsys","appwidget"))!=expected:
            counts["binding_or_views_missing"]+=1
            return None
        root=hierarchy()
        if not focus():
            counts["lost_focus_during_dump"]+=1
            return None
        if not set(hosts.values()).issubset(launcher_hosts(root)):
            counts["native_host_geometry_changed"]+=1
            observations["current_launcher_hosts"]=sorted(launcher_hosts(root))
            return None
        regions=host_regions(root,image_ids,hosts)
        if regions is None:
            counts["no_verified_image_node"]+=1
            observations["node_types"]=dict(Counter(n.get("class","").split(".")[-1] for n in root.iter("node")))
            observations["current_launcher_hosts"]=sorted(launcher_hosts(root))
            observations["candidate_regions"]=list(native_image_candidates(root,image_ids))
            return None
        require(all(not overlaps(a[0],b[0]) for i,a in regions.items()
                    for j,b in regions.items() if i<j),"widget image regions overlap")
        data=screenshot()
        if not focus():
            counts["lost_focus_during_capture"]+=1
            return None
        if bindings(shell("dumpsys","appwidget"))!=expected:
            counts["binding_changed_during_capture"]+=1
            return None
        result={}
        with Image.open(io.BytesIO(data)) as frame:
            frame=frame.convert("RGB")
            for wid,(region,mode) in regions.items():
                pixels=frame.crop(region)
                palette=pixels.getcolors(maxcolors=65536)
                if palette is not None and len(palette)<2:
                    counts["uniform_image"]+=1
                    return None
                result[wid]=(region,hashlib.sha256(pixels.tobytes()).hexdigest())
        observations["regions"]={wid:value[0] for wid,value in regions.items()}
        observations["evidence"]={wid:value[1] for wid,value in regions.items()}
        counts["valid_joint_frame"]+=1
        return result
    def verify_updates(expected,hosts,scenario):
        first=None
        first_at=None
        counts=Counter()
        observations={}
        distinct={wid:set() for wid in expected}
        deadline=time.monotonic()+210
        passed=False
        while time.monotonic()<deadline:
            sample=sample_widgets(expected,hosts,counts,observations)
            if sample is not None:
                for wid,(_,digest) in sample.items():
                    distinct[wid].add(digest)
                if first is None:
                    first=sample
                    first_at=time.monotonic()
                else:
                    require(all(sample[wid][0]==first[wid][0] for wid in expected),
                            "native widget image bounds changed unexpectedly")
                    if time.monotonic()-first_at>=61 and all(sample[wid][1]!=first[wid][1] for wid in expected):
                        for wid in expected:
                            print("PASS: native Launcher3 rendered "+expected[wid][1]+" id="+str(wid)+
                                  " image="+str(sample[wid][0])+" live crop SHA-256="+sample[wid][1],flush=True)
                        passed=True
                        break
            time.sleep(2)
        observations["distinct_valid_crops"]={wid:len(v) for wid,v in distinct.items()}
        report_diagnostics(scenario,counts,observations)
        require(passed,"native widget joint visible-image/minute-update evidence incomplete: "+scenario)
    def report_diagnostics(provider,counts,observations):
        print("Native sample result:",provider,dict(counts),observations,flush=True)
        power=shell("dumpsys","power")
        for line in power.splitlines():
            if "mWakefulness=" in line or "Display Power: state=" in line:
                print(line.strip(),flush=True)
        # Inspect the real Android activity hierarchy to detect an accessibility
        # omission. Do not automatically treat these debug-only bounds as
        # screenshot coordinates or accept an unverified region.
        top=shell("dumpsys","activity","top")
        for line in top.splitlines():
            if "AppWidgetHostView{" in line or any("#"+rid in line.lower() for rid in IMAGE_IDS):
                match=re.search(r"([A-Za-z0-9_.$]+)\{[^}]*?(-?\d+,-?\d+--?\d+,-?\d+)",line)
                if match:
                    print("Native debug view:",match.group(1).split(".")[-1],match.group(2),flush=True)
        log=shell("logcat","-d","-t","350","-s","AndroidRuntime","AppWidgetServiceImpl","LauncherAppWidgetHostView")
        if log:
            print(log[:12000],flush=True)
    def place(provider,expected,hosts):
        require(bindings(shell("dumpsys","appwidget"))==expected,"unexpected preexisting OEM bindings")
        home()
        initial=hierarchy()
        baseline=launcher_hosts(initial)
        require(set(hosts.values()).issubset(baseline),"existing native host no longer visible")
        points=available_points(initial)
        if hosts:
            # Prefer space well away from the accepted existing widget.
            # No fixed screen coordinates and no launcher database edits.
            def distance(point):
                return min(abs(point[0]-center(h)[0])+abs(point[1]-center(h)[1]) for h in hosts.values())
            points=[(x,y) for x,y in points if all(
                not (a-84<=x<=c+84 and b-60<=y<=d+60) for a,b,c,d in hosts.values())]
            points.sort(key=distance,reverse=True)
        require(points,"no verified unoccupied native workspace point")
        drop_x,drop_y=points[0]
        root,group=open_picker()
        name=provider_labels[provider]
        preview=picker_preview(root,name)
        if preview is None:
            tap(group)
        seen=set()
        for _ in range(12):
            root=hierarchy()
            preview=picker_preview(root,name)
            if preview:
                break
            fingerprint=hashlib.sha256(ET.tostring(root)).hexdigest()
            require(fingerprint not in seen,"widget preview search stalled")
            seen.add(fingerprint)
            scroll(root)
        require(preview is not None,"native widget preview missing: "+name)
        x,y=center(preview)
        shell("input","draganddrop",str(x),str(y),str(drop_x),str(drop_y),"1600")
        configured=False
        selected=None
        host=None
        for _ in range(35):
            if not configured and configure_if_required():
                configured=True
            current=bindings(shell("dumpsys","appwidget"))
            require(all(current.get(wid)==value for wid,value in expected.items()),"existing OEM binding lost or changed")
            added={wid:v for wid,v in current.items() if wid not in expected}
            require(all(v[:2]==(HOME,provider) for v in added.values()),"unexpected host or provider after native placement")
            require(len(added)<=1,"duplicate new OEM widget bindings")
            if len(added)==1 and focus() and next(iter(added.values()))[2]:
                root=hierarchy()
                now=launcher_hosts(root)
                if baseline.issubset(now) and len(now-baseline)==1:
                    selected=next(iter(added))
                    host=next(iter(now-baseline))
                    break
            time.sleep(1)
        require(selected is not None and host is not None,
                "native placement did not establish a uniquely associated visible host")
        if "Digital" in provider:
            require(configured,"digital widget configuration was not observed")
        require(all(not overlaps(host,h) for h in hosts.values()),"new native widget overlaps existing host")
        expected[selected]=(HOME,provider,True)
        hosts[selected]=host
        print("PASS: native placement owns "+provider+" id="+str(selected)+" host="+str(host),flush=True)
        return selected

    if placement:
        scenario=os.environ.get("P555_NATIVE_SCENARIO","coexistence")
        require(scenario in ("coexistence","reinstall_recovery","signed_upgrade"),"unknown native scenario")
        digital=next(x for x in PROVIDERS if "Digital" in x)
        analog=next(x for x in PROVIDERS if "Analog" in x)
        expected={}
        hosts={}
        place(digital,expected,hosts)
        if scenario in ("coexistence","signed_upgrade"):
            # No uninstall between these placements. Accept only when
            # both providers own distinct bindings and update on one screen.
            place(analog,expected,hosts)
            verify_updates(expected,hosts,scenario)
            require(resolve()==original_home,"default launcher changed")
            if scenario=="signed_upgrade":
                # Test the new, owner-key-compatible version without uninstall,
                # downgrading, force-stopping Launcher3 or clearing any data.
                upgrade=work/"oem-upgrade.apk"
                require(upgrade.is_file(),"qualified upgrade APK missing")
                def version():
                    raw=shell("dumpsys","package",OEM)
                    m=re.search(r"\bversionCode=(\d+)\b",raw)
                    require(m is not None,"installed version unavailable")
                    return int(m.group(1))
                require(version()==100000,"unexpected initial version")
                require("Success" in e("install","-r",str(upgrade)),"same-key upgrade failed")
                require(version()==100001,"upgrade did not advance version")
                home()
                deadline=time.monotonic()+35
                while time.monotonic()<deadline:
                    if bindings(shell("dumpsys","appwidget"))==expected:
                        break
                    time.sleep(1)
                require(bindings(shell("dumpsys","appwidget"))==expected,"upgrade lost original native widget bindings")
                verify_updates(expected,hosts,"after_signed_upgrade")
                require(resolve()==original_home,"launcher changed after update")
                print("PASS: same-key version upgrade preserved both native widget IDs and live rendering")
            uninstall_oem()
            print("PASS: both OEM clocks coexist and update on the same native Launcher3 framebuffer")
        else:
            verify_updates(expected,hosts,"before_reinstall")
            uninstall_oem()
            # The two preceding runs failed after reinstall without a
            # launcher restart. Test this narrowly scoped recovery, not
            # a claimed root-cause repair. Never clear launcher data.
            require(shell("getprop","ro.kernel.qemu")=="1","not an emulator")
            shell("am","force-stop",HOME)
            home()
            require(resolve()==original_home,"launcher changed during restart")
            require(not bindings(shell("dumpsys","appwidget")),"OEM bindings persisted after uninstall")
            require(not launcher_hosts(hierarchy()) & set(hosts.values()),
                    "prior OEM host still visible after restart")
            install_oem()
            expected={}
            hosts={}
            place(analog,expected,hosts)
            verify_updates(expected,hosts,"after_reinstall_launcher_restart")
            uninstall_oem()
            print("PASS: native launcher restart recovery after OEM uninstall and reinstall")
        crashes=shell("logcat","-b","crash","-d")
        require(not re.search(r"com\.nothing\.launcher|com\.android\.launcher3",crashes),"native launcher or OEM crash detected")
        print("RELEASE HOLD: exact tablet launcher, physical hardware and human visual acceptance remain unqualified")
        return
    root,group=open_picker()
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
