"""Apply one invocation change after the previously pinned OEM patch.
All original drawing/layout code remains. Disassembly is never committed or
published. The whole DEX is reassembled, so binary identity is not implied.
"""
import hashlib
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

def require(ok,msg):
    if not ok:
        raise RuntimeError(msg)

def run(*args):
    result=subprocess.run(args,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    require(result.returncode==0,f"{args[0]} {args[1]} failed ({result.returncode}); no candidate published")

TARGET=Path("com/nothing/widget/ui/ViewRootSimulator.smali")
OLD="Landroid/graphics/Bitmap;->createBitmap(Landroid/graphics/Bitmap;)Landroid/graphics/Bitmap;"
NEW="Lorg/p555/oemclock/Bootstrap;->copyForWidget(Landroid/graphics/Bitmap;)Landroid/graphics/Bitmap;"
METHOD=re.compile(r"(?ms)^\.method public getBitmap\(\)Landroid/graphics/Bitmap;\n.*?^\.end method[ \t]*$")

def edit(text):
    matches=list(METHOD.finditer(text))
    require(len(matches)==1,"unexpected ViewRootSimulator method")
    body=matches[0].group()
    require(body.count(OLD)==1 and "->performTraversals()V" in body and "->mBitmap:Landroid/graphics/Bitmap;" in body,
            "unexpected original rendering boundary")
    require(re.search(r"(?m)^\s*invoke-static\s+\{v0\},\s*"+re.escape(OLD)+r"\s*$",body) is not None,
            "unexpected original invocation registers")
    updated=body.replace(OLD,NEW)
    return text[:matches[0].start()]+updated+text[matches[0].end():]

def inventory(root):
    return {p.relative_to(root):hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob("*.smali")}

if __name__=="__main__":
    src,dst=map(Path,sys.argv[1:])
    require(not dst.exists(),"refusing overwrite")
    with tempfile.TemporaryDirectory(prefix="p555-bitmap-",dir=src.parent) as tmp, zipfile.ZipFile(src) as inp:
        t=Path(tmp)
        original=inp.read("classes5.dex")
        require(hashlib.sha256(original).hexdigest()=="8b1de2ca776c08153fa2132d76140c518453089165909a32a59f93423789cdcf",
                "unexpected lifecycle DEX")
        (t/"input.dex").write_bytes(original)
        before=t/"before";after=t/"after";patched=t/"output.dex"
        run("baksmali","disassemble","--api","30","--jobs","2","-o",str(before),str(t/"input.dex"))
        p=before/TARGET
        old=p.read_text(encoding="utf-8")
        updated=edit(old)
        require(updated.replace(NEW,OLD,1)==old,"unintended source change")
        p.write_text(updated,encoding="utf-8")
        expected=inventory(before)
        run("smali","assemble","--api","30","--jobs","2","-o",str(patched),str(before))
        run("baksmali","disassemble","--api","30","--jobs","2","-o",str(after),str(patched))
        actual=inventory(after)
        require(set(actual)==set(expected),"reassembled class inventory changed")
        mismatches=[str(p) for p in expected if expected[p]!=actual[p]]
        require(not mismatches,f"DEX roundtrip changed {len(mismatches)} class texts; release withheld")
        require((after/TARGET).read_text(encoding="utf-8")==updated,"rendering boundary roundtrip failed")
        dex=patched.read_bytes()
        with zipfile.ZipFile(dst,"x") as out:
            for item in inp.infolist():
                out.writestr(item,dex if item.filename=="classes5.dex" else inp.read(item.filename))
        with zipfile.ZipFile(dst) as out:
            require(out.testzip() is None and out.namelist()==inp.namelist(),"APK archive invalid")
            require(all(out.read(n)==inp.read(n) for n in inp.namelist() if n!="classes5.dex"),
                    "unrelated APK entry changed")
            require(out.read("classes5.dex")==dex,"patched DEX lost")
        print(f"PASS: {len(expected)} reassembled classes match expected disassembly; only rendering-output invocation changed.")
        print("PASS: original artwork, fonts, layouts and all unrelated APK entries preserved.")
