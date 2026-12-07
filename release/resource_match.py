"""Read-only OEM artwork qualification for exact recipient APKs.

Only an explicitly public, actor-free overlay policy can advance. The API 30
guest is disposable; no package install, system write, policy bypass or
privileged app replacement is performed. A candidate is not an approved overlay.
"""
import argparse
import hashlib
import io
import json
import os
import re
import subprocess
import tempfile
import zipfile
from collections import Counter
from pathlib import Path

from resource_audit import DONORS, identities, inventory, need, verify

RASTER={".png",".webp",".jpg",".jpeg"}
def dump(aapt,mode,apk):
    return subprocess.check_output([str(aapt),"dump",mode,str(apk)],text=True,timeout=120)

def overlay_policy(raw):
    # Android aapt2 Debug::DumpOverlayable output contract.
    result={}
    group=actor=policy=None
    for line in raw.splitlines():
        line=line.strip()
        if not line:continue
        m=re.fullmatch(r'name="([^"]+)" actor="([^"]*)"',line)
        if m:
            group,actor=m.groups();policy=None;continue
        m=re.fullmatch(r'policies="([^"]*)"',line)
        if m:
            need(group is not None,"policy without group")
            policy=m.group(1);continue
        need(re.fullmatch(r"[a-zA-Z0-9_]+/[A-Za-z0-9_.]+",line)
             and group is not None and policy is not None,
             "unknown overlayable declaration format")
        need(line not in result,"duplicate overlayable declaration")
        result[line]=(group,actor,policy)
    return result

def config_values(raw):
    # Record ALL value rows, not just file-backed ones. A mixed scalar/XML
    # family must not be silently reduced to its raster subset.
    entries={};current=None
    for line in raw.splitlines():
        m=re.match(r"^\s*resource\s+0x[0-9a-fA-F]{8}\s+(?:[^:\s]+:)?([a-zA-Z0-9_]+/[^\s]+)",line)
        if m:
            current=m.group(1)
            need(current not in entries,"duplicate resource entry")
            entries[current]=[]
            continue
        if re.match(r"^\s*(?:Package|type)\s",line):
            current=None
        if current:
            m=re.match(r"^\s*\(([^)]*)\)\s+(.+)$",line)
            if m:entries[current].append(m.groups())
    return entries

def geometry(data):
    from PIL import Image,ImageStat
    with Image.open(io.BytesIO(data)) as im:
        need(0<im.width*im.height<=16777216,"raster dimensions outside bound")
        need(getattr(im,"n_frames",1)==1,"animated raster excluded")
        im.load()
        rgba=im.convert("RGBA")
        alpha=rgba.getchannel("A")
        mask=alpha.point(lambda value:255 if value else 0)
        visible=mask.getbbox()
        return {"size":list(im.size),"visible":list(visible) if visible else None,
                "alpha":alpha.getextrema()[0]<255,
                "luma":round(ImageStat.Stat(rgba.convert("L"),mask).mean[0],2) if visible else None}

def safe_config(q):
    return q in ("","default") or bool(re.fullmatch(
        r"(?:ldpi|mdpi|tvdpi|hdpi|xhdpi|xxhdpi|xxxhdpi|nodpi|anydpi)(?:-v(?:[1-9]|[12][0-9]|30))?",q))

def family(values,files):
    paths={}
    for q,v in values:
        m=re.fullmatch(r"\(file\)\s+(res/\S+)",v)
        if not m or not safe_config(q) or q in paths:return None
        paths[q]=m.group(1)
    records={r["config"]:r for r in files}
    if len(records)!=len(files) or not paths or paths.keys()!=records.keys():return None
    if not all(r["format"] in RASTER for r in records.values()):return None
    return paths,records

