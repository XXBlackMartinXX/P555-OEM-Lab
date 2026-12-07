"""Inventory original resources without publishing assets or installing APKs.

The original three APKs are the exact previously identified 2022 Nothing
firmware files. Git blob identity and length are checked before inspection.
This report is not an overlay approval; matching names alone prove nothing.
"""
import argparse
import hashlib
import json
import re
import subprocess
import tempfile
import zipfile
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

BASE="https://dumps.tadiphone.dev/dumps/nothing/spacewar/plain/system_ext/priv-app"
BRANCH="qssi-user-12-SKQ1.211230.001-1657023912-release-keys"
DONORS={
    "SearchLauncherQuickStep":(23545730,"81dcfeda08202bf6fa23d31483e1521fa5e30db1","com.nothing.launcher","com.android.launcher3"),
    "Settings":(74081314,"7258ee01b52ecaebe307049361437a556f197bcd","com.android.settings","com.android.settings"),
    "SystemUI":(58857835,"cfa3a4ed29c5fbf639c661f2dc58027f6fc17bb0","com.android.systemui","com.android.systemui"),
}
def need(ok,msg):
    if not ok:raise RuntimeError(msg)
def identities(path):
    length=path.stat().st_size
    git=hashlib.sha1(("blob "+str(length)+"\0").encode())
    sha=hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda:f.read(1024*1024),b""):
            git.update(block);sha.update(block)
    return length,git.hexdigest(),sha.hexdigest()
def verify(path,key):
    length,git,sha=identities(path)
    need((length,git)==DONORS[key][:2],"donor identity mismatch: "+key)
    if key=="SearchLauncherQuickStep":
        need(sha=="2600b08224d2877ccf2b09ac84bebb1ce02374956a2ff1748817f69761506a1e","launcher SHA mismatch")
    return sha
def fetch(path,key):
    if path.is_file():
        return verify(path,key)
    with tempfile.TemporaryDirectory(prefix="oem-resource-",dir=path.parent) as d:
        p=Path(d)/"download.apk"
        url=BASE+"/"+key+"/"+key+".apk?h="+BRANCH
        subprocess.run(["curl","--fail","--silent","--show-error","--location","--proto","=https",
                        "--proto-redir","=https","--max-redirs","4","--connect-timeout","20",
                        "--max-time","180","--max-filesize",str(DONORS[key][0]),"--output",str(p),url],check=True,timeout=190)
        sha=verify(p,key);p.rename(path);return sha
def inventory(raw,apk):
    result={};current=None
    for line in raw.splitlines():
        match=re.match(r"^\s*resource\s+0x[0-9a-fA-F]{8}\s+(?:[^:\s]+:)?([a-zA-Z0-9_]+/[^\s]+)",line)
        if match:
            current=match.group(1)
            need(current not in result,"duplicate resource name")
            result[current]=[]
            continue
        if re.match(r"^\s*(?:Package|type)\s",line):
            current=None
        if current:
            m=re.match(r"^\s*\(([^)]*)\)\s+\(file\)\s+(res/\S+)",line)
            if m:
                result[current].append((m.group(1),m.group(2)))
    need(result,"empty aapt2 resource table")
    with zipfile.ZipFile(apk) as z:
        names=z.namelist();need(len(names)==len(set(names)) and z.testzip() is None,"invalid resource APK")
        files={}
        for name,variants in result.items():
            for config,path in variants:
                need(path in names,"compiled resource file missing: "+path)
                ext=Path(path).suffix.lower()
                if ext in (".png",".webp",".jpg",".jpeg",".ttf",".otf") and not path.lower().endswith(".9.png"):
                    data=z.read(path)
                    magic=(data.startswith(b"\x89PNG\r\n\x1a\n") if ext==".png" else
                           data.startswith(b"RIFF") and data[8:12]==b"WEBP" if ext==".webp" else
                           data.startswith(b"\xff\xd8") if ext in (".jpg",".jpeg") else
                           data[:4] in (b"\x00\x01\x00\x00",b"OTTO",b"true"))
                    need(magic,"resource magic mismatch")
                    files.setdefault(name,[]).append({"config":config,"format":ext,
                        "sha256":hashlib.sha256(data).hexdigest(),"size":len(data)})
    return result,files
