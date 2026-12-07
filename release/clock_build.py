"""Local-only, build-only clock candidate. Does not run adb or install anything.

Linux toolchain parity with the successful hosted API 30 build. The signing
key is supplied by its owner and is never generated, copied or uploaded by
this program. The resulting APK remains a held candidate.
"""
import argparse
import getpass
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
OEM=ROOT/"ci/oem"
PIN="2beb88cc73edae6e6565a1039fd5f92252e85741"
PACKAGE="com.nothing.launcher"
BASE=100000
LOCK={
    "Bootstrap.java":"762f78235e9f3584e53cd318744a7831bc41ba73",
    "archive_copy.py":"82b5d9cfb3cf238ec414687783b77165cc29a173",
    "build_candidate.py":"d23423f7b0331416a1051c09ad92c85fc937f9fc",
    "limit_bitmap.py":"e4f43cf610ef1b1e52738e1becb9e35b4f11cc89",
    "static_field.py":"8cc92de66226194e365e9b28ce021cc4039c20b7",
}
DONOR="2600b08224d2877ccf2b09ac84bebb1ce02374956a2ff1748817f69761506a1e"
BASE_MANIFEST="6e2881314da7077f56b6d06b6e80e37fdcf532b13be36378c76439afb19c4171"

def need(v,msg):
    if not v:
        raise RuntimeError(msg)
def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()
def blob(b):
    return hashlib.sha1(("blob "+str(len(b))+"\0").encode()+b).hexdigest()
def verify_sources():
    need(all(blob((OEM/name).read_bytes())==value for name,value in LOCK.items()),
         "qualified clock source differs from frozen revision")
def run(*args,env=None,capture=False):
    # Do not log command lines containing any secret; signing uses an env name,
    # not a password argument.
    r=subprocess.run([str(x) for x in args],cwd=ROOT,env=env,
                     stdout=subprocess.PIPE if capture else None,
                     stderr=subprocess.STDOUT if capture else None,text=True,timeout=240)
    need(r.returncode==0,Path(str(args[0])).name+" failed with exit "+str(r.returncode))
    return r.stdout if capture else ""
def package_version_format():
    # No shell interpolation: subprocess passes this exact argument.
    return "-f="+chr(36)+"{Version}"
def u32(b,p):
    return struct.unpack_from("<I",b,p)[0]
