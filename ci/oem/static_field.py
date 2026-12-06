"""Strict static field verification of an independently reproduced assembler drift.

The only accepted textual difference is a single static declaration with an
identical field identity, access flags and typed initialization. Scalar
initializers may be restored from the hash-pinned input at the same encoded
width. Nothing is inferred from source literal spelling or a no-op roundtrip.
"""
import difflib
import hashlib
import re
import struct
import zlib

def need(ok,msg):
    if not ok:
        raise RuntimeError(msg)

SCALAR={0x00:("B",1,True),0x02:("S",2,True),0x03:("C",2,False),
        0x04:("I",4,True),0x06:("J",8,True),0x10:("F",4,False),
        0x11:("D",8,False)}
def default(desc):
    if desc in "ZBCSIJFD" and len(desc)==1:
        return (desc,0)
    if desc.startswith(("L","[")):
        return ("null",None)
    raise RuntimeError("unsupported static field type")

class Dex:
    def __init__(self,data):
        self.data=data
        need(len(data)>=112 and data[:4]==b"dex\n" and self.u32(32)==len(data)
             and self.u32(36)==112 and self.u32(40)==0x12345678,"unexpected DEX header")
        need(data[12:32]==hashlib.sha1(data[32:]).digest()
             and self.u32(8)==zlib.adler32(data[12:]),"invalid DEX integrity")
        self.ns,self.os,self.nt,self.ot=self.words(56,4)
        self.nf,self.of=self.words(80,2)
        self.nc,self.oc=self.words(96,2)
        for size,off,stride in ((self.ns,self.os,4),(self.nt,self.ot,4),
                                (self.nf,self.of,8),(self.nc,self.oc,32)):
            need(off+size*stride<=len(data),"DEX table bounds")

    def words(self,pos,n):
        return struct.unpack_from("<"+"I"*n,self.data,pos)
    def u32(self,pos):
        return self.words(pos,1)[0]
    def uleb(self,pos):
        value=0
        for i in range(5):
            need(0<=pos<len(self.data),"truncated ULEB")
            b=self.data[pos];pos+=1
            value|=(b&127)<<(7*i)
            if b<128:
                need(value<=0xffffffff,"ULEB overflow")
                return value,pos
        raise RuntimeError("oversized ULEB")
    def string(self,index):
        need(index<self.ns,"string index out of bounds")
        _,p=self.uleb(self.u32(self.os+4*index))
        q=self.data.find(b"\0",p)
        need(q>=p,"unterminated DEX string")
        return self.data[p:q]
    def type(self,index):
        need(index<self.nt,"type index out of bounds")
        return self.string(self.u32(self.ot+4*index)).decode("ascii")
    def field(self,index):
        need(index<self.nf,"field index out of bounds")
        c,t,n=struct.unpack_from("<HHI",self.data,self.of+8*index)
        return self.type(c),self.string(n),self.type(t)
    def value(self,pos,desc):
        start=pos
        need(pos<len(self.data),"truncated encoded value")
        header=self.data[pos];pos+=1
        typ,arg=header&31,header>>5
        if typ in (0x1e,0x1f):
            need((typ==0x1e and arg==0 and desc.startswith(("L","["))) or
                 (typ==0x1f and arg<=1 and desc=="Z"),"unexpected null/boolean initializer")
            return (("null",None) if typ==0x1e else ("Z",arg)),start,pos
        n=arg+1
        need(pos+n<=len(self.data),"truncated initializer")
        b=self.data[pos:pos+n];pos+=n
        if typ in SCALAR:
            tag,width,signed=SCALAR[typ]
            need(desc==tag and n<=width,"unexpected numeric initializer type/width")
            value=int.from_bytes(b,"little",signed=signed)
            if typ in (0x10,0x11):
                value <<= 8*(width-n)
            return (tag,value),start,pos
        if typ==0x17 and desc=="Ljava/lang/String;":
            need(n<=4,"oversized string index")
            return ("string",self.string(int.from_bytes(b,"little"))),start,pos
        if typ==0x18 and desc=="Ljava/lang/Class;":
            need(n<=4,"oversized type index")
            return ("class",self.type(int.from_bytes(b,"little"))),start,pos
        raise RuntimeError("unsupported encoded static field initializer")
    def static_fields(self,descriptor):
        records=[self.words(self.oc+32*i,8) for i in range(self.nc)]
        found=[r for r in records if self.type(r[0])==descriptor]
        need(len(found)==1,"affected class not found uniquely")
        cd,sv=found[0][6:8]
        need(cd!=0,"affected class has no class data")
        sizes=[]
        for _ in range(4):
            n,cd=self.uleb(cd);sizes.append(n)
        fields=[];idx=0
        need(sizes[0]<=self.nf,"static field count out of bounds")
        for _ in range(sizes[0]):
            diff,cd=self.uleb(cd);idx+=diff
            flags,cd=self.uleb(cd)
            c,name,desc=self.field(idx)
            need(c==descriptor and flags&8,"static field identity mismatch")
            fields.append(((name,desc),flags))
        count,pos=self.uleb(sv) if sv else (0,0)
        need(count<=len(fields),"too many static values")
        result={}
        for i,(key,flags) in enumerate(fields):
            need(key not in result,"duplicate field")
            value,start,end=self.value(pos,key[1]) if i<count else (default(key[1]),None,None)
            if i<count:
                pos=end
            result[key]=(flags,value,start,end)
        return result