def disposition(name,source,target,src_files,dst_files,policy):
    if not re.fullmatch(r"(?:drawable|mipmap)/[a-z][a-z0-9_]*",name):return "not_simple_artwork"
    if not policy or policy[1] or policy[2]!="public":return "no_explicit_public_policy"
    left,right=family(source,src_files),family(target,dst_files)
    if not left or not right:return "incomplete_or_unsupported_raster_family"
    lp,lr=left;rp,rr=right
    if lp.keys()!=rp.keys():return "qualifier_sets_differ"
    if any(lr[q]["format"]!=rr[q]["format"] for q in lp):return "raster_format_differs"
    if all(lr[q]["sha256"]==rr[q]["sha256"] for q in lp):return "already_identical"
    return "inspect_geometry"

def inspect(aapt,apk,package):
    need(re.search(r"(?m)^package: name='"+re.escape(package)+"'",dump(aapt,"badging",apk)),
         "unexpected package")
    raw=dump(aapt,"resources",apk)
    names,files=inventory(raw,apk)
    return names,files,config_values(raw)

def compare_one(aapt,donor,target,key):
    source_hash=verify(donor,key)
    sn,sf,sv=inspect(aapt,donor,DONORS[key][2])
    tn,tf,tv=inspect(aapt,target,DONORS[key][3])
    policy=overlay_policy(dump(aapt,"overlayable",target))
    counts=Counter();accepted=[]
    with zipfile.ZipFile(donor) as ds,zipfile.ZipFile(target) as ts:
        for name in sorted(set(sf)&set(tf)):
            reason=disposition(name,sv[name],tv[name],sf[name],tf[name],policy.get(name))
            if reason!="inspect_geometry":
                counts[reason]+=1;continue
            lp,lr=family(sv[name],sf[name]);rp,rr=family(tv[name],tf[name])
            variants=[]
            for q in sorted(lp):
                source,target_bytes=ds.read(lp[q]),ts.read(rp[q])
                a,b=geometry(source),geometry(target_bytes)
                if not a["visible"] or a["size"]!=b["size"] or a["visible"]!=b["visible"] or a["alpha"]!=b["alpha"]:
                    reason="geometry_or_alpha_differs";break
                if abs(a["luma"]-b["luma"])>24:
                    reason="luminance_review_required";break
                variants.append({"config":q,"source_path":lp[q],"target_path":rp[q],
                    "source_sha256":lr[q]["sha256"],"target_sha256":rr[q]["sha256"],
                    "source_geometry":a,"target_geometry":b})
            else:
                reason="public_geometry_candidate"
                accepted.append({"name":name,"target_group":policy[name][0],"variants":variants})
            counts[reason]+=1
    result={"state":"TARGET_AUDIT_ONLY","donor_sha256":source_hash,"target_sha256":identities(target)[2],
            "shared_resource_names":len(set(sn)&set(tn)),"overlayable_declarations":len(policy),
            "dispositions":dict(counts),"candidates":accepted,"installation_approved":False}
    print(key+": "+str(result["shared_resource_names"])+" shared names; "+str(len(policy))+
          " overlayable declarations; "+str(len(accepted))+" geometry-screened public artwork candidates; "+
          json.dumps(dict(counts),sort_keys=True),flush=True)
    return result

def pull_target(adb,package,target):
    def guest(*args):
        return subprocess.check_output([str(adb),"-s","emulator-5554",*args],text=True,timeout=120).strip()
    paths=guest("shell","pm","path",package).splitlines()
    need(len(paths)==1 and re.fullmatch(r"package:/[A-Za-z0-9_./-]+\.apk",paths[0]),
         "missing or split target APK: "+package)
    path=paths[0].removeprefix("package:")
    before=guest("shell","sha256sum",path).split()[0]
    guest("pull",path,str(target))
    need(identities(target)[2]==before,"target transfer hash mismatch")
    return path,before