def versioned_manifest(raw,version):
    need(hashlib.sha256(raw).hexdigest()==BASE_MANIFEST,"unqualified base manifest")
    need(isinstance(version,int) and BASE<=version<=2100000000,"version outside approved range")
    need(struct.unpack_from("<HHI",raw,0)==(3,8,len(raw)),"invalid AXML header")
    p=8
    mapping=None
    offset=None
    while p<len(raw):
        typ,header,size=struct.unpack_from("<HHI",raw,p)
        need(8<=header<=size and p+size<=len(raw),"AXML bounds")
        if typ==0x180:
            need(header==8 and (size-header)%4==0,"invalid resource map")
            mapping=struct.unpack_from("<"+"I"*((size-header)//4),raw,p+header)
        if typ==0x102:
            need(mapping is not None and header==16,"manifest root structure changed")
            ext=p+16
            start,stride,count=struct.unpack_from("<HHH",raw,ext+8)
            need(start==20 and stride==20 and ext+start+count*stride<=p+size,
                 "manifest attribute bounds changed")
            matches=[]
            for i in range(count):
                q=ext+start+i*stride
                idx=u32(raw,q+4)
                if idx<len(mapping) and mapping[idx]==0x0101021b:
                    need(raw[q+12:q+16]==b"\x08\x00\x00\x10" and u32(raw,q+16)==BASE,
                         "unexpected versionCode value")
                    matches.append(q+16)
            need(len(matches)==1,"versionCode not unique")
            offset=matches[0]
            break
        p+=size
    need(offset is not None,"versionCode absent")
    out=bytearray(raw)
    struct.pack_into("<I",out,offset,version)
    need(out[:offset]==raw[:offset] and out[offset+4:]==raw[offset+4:],
         "unrelated manifest bytes changed")
    return bytes(out)
def signature_entry(n):
    return bool(re.fullmatch(r"META-INF/(?:[^/]+\.(?:SF|RSA|DSA|EC)|MANIFEST\.MF)",n,re.I))
def entries(path):
    with zipfile.ZipFile(path) as z:
        names=z.namelist()
        need(len(names)==len(set(names)) and z.testzip() is None,"invalid APK ZIP")
        return {n:hashlib.sha256(z.read(n)).hexdigest() for n in names if not signature_entry(n)}
def apply_version(src,dst,version,previous_version=BASE):
    from copy import copy
    need(type(version) is int and type(previous_version) is int and
         (version==previous_version+1 or version==previous_version==BASE),
         "only initial packaging or a one-step version update is supported")
    expected_before=frozen_manifest(previous_version)
    expected_after=frozen_manifest(version)
    original_digest=digest(src)
    a=entries(src)
    with zipfile.ZipFile(src) as z:
        need(z.read("AndroidManifest.xml")==expected_before,"unexpected prior binary manifest")
        retained=[i for i in z.infolist() if not signature_entry(i.filename)]
        with zipfile.ZipFile(dst,"x") as out:
            out.comment=z.comment
            for i in retained:
                data=expected_after if i.filename=="AndroidManifest.xml" else z.read(i)
                out.writestr(copy(i),data)
        with zipfile.ZipFile(dst) as out:
            need(out.testzip() is None,"repacked ZIP integrity failure")
            need(out.namelist()==[i.filename for i in retained],"repacked entry order or inventory changed")
            need(all(out.getinfo(i.filename).compress_type==i.compress_type for i in retained),
                 "repacked compression methods changed")
            need(not any(signature_entry(n) for n in out.namelist()),"stale signature entries retained")
            need(out.read("AndroidManifest.xml")==expected_after,"wrong repacked manifest")
    b=entries(dst)
    need(a.keys()==b.keys() and all(a[n]==b[n] for n in a if n!="AndroidManifest.xml"),
         "version-only edit changed payload")
    need(digest(src)==original_digest,"source APK changed during version update")
def verify_badging(badging,version):
    # AAPT2 changed the minimum SDK label in the newer manifest dumper.
    # Require one, and only one, exact minimum and target SDK declaration.
    packages=re.findall(r"(?m)^package: name='([^']+)' versionCode='([^']+)'",badging)
    minimum=re.findall(r"(?m)^(?:sdkVersion|minSdkVersion):'([^']+)'\s*$",badging)
    target=re.findall(r"(?m)^targetSdkVersion:'([^']+)'\s*$",badging)
    print("APK metadata:",packages,"minimum="+str(minimum),"target="+str(target),flush=True)
    need(packages==[(PACKAGE,str(version))],"package/version mismatch")
    need(minimum==["30"] and target==["29"],"qualified SDK metadata changed")
    need(not re.search(r"(?m)^uses-permission",badging),"unexpected requested permission")
    need(not re.search(r"(?m)^application-debuggable",badging),"candidate is debuggable")
def frozen_manifest(version):
    verify_sources()
    sys.path.insert(0,str(OEM))
    import build_candidate as base
    return versioned_manifest(base.metadata()["AndroidManifest.xml"],version)
def verify_manifest(apk,version):
    # Compare the signed binary manifest independently to frozen metadata.
    with zipfile.ZipFile(apk) as z:
        need(z.read("AndroidManifest.xml")==frozen_manifest(version),"signed binary manifest differs from qualified metadata")
def verify_signed(apk,bt,version,expected_entries):
    run(bt/"zipalign","-c","4",apk)
    cert=run(bt/"apksigner","verify","--verbose","--print-certs","--min-sdk-version","30",apk,capture=True)
    match=re.findall(r"(?im)^Signer #\d+ certificate SHA-256 digest:\s*([a-f0-9]{64})\s*$",cert)
    need(len(match)==1,"expected exactly one signing certificate")
    badging=run(bt/"aapt2","dump","badging",apk,capture=True)
    verify_badging(badging,version)
    verify_manifest(apk,version)
    need(entries(apk)==expected_entries,"signing changed APK payload")
    return match[0].lower()
def prior_receipt(path,version):
    obj=json.loads(path.read_text(encoding="utf-8"))
    need(obj.get("package")==PACKAGE and obj.get("clock_source_revision")==PIN,
         "prior receipt not from this qualified clock family")
    need(type(obj.get("version_code")) is int and obj["version_code"]+1==version,
         "only a one-step version increase is allowed")
    need(re.fullmatch(r"[a-f0-9]{64}",obj.get("signer_sha256","")),"invalid prior signer")
    prior=path.parent/"clock-candidate.apk"
    need(prior.is_file() and digest(prior)==obj.get("apk_sha256"),"prior candidate missing or changed")
    return obj
def self_test():
    verify_sources()
    prefix="package: name='com.nothing.launcher' versionCode='100000'\n"
    target="targetSdkVersion:'29'\n"
    for label in ("sdkVersion","minSdkVersion"):
        verify_badging(prefix+label+":'30'\n"+target,BASE)
    for invalid in (prefix+"minSdkVersion:'31'\n"+target,
                    prefix+"minSdkVersion:'30'\n"+target.replace("29","30"),
                    prefix+"sdkVersion:'30'\nminSdkVersion:'30'\n"+target,
                    prefix+target,
                    prefix+"minSdkVersion:'30'\n"+target+"uses-permission: name='android.permission.INTERNET'\n",
                    prefix+"minSdkVersion:'30'\n"+target+"application-debuggable\n"):
        try:verify_badging(invalid,BASE)
        except RuntimeError:pass
        else:raise AssertionError("unsafe SDK/permission metadata accepted")
    print("PASS: old/new AAPT2 SDK format and six negative metadata cases")
    if shutil.which("dpkg-query"):
        result=run("dpkg-query","-W",package_version_format(),"dpkg",capture=True).strip()
        need(re.fullmatch(r"[0-9][0-9A-Za-z.+:~\-]*",result),"dpkg formatter returned invalid version")
        print("PASS: live dpkg version formatter")
    sys.path.insert(0,str(OEM))
    import build_candidate as base
    raw=base.metadata()["AndroidManifest.xml"]
    need(versioned_manifest(raw,BASE)==raw,"base manifest changed")
    changed=versioned_manifest(raw,BASE+1)
    need(changed!=raw and len(changed)==len(raw),"version test failed")
    need(sum(a!=b for a,b in zip(changed,raw))==1,"unexpected version delta")
    for bad in (raw[:-1],raw+b"\x00",b"not axml"):
        try:versioned_manifest(bad,BASE)
        except RuntimeError:pass
        else:raise AssertionError("unverified metadata accepted")
    with tempfile.TemporaryDirectory() as tmp:
        t=Path(tmp)
        with zipfile.ZipFile(t/"before.zip","x") as z:
            z.writestr("AndroidManifest.xml",raw)
            z.writestr("classes.dex",b"fixture")
            z.writestr("resources.arsc",b"fixture resources")
            z.writestr("META-INF/NOTICE.txt",b"retain notice")
        apply_version(t/"before.zip",t/"after.zip",BASE+1)
        verify_manifest(t/"before.zip",BASE)
        verify_manifest(t/"after.zip",BASE+1)
        try:verify_manifest(t/"after.zip",BASE)
        except RuntimeError:pass
        else:raise AssertionError("wrong actual manifest version accepted")
        a,b=entries(t/"before.zip"),entries(t/"after.zip")
        need(a["classes.dex"]==b["classes.dex"] and a["resources.arsc"]==b["resources.arsc"],
             "synthetic payload changed")
        # A synthetic signed ZIP models previous v1 signature entries. The
        # actual same-key signed update is independently exercised in CI.
        with zipfile.ZipFile(t/"after.zip") as old,zipfile.ZipFile(t/"signed.zip","x") as signed:
            for info in old.infolist():
                signed.writestr(info.filename,old.read(info),compress_type=info.compress_type)
            for name in ("META-INF/MANIFEST.MF","META-INF/CERT.SF","META-INF/CERT.RSA"):
                signed.writestr(name,b"stale signature")
        prior_hash=digest(t/"signed.zip")
        apply_version(t/"signed.zip",t/"next.zip",BASE+2,BASE+1)
        verify_manifest(t/"next.zip",BASE+2)
        prior_payload=entries(t/"signed.zip")
        next_payload=entries(t/"next.zip")
        need(prior_payload.keys()==next_payload.keys() and
             all(prior_payload[n]==next_payload[n] for n in prior_payload if n!="AndroidManifest.xml"),
             "fixture update changed unrelated bytes")
        with zipfile.ZipFile(t/"next.zip") as z:
            need(not any(signature_entry(n) for n in z.namelist()),"fixture stale signature remains")
            need(z.read("META-INF/NOTICE.txt")==b"retain notice","notice removed")
        need(digest(t/"signed.zip")==prior_hash,"fixture original signed ZIP changed")
        for old_version,new_version in ((BASE,BASE+1),(BASE+1,BASE+3),(BASE+1,BASE)):
            try:apply_version(t/"signed.zip",t/"rejected.zip",new_version,old_version)
            except RuntimeError:pass
            else:raise AssertionError("wrong source or nonmonotonic version accepted")
            need(not (t/"rejected.zip").exists(),"invalid update generated output")
        print("PASS: signed archive reuse, stale signature removal, unchanged non-manifest payload and three negative cases")
        (t/"clock-candidate.apk").write_bytes(b"fixture")
        rec={"package":PACKAGE,"clock_source_revision":PIN,"version_code":BASE,
             "signer_sha256":"a"*64,"apk_sha256":digest(t/"clock-candidate.apk")}
        p=t/"receipt.json";p.write_text(json.dumps(rec))
        need(prior_receipt(p,BASE+1)==rec,"valid upgrade receipt rejected")
        for version in (BASE,BASE+2):
            try:prior_receipt(p,version)
            except RuntimeError:pass
            else:raise AssertionError("invalid version accepted")
        (t/"clock-candidate.apk").write_bytes(b"changed")
        try:prior_receipt(p,BASE+1)
        except RuntimeError:pass
        else:raise AssertionError("changed previous APK accepted")
    print("PASS: frozen source, version-only AXML/archive edit, monotonic version and prior APK integrity fixtures")
def build(a):
    verify_sources()
    need(sys.platform.startswith("linux"),"validated build toolchain requires Linux; no Windows/WSL setup is performed")
    need(a.donor.is_file() and a.donor.stat().st_size==23545730 and digest(a.donor)==DONOR,
         "wrong original OEM donor")
    need(a.keystore.is_file() and not a.keystore.is_symlink(),"owner-controlled signing keystore required")
    need(not a.out.exists(),"output directory already exists; never overwrite a prior build")
    need(a.out.parent.is_dir(),"output parent must already exist")
    need(re.fullmatch(r"[A-Za-z0-9_.-]{1,64}",a.alias),"invalid signing alias")
    previous=prior_receipt(a.previous_receipt,a.version) if a.previous_receipt else None
    need((previous is None and a.version==BASE) or previous is not None,"prior receipt required for upgrade")
    bt=a.sdk/"build-tools"/"35.0.0";jar=a.sdk/"platforms"/"android-30"/"android.jar"
    need(jar.is_file() and all((bt/x).is_file() for x in ("d8","aapt2","zipalign","apksigner")),"exact SDK build tools missing")
    if not previous:
        for tool in ("javac","jar","smali","baksmali","dpkg-query"):
            need(shutil.which(tool),tool+" missing")
        need(run("dpkg-query","-W",package_version_format(),"libsmali-java",capture=True).strip()=="2.5.2.git2771eae-4",
             "assembler package version differs from qualified environment")
        print("PASS: exact qualified assembler version verified")
    if previous:
        need(previous.get("source_blob_lock")==LOCK and previous.get("donor_sha256")==DONOR,
             "prior receipt source identity mismatch")
        prior=a.previous_receipt.parent/"clock-candidate.apk"
        need(verify_signed(prior,bt,previous["version_code"],previous.get("payload_entries"))==
             previous["signer_sha256"],"previous signing receipt does not match actual APK")
        print("PASS: prior APK signature and complete payload independently reverified")
    password=os.environ.get("P555_EPHEMERAL_SIGNING_PASSWORD") if os.environ.get("GITHUB_ACTIONS")=="true" and os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted" else None
    if password is None:
        password=getpass.getpass("Local signing keystore password (not saved): ")
    need(bool(password),"empty signing password")
    env=os.environ.copy();env["P555_LOCAL_KS_PASS"]=password
    env.pop("P555_EPHEMERAL_SIGNING_PASSWORD",None)
    os.environ.pop("P555_EPHEMERAL_SIGNING_PASSWORD",None)
    del password
    with tempfile.TemporaryDirectory(prefix=".p555-build-",dir=a.out.parent) as temp:
        t=Path(temp)
        (t/"result").mkdir()
        if previous:
            need(digest(prior)==previous["apk_sha256"],"prior APK changed after signature verification")
            apply_version(prior,t/"versioned.apk",a.version,previous["version_code"])
            print("PASS: version-only update reuses exact previously signed and verified payload; no DEX rebuild")
        else:
            (t/"classes").mkdir();(t/"dex").mkdir()
            run("javac","--release","8","-classpath",jar,"-d",t/"classes",OEM/"Bootstrap.java")
            run("jar","cf",t/"bootstrap.jar","-C",t/"classes",".")
            run(bt/"d8","--min-api","30","--lib",jar,"--output",t/"dex",t/"bootstrap.jar")
            run(sys.executable,OEM/"build_candidate.py",a.donor,t/"dex/classes.dex",t/"before.apk")
            run(sys.executable,OEM/"limit_bitmap.py",t/"before.apk",t/"qualified.apk")
            apply_version(t/"qualified.apk",t/"versioned.apk",a.version)
        payload=entries(t/"versioned.apk")
        need(not any(n.startswith("lib/") for n in payload),"native library not accepted for ARM32")
        if previous:
            old_payload=previous["payload_entries"]
            need(old_payload.keys()==payload.keys() and
                 all(old_payload[n]==payload[n] for n in old_payload if n!="AndroidManifest.xml"),
                 "upgrade changed non-manifest payload")
            need(payload["AndroidManifest.xml"]!=old_payload["AndroidManifest.xml"],
                 "upgrade did not change version manifest")
        run(bt/"zipalign","-f","4",t/"versioned.apk",t/"aligned.apk")
        apk=t/"result/clock-candidate.apk"
        run(bt/"apksigner","sign","--ks",a.keystore,"--ks-key-alias",a.alias,
            "--ks-pass","env:P555_LOCAL_KS_PASS","--key-pass","env:P555_LOCAL_KS_PASS",
            "--out",apk,t/"aligned.apk",env=env)
        signer=verify_signed(apk,bt,a.version,payload)
        if previous:
            need(signer==previous["signer_sha256"],"signing identity changed; refusing release")
        receipt={"state":"BUILD_ONLY_RELEASE_HOLD","package":PACKAGE,"version_code":a.version,
                 "clock_source_revision":PIN,"source_blob_lock":LOCK,"donor_sha256":DONOR,
                 "apk_sha256":digest(apk),"signer_sha256":signer,"payload_entries":payload,
                 "build_mode":"verified_signed_payload_version_update" if previous else "frozen_source_initial_build",
                 "device_installation_approved":False}
        if previous:
            receipt["previous_apk_sha256"]=previous["apk_sha256"]
        (t/"result/receipt.json").write_text(json.dumps(receipt,indent=2,sort_keys=True)+"\n",encoding="utf-8")
        need(not a.out.exists(),"output path appeared during build")
        (t/"result").rename(a.out)
    print("PASS: signed build-only candidate, exact payload and signer verified; installation not approved")
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--self-test",action="store_true")
    for name in ("donor","sdk","keystore","out","previous-receipt"):
        p.add_argument("--"+name,type=lambda s:Path(s).resolve())
    p.add_argument("--alias",default="p555-clock")
    p.add_argument("--version",type=int,default=BASE)
    a=p.parse_args()
    if a.self_test:
        self_test()
        return
    need(all((a.donor,a.sdk,a.keystore,a.out)),"explicit build paths required")
    build(a)
if __name__=="__main__":
    main()