def semantics(fields):
    return {key:(v[0],v[1]) for key,v in fields.items()}

def field_identity(line):
    prefix=line.strip().partition(" = ")[0]
    parts=prefix.split()
    need(len(parts)>=3 and parts[0]==".field" and "static" in parts[1:-1],
         "difference is not a static field")
    name,sep,desc=parts[-1].rpartition(":")
    need(sep and name and desc,"invalid field declaration")
    return prefix,(name.encode("utf-8"),desc)

def prove_field(original,candidate,descriptor,left,right,allow_restore=True):
    a,b=left.splitlines(),right.splitlines()
    changes=[(tag,i,j,k,l) for tag,i,j,k,l in
             difflib.SequenceMatcher(None,a,b,autojunk=False).get_opcodes() if tag!="equal"]
    need(len(changes)==1,"not exactly one field difference")
    tag,i,j,k,l=changes[0]
    need(tag=="replace" and j-i==l-k==1,"not a single replaced field line")
    prefix,key=field_identity(a[i])
    prefix2,key2=field_identity(b[k])
    need(prefix==prefix2 and key==key2,"field declaration identity or modifiers changed")
    old=Dex(original).static_fields(descriptor)
    new=Dex(candidate).static_fields(descriptor)
    need(old.keys()==new.keys() and key in old,"field inventory changed")
    need(all(old[x][0]==new[x][0] for x in old),"field access flags changed")
    need(all(old[x][1]==new[x][1] for x in old if x!=key),"unrelated static initializer changed")
    if semantics(old)==semantics(new):
        print("PASS: independently decoded field identities, flags and typed initializers are equal")
        return candidate,False
    need(allow_restore,"restored field semantics still differ")
    _,ov,os,oe=old[key];_,nv,ns,ne=new[key]
    need(None not in (os,oe,ns,ne),"non-equivalent implicit initializer; release withheld")
    old_raw=original[os:oe];new_raw=candidate[ns:ne]
    need(ov[0]==nv[0] and ov[0] in "BCSIJFDZ" and len(old_raw)==len(new_raw),
         "initializer drift is not a same-width scalar; release withheld")
    # Restore the original scalar encoding, never a pool index or reference.
    patched=bytearray(candidate);patched[ns:ne]=old_raw
    patched[12:32]=hashlib.sha1(patched[32:]).digest()
    struct.pack_into("<I",patched,8,zlib.adler32(patched[12:]))
    output=bytes(patched)
    need(semantics(Dex(output).static_fields(descriptor))==semantics(old),
         "restored static values do not match original")
    need(all(output[i]==candidate[i] for i in range(32,len(output)) if not ns<=i<ne),
         "unrelated DEX bytes changed during field restoration")
    print("PASS: restored original same-width scalar encoding; independently verified every static field in affected class")
    return output,True

def self_test():
    def decode(data,desc):
        d=object.__new__(Dex);d.data=data
        return d.value(0,desc)[0]
    assert decode(bytes([0x04,0xff]),"I")==("I",-1)
    assert decode(bytes([0x30,0x80,0x3f]),"F")==("F",0x3f800000)
    assert decode(bytes([0x10,0x80]),"F")==("F",0x80000000)
    assert decode(bytes([0x1f]),"Z")==("Z",0)
    assert decode(bytes([0x3f]),"Z")==("Z",1)
    assert decode(bytes([0x1e]),"Ljava/lang/String;")==default("Ljava/lang/String;")
    assert default("F")!=("F",0x80000000)
    assert field_identity(".field public static a:I = 0x0")==(".field public static a:I",(b"a","I"))
    for data,desc in [(bytes([0x04,0]),"F"),(bytes([0x1e]),"I"),(bytes([0x5f]),"Z"),(bytes([0x24,0]),"I")]:
        try: decode(data,desc)
        except RuntimeError: pass
        else: raise AssertionError("invalid initializer accepted")
    print("PASS: typed scalar decoder, signed zero, null/boolean defaults and invalid-value rejection")

if __name__=="__main__":
    self_test()