def inspect(aapt,apk,package):
    badging=subprocess.check_output([str(aapt),"dump","badging",str(apk)],text=True,timeout=90)
    need(re.search(r"(?m)^package: name='"+re.escape(package)+"'",badging),"wrong package")
    raw=subprocess.check_output([str(aapt),"dump","resources",str(apk)],text=True,timeout=90)
    return inventory(raw,apk)
def audit_one(aapt,folder,recipient,key,allow_fetch):
    path=folder/(key+".apk")
    sha=fetch(path,key) if allow_fetch else verify(path,key)
    names,files=inspect(aapt,path,DONORS[key][2])
    report={"donor_sha256":sha,"resource_count":len(names),"raster_and_font_candidates":files,
            "state":"DONOR_INVENTORY_ONLY","overlay_approved":False}
    if recipient:
        target=recipient/(key+".apk")
        target_names,target_files=inspect(aapt,target,DONORS[key][3])
        report["recipient_sha256"]=identities(target)[2]
        report["matching_names"]=len(set(names)&set(target_names))
        matches=[]
        for name in sorted(set(files)&set(target_files)):
            for source in files[name]:
                for dest in target_files[name]:
                    if source["config"]==dest["config"] and source["format"]==dest["format"]:
                        matches.append({"name":name,"config":source["config"],"format":source["format"],
                                        "source_sha256":source["sha256"],"target_sha256":dest["sha256"],
                                        "same_bytes":source["sha256"]==dest["sha256"],
                                        "disposition":"REVIEW_GEOMETRY_CONTRAST_AND_OVERLAY_POLICY"})
        report["matching_file_variants"]=matches
        report["state"]="RECIPIENT_COMPARISON_ONLY"
    print("PASS: "+key+" verified; "+str(len(names))+" resource names; "+str(sum(map(len,files.values())))+" raster/font file variants; no overlay accepted",flush=True)
    return report
def self_test():
    with tempfile.TemporaryDirectory() as tmp:
        p=Path(tmp)/"fixture.apk"
        with zipfile.ZipFile(p,"x") as z:
            z.writestr("res/font/a.ttf",b"\x00\x01\x00\x00fixture")
            z.writestr("res/drawable/a.png",b"\x89PNG\r\n\x1a\nfixture")
            z.writestr("res/drawable/b.xml",b"compiled xml fixture")
        raw="""  resource 0x7f010001 font/a
    () (file) res/font/a.ttf
  resource 0x7f020001 drawable/a
    (mdpi) (file) res/drawable/a.png
  resource 0x7f020002 drawable/b
    () (file) res/drawable/b.xml
"""
        names,files=inventory(raw,p)
        assert set(names)=={"font/a","drawable/a","drawable/b"}
        assert set(files)=={"font/a","drawable/a"}
        assert files["drawable/a"][0]["config"]=="mdpi"
        try:inventory(raw.replace("res/font/a.ttf","res/font/missing.ttf"),p)
        except RuntimeError:pass
        else:raise AssertionError("missing source accepted")
        try:verify(p,"Settings")
        except RuntimeError:pass
        else:raise AssertionError("wrong donor accepted")
    print("PASS: resource inventory, provenance mismatch, missing file and XML exclusion fixtures")
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--self-test",action="store_true")
    p.add_argument("--fetch",action="store_true")
    for k in ("aapt2","donors","recipients","report"):p.add_argument("--"+k,type=Path)
    a=p.parse_args()
    if a.self_test:self_test();return
    need(all((a.aapt2,a.donors,a.report)) and a.donors.is_dir(),"explicit source paths required")
    need(not a.report.exists(),"report already exists")
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures={key:pool.submit(audit_one,a.aapt2,a.donors,a.recipients,key,a.fetch) for key in DONORS}
        results={key:f.result() for key,f in futures.items()}
    with a.report.open("x",encoding="utf-8") as f:
        json.dump({"state":"RESOURCE_REVIEW_ONLY","components":results},f,indent=2,sort_keys=True)
    print("PASS: complete source inventory; XML dependencies, geometry and runtime overlay authorization remain unqualified")
if __name__=="__main__":main()
