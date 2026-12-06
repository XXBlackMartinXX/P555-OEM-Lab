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


def verified_debug_option(root):
    """Prove the installed CLI actually disassembles with debug data omitted."""
    fixture=root/"debug-fixture"
    fixture.mkdir()
    class_path=Path("org/p555/DebugProbe.smali")
    (fixture/"DebugProbe.smali").write_text(
        ".class public Lorg/p555/DebugProbe;\n"
        ".super Ljava/lang/Object;\n"
        ".method public static value()I\n"
        "    .registers 1\n"
        "    .line 42\n"
        "    const/4 v0, 0x1\n"
        "    return v0\n"
        ".end method\n",encoding="utf-8")
    dex=root/"debug-fixture.dex"
    run("smali","assemble","--api","30","--jobs","2","-o",str(dex),str(fixture))
    require(dex.is_file() and dex.stat().st_size>0,"synthetic DEX not produced")
    standard=root/"debug-fixture-standard"
    run("baksmali","disassemble","--api","30","--jobs","2","-o",str(standard),str(dex))
    require((standard/class_path).is_file(),"synthetic standard disassembly missing")
    reference=(standard/class_path).read_text(encoding="utf-8")
    require(re.search(r"(?m)^\s*\.line 42\s*$",reference) is not None,
            "synthetic standard disassembly lacks expected debug line")
    stripped=re.sub(r"(?m)^[ \t]*\.line 42[ \t]*\n","",reference)
    # Separate argument spelling works with JCommander versions that reject
    # the documented equals spelling. Prove behavior rather than trust exit 0.
    for i,option in enumerate((("--debug-info","false"),("--debug-info=false",),("--di","false"))):
        folder=root/f"debug-fixture-option-{i}"
        result=subprocess.run(("baksmali","disassemble","--api","30","--jobs","2",
                               *option,"-o",str(folder),str(dex)),
                              stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        candidate=folder/class_path
        if result.returncode!=0 or not candidate.is_file():
            print(f"Debug CLI probe {i+1}: no valid output (exit {result.returncode})")
            continue
        actual=candidate.read_text(encoding="utf-8")
        # A blank line may accompany the removed debug directive; otherwise
        # compare the entire synthetic class, retaining every instruction.
        nonblank=lambda s: [line for line in s.splitlines() if line.strip()]
        if nonblank(actual)==nonblank(stripped):
            require(set(inventory(folder))=={class_path},"unexpected synthetic class inventory")
            print(f"PASS: debug CLI probe {i+1} removes line metadata and preserves all synthetic code.")
            return option
        print(f"Debug CLI probe {i+1}: unexpected synthetic class contents")
    raise RuntimeError("No debug-info CLI form passed the synthetic check; release withheld")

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
        mismatches=[p for p in expected if expected[p]!=actual[p]]
        if mismatches:
            # Disassemble both actual DEX files independently without debug info.
            # Never suppress arbitrary textual differences or remove instructions,
            # signatures, annotations, fields, branch targets or catch handlers.
            # The original debug-aware assembly above is still used for output.
            semantic_before=t/"semantic-before"
            semantic_after=t/"semantic-after"
            debug_option=verified_debug_option(t)
            for folder,dex_path in ((semantic_before,t/"input.dex"),(semantic_after,patched)):
                run("baksmali","disassemble","--api","30","--jobs","2",
                    *debug_option,"-o",str(folder),str(dex_path))
                require(set(inventory(folder))==set(expected),
                        "debug-independent disassembly missing classes or incomplete")
            semantic_target=semantic_before/TARGET
            semantic_old=semantic_target.read_text(encoding="utf-8")
            semantic_updated=edit(semantic_old)
            require(semantic_updated.replace(NEW,OLD,1)==semantic_old,
                    "unintended debug-independent source change")
            semantic_target.write_text(semantic_updated,encoding="utf-8")
            semantic_expected=inventory(semantic_before)
            semantic_actual=inventory(semantic_after)
            require(set(semantic_expected)==set(semantic_actual)==set(expected),
                    "debug-independent class inventory changed")
            semantic_mismatches=[p for p in semantic_expected
                                 if semantic_expected[p]!=semantic_actual[p]]
            require(not semantic_mismatches,
                    f"DEX roundtrip changed {len(semantic_mismatches)} debug-independent class texts; release withheld")
            require((semantic_after/TARGET).read_text(encoding="utf-8")==semantic_updated,
                    "debug-independent rendering boundary roundtrip failed")
            print(f"PASS: {len(mismatches)} debug-aware class text differences; all debug-independent classes match exactly.")
        else:
            require((after/TARGET).read_text(encoding="utf-8")==updated,
                    "rendering boundary roundtrip failed")
        dex=patched.read_bytes()
        with zipfile.ZipFile(dst,"x") as out:
            for item in inp.infolist():
                out.writestr(item,dex if item.filename=="classes5.dex" else inp.read(item.filename))
        with zipfile.ZipFile(dst) as out:
            require(out.testzip() is None and out.namelist()==inp.namelist(),"APK archive invalid")
            require(all(out.read(n)==inp.read(n) for n in inp.namelist() if n!="classes5.dex"),
                    "unrelated APK entry changed")
            require(out.read("classes5.dex")==dex,"patched DEX lost")
        print(f"PASS: {len(expected)} reassembled classes match expected debug-independent disassembly; only the intended rendering-output invocation changed.")
        print("PASS: original artwork, fonts, layouts and all unrelated APK entries preserved.")