def run(a):
    need(a.aapt2 and a.donors and a.report and not a.report.exists(),"explicit inputs and fresh report required")
    if a.emulator:
        need(not a.recipients and os.environ.get("GITHUB_ACTIONS")=="true" and
             os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted","isolated hosted guest required")
        adb=Path(os.environ["ANDROID_HOME"])/"platform-tools/adb"
        def guest(*args):
            return subprocess.check_output([str(adb),"-s","emulator-5554",*args],text=True,timeout=120).strip()
        need(guest("shell","getprop","ro.kernel.qemu")=="1" and
             guest("shell","getprop","ro.build.version.sdk")=="30" and
             guest("shell","getprop","sys.boot_completed")=="1","wrong emulator")
        with tempfile.TemporaryDirectory(prefix="p555-recipient-",dir=a.report.parent) as d:
            folder=Path(d);results={}
            for key,info in DONORS.items():
                target=folder/(key+".apk")
                path,before=pull_target(adb,info[3],target)
                results[key]=compare_one(a.aapt2,a.donors/(key+".apk"),target,key)
                need(guest("shell","sha256sum",path).split()[0]==before,"recipient modified")
            state="EMULATOR_TARGET_AUDIT_ONLY"
    else:
        need(a.recipients and a.recipients.is_dir(),"existing local recipient exports required")
        results={key:compare_one(a.aapt2,a.donors/(key+".apk"),a.recipients/(key+".apk"),key) for key in DONORS}
        state="OFFLINE_TARGET_AUDIT_ONLY"
    with a.report.open("x",encoding="utf-8") as f:
        json.dump({"state":state,"components":results,"installation_approved":False},f,indent=2,sort_keys=True)
    print("PASS: recipient artwork and explicit overlay-policy audit; no APK installation or overlay activation",flush=True)

def self_test():
    from PIL import Image
    p=overlay_policy('name="Artwork" actor=""\n  policies="public"\n    drawable/test\n')
    assert p=={"drawable/test":("Artwork","","public")}
    assert not overlay_policy("")
    try:overlay_policy("unrecognized")
    except RuntimeError:pass
    else:raise AssertionError("unknown policy accepted")
    values=[("mdpi","(file) res/drawable-mdpi/test.png")]
    left=[{"config":"mdpi","format":".png","sha256":"a"*64}]
    right=[{"config":"mdpi","format":".png","sha256":"b"*64}]
    assert disposition("drawable/test",values,values,left,right,p["drawable/test"])=="inspect_geometry"
    assert disposition("drawable/test",values,values,left,right,("Artwork","","signature"))=="no_explicit_public_policy"
    assert disposition("drawable/test",values,values,left,right,("Artwork","actor://test","public"))=="no_explicit_public_policy"
    assert disposition("drawable/test",values,values,left,left,p["drawable/test"])=="already_identical"
    assert disposition("drawable/test",values+[("night","@drawable/foo")],values,left,right,p["drawable/test"])=="incomplete_or_unsupported_raster_family"
    assert not safe_config("../mdpi") and not safe_config("xhdpi-v31")
    raw="  resource 0x7f010001 drawable/test\n    (mdpi) (file) res/drawable-mdpi/test.png\n    (night) @drawable/foo\n"
    assert len(config_values(raw)["drawable/test"])==2
    im=Image.new("RGBA",(32,32),(255,255,255,0))
    im.paste((10,10,10,255),(4,4,28,28))
    buf=io.BytesIO();im.save(buf,format="PNG")
    assert geometry(buf.getvalue())=={"size":[32,32],"visible":[4,4,28,28],"alpha":True,"luma":10.0}
    print("PASS: overlay declaration, complete variant family, unsafe policy rejection and actual raster geometry fixtures")

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--self-test",action="store_true")
    p.add_argument("--emulator",action="store_true")
    for key in ("aapt2","donors","recipients","report"):p.add_argument("--"+key,type=Path)
    a=p.parse_args()
    if a.self_test:self_test()
    else:run(a)
if __name__=="__main__":main()
