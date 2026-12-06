from copy import copy
import tempfile
import zipfile
from pathlib import Path

def require(ok,msg):
    if not ok:
        raise RuntimeError(msg)

def write_candidate_archive(inp,dst,dex):
    names=inp.namelist()
    require(len(names)==len(set(names)) and names.count("classes5.dex")==1,"unexpected APK inventory")
    with zipfile.ZipFile(dst,"x") as out:
        out.comment=inp.comment
        for item in inp.infolist():
            payload=dex if item.filename=="classes5.dex" else inp.read(item)
            # ZipFile.writestr mutates the supplied ZipInfo, including header_offset.
            # Keep the source archive's objects intact for all subsequent reads.
            out.writestr(copy(item),payload)
    with zipfile.ZipFile(dst) as out:
        require(out.testzip() is None and out.namelist()==names,"APK archive invalid")
        require(out.comment==inp.comment,"APK archive comment changed")
        require(all(out.read(n)==inp.read(n) for n in names if n!="classes5.dex"),
                "unrelated APK entry changed")
        require(all(out.getinfo(n).compress_type==inp.getinfo(n).compress_type for n in names),
                "APK compression methods changed")
        require(out.read("classes5.dex")==dex,"patched DEX lost")

def archive_self_test():
    with tempfile.TemporaryDirectory(prefix="p555-zip-fixture-") as root:
        src=Path(root)/"original.apk";dst=Path(root)/"candidate.apk"
        data={"classes.dex":b"base dex", "classes5.dex":b"old dex", "resources.arsc":b"stored resources", "res/font/test.ttf":b"font"*400, "assets/":b""}
        with zipfile.ZipFile(src,"x") as z:
            z.comment=b"synthetic fixture"
            for name,payload in data.items():
                method=zipfile.ZIP_DEFLATED if name.endswith(".ttf") else zipfile.ZIP_STORED
                z.writestr(name,payload,compress_type=method)
        for replacement in (b"longer replacement dex"*200,b"x"):
            with zipfile.ZipFile(src) as inp:
                offsets=[i.header_offset for i in inp.infolist()]
                write_candidate_archive(inp,dst,replacement)
                require([i.header_offset for i in inp.infolist()]==offsets,"source ZIP offsets mutated")
                require(inp.testzip() is None and all(inp.read(n)==v for n,v in data.items()),"source ZIP corrupted in memory")
                with zipfile.ZipFile(dst) as out:
                    require(out.read("classes5.dex")==replacement,"fixture replacement mismatch")
                    require(out.getinfo("res/font/test.ttf").compress_type==zipfile.ZIP_DEFLATED,"compressed entry changed")
                    require(out.getinfo("resources.arsc").compress_type==zipfile.ZIP_STORED,"stored resource changed")
                try:
                    write_candidate_archive(inp,dst,b"overwrite")
                except FileExistsError:
                    pass
                else:
                    raise AssertionError("existing APK overwritten")
            dst.unlink()
        # Demonstrate the old failure with the same synthetic archive and a longer DEX.
        with zipfile.ZipFile(src) as inp:
            with zipfile.ZipFile(dst,"x") as out:
                for item in inp.infolist():
                    out.writestr(item,b"replacement"*200 if item.filename=="classes5.dex" else inp.read(item))
            try:
                inp.read("resources.arsc")
            except zipfile.BadZipFile:
                pass
            else:
                raise AssertionError("old archive mutation failure not reproduced")
    print("PASS: APK copy regression; old failure reproduced, longer/shorter DEX replacements and source integrity verified")

if __name__=='__main__':
    archive_self_test()
