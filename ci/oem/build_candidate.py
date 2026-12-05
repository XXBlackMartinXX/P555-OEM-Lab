import hashlib, struct, sys, zipfile, zlib, re
from pathlib import Path
sha=lambda b:hashlib.sha256(b).hexdigest()
def require(v,msg):
 if not v:raise RuntimeError(msg)
P=lambda *v:struct.pack('<'+'I'*len(v),*v)
H=lambda *v:struct.pack('<'+'H'*len(v),*v)
F=0xffffffff
NS='http://schemas.android.com/apk/res/android'
PREFIX='com.nothing.widget.collection.clock.'
CONFIG=PREFIX+'DigitalClockConfigureActivity'
AID=dict(theme=0x1010000,label=0x1010001,icon=0x1010002,name=0x1010003,debuggable=0x101000f,exported=0x1010010,resource=0x1010025,minSdkVersion=0x101020c,versionCode=0x101021b,versionName=0x101021c,targetSdkVersion=0x1010270,allowBackup=0x1010280,hardwareAccelerated=0x10102d3,supportsRtl=0x10103af,minWidth=0x101013f,minHeight=0x1010140,updatePeriodMillis=0x1010250,initialLayout=0x1010251,configure=0x101025d,previewImage=0x10102da,resizeMode=0x1010363,minResizeWidth=0x1010395,minResizeHeight=0x1010396,widgetCategory=0x10103c4,widgetFeatures=0x1010579)
def axml(tree):
 used=set()
 def visit(n):
  tag,attrs,kids=n;used.update(k for k,t,v in attrs if k!='package')
  for child in kids:visit(child)
 visit(tree)
 names=sorted(used,key=AID.__getitem__); ss=names.copy()
 def idx(s):
  if s not in ss:ss.append(s)
  return ss.index(s)
 def chunk(t,hd,body):return H(t,hd)+P(len(body)+8)+body
 def node(t,body):return chunk(t,16,P(0,F)+body)
 android=idx('android');ns=idx(NS)
 def emit(n):
  tag,attrs,kids=n;tagid=idx(tag);a=[]
  for k,t,v in sorted(attrs,key=lambda x:AID.get(x[0],F)):
   name=idx(k);raw=idx(v) if t==3 else F
   a.append(P(F if k=='package' else ns,name,raw)+H(8)+bytes([0,t])+P(raw if t==3 else v))
  return node(0x102,P(F,tagid)+H(20,20,len(a),0,0,0)+b''.join(a))+b''.join(emit(k) for k in kids)+node(0x103,P(F,tagid))
 body=node(0x100,P(android,ns))+emit(tree)+node(0x101,P(android,ns))
 def length(n):return bytes([n]) if n<128 else bytes([(n>>8)|128,n&255])
 pool=b'';offs=[]
 for s in ss:
  offs.append(len(pool));b=s.encode('utf8');pool+=length(len(s.encode('utf-16le'))//2)+length(len(b))+b+b'\0'
 pool+=b'\0'*(-len(pool)%4)
 sp=chunk(1,28,P(len(ss),0,256,28+4*len(ss),0)+P(*offs)+pool)
 return chunk(3,8,sp+chunk(0x180,8,P(*(AID[k] for k in names)))+body)
def N(tag,attrs=(),kids=()):return tag,attrs,kids
def S(k,v):return k,3,v
def R(k,v):return k,1,v
def I(k,v):return k,16,v
def X(k,v):return k,17,v
def B(k,v):return k,18,F if v else 0
def actions(names):return N('intent-filter',kids=[N('action',[S('name',n)]) for n in names])
def metadata():
 broadcasts=['android.appwidget.action.APPWIDGET_UPDATE','android.intent.action.DATE_CHANGED','android.intent.action.LOCALE_CHANGED','android.intent.action.TIME_SET','android.intent.action.TIMEZONE_CHANGED','android.intent.action.SCREEN_ON','com.nothing.nowidget.ACTION_UPDATE_CLOCK_DATE_WIDGET']
 def receiver(name,label,res):return N('receiver',[R('label',label),S('name',PREFIX+name+'WidgetProvider'),B('exported',False)],[actions(broadcasts),N('meta-data',[S('name','android.appwidget.provider'),R('resource',res)])])
 manifest=N('manifest',[I('versionCode',100000),S('versionName','1.0.0'),S('package','com.nothing.launcher')],[N('uses-sdk',[I('minSdkVersion',30),I('targetSdkVersion',29)]),N('application',[R('theme',0x7f12000f),S('label','Nothing OEM clocks (test candidate)'),R('icon',0x7f0804a7),S('name','org.p555.oemclock.Bootstrap'),B('debuggable',False),B('allowBackup',False),B('hardwareAccelerated',True),B('supportsRtl',True)],[N('activity',[R('theme',0x7f120105),S('name',CONFIG),B('exported',False)],[actions(['android.appwidget.action.APPWIDGET_CONFIGURE'])]),receiver('DigitalClock',0x7f1101d3,0x7f140007),receiver('AnalogClockDateWeek',0x7f1101cf,0x7f140000)])])
 def widget(digital):
  attrs=[R('minWidth',0x7f07032a),R('minHeight',0x7f070329),I('updatePeriodMillis',86400000 if digital else 1800000),R('initialLayout',0x7f0d0130 if digital else 0x7f0d0125),R('previewImage',0x7f0804f6 if digital else 0x7f0804f4),X('resizeMode',3),R('minResizeWidth',0x7f070324),R('minResizeHeight',0x7f070323),X('widgetCategory',1)]
  if digital:attrs += [S('configure',CONFIG),X('widgetFeatures',1)]
  return axml(N('appwidget-provider',attrs))
 return {'AndroidManifest.xml':axml(manifest),'res/xml-v31/analog_clock_date_week_widget.xml':widget(False),'res/xml-v31/digital_clock_widget_info.xml':widget(True)}
EXPECTED=['6e2881314da7077f56b6d06b6e80e37fdcf532b13be36378c76439afb19c4171','8616a652cb8a29badaddbe15aa24479474a12e9b15607c53a42e3b82f11ba0fe','b6480e802fe7dd606a14d1e1f48e4fc0fecffb3a728d042ea00e1f6f7f1aacf3']
def dex_patch(b):
 require(sha(b)=='2659e40c5976faf8dcb7b4c6cc9868122aee1af059e90899c631d88c0e987beb','wrong DEX')
 x=bytearray(b)
 for off in [1758400,1758552,1814344,1815056,1822648,1822884]:x[off+8:off+12]=bytes(4)
 edits=[(1758422,'7100354600000c006e10d24202000c016e203e4610006e10464600000000'),(1758454,'000000000000'),(1758462,'00000000'),(1758468,'00000000000000000000000000000000'),(1758574,'6e10de0004000c001a011f586e208e4801000a017100354600000c00380106006e10464600000e006e10d24202000c016e30404640010000000000000000'),(1814388,'000000000000'),(1815078,'0000000000000000'),(1815088,'0000000000000000'),(1822670,'c308'),(1822966,'c308')]
 for p,h in edits:y=bytes.fromhex(h);x[p:p+len(y)]=y
 x[12:32]=hashlib.sha1(x[32:]).digest();x[8:12]=P(zlib.adler32(x[12:]))
 require(sha(x)=='8b1de2ca776c08153fa2132d76140c518453089165909a32a59f93423789cdcf','unexpected patched DEX');return x
if __name__=='__main__':
 donor,bootstrap,output=map(Path,sys.argv[1:]);require(sha(donor.read_bytes())=='2600b08224d2877ccf2b09ac84bebb1ce02374956a2ff1748817f69761506a1e','wrong OEM donor')
 patches=metadata();require([sha(x) for x in patches.values()]==EXPECTED,'metadata regression')
 with zipfile.ZipFile(donor) as z:
  patches['classes5.dex']=dex_patch(z.read('classes5.dex'))
  require(sha(z.read('resources.arsc'))=='564f436f680a895879ea683c1c7a70199d3a5a660606bb268bd30f5f40a5e717','resource table mismatch')
  names=z.namelist();require(len(names)==len(set(names)) and 'classes6.dex' not in names,'invalid archive')
  retained=[n for n in names if not n.endswith('/') and not re.fullmatch(r'META-INF/(?:[^/]+\.(?:SF|RSA|DSA|EC)|MANIFEST\.MF)',n,re.I)]
  require(len(retained)==2105,'unexpected entry count')
  b=bootstrap.read_bytes();require(b[:4]==b'dex\n' and b[12:32]==hashlib.sha1(b[32:]).digest() and struct.unpack_from('<I',b,96)[0]==1,'invalid bootstrap')
  with zipfile.ZipFile(output,'x') as out:
   for n in retained:out.writestr(n,patches.get(n,z.read(n)),compress_type=zipfile.ZIP_STORED if n=='resources.arsc' or z.getinfo(n).compress_type==0 else zipfile.ZIP_DEFLATED)
   out.writestr('classes6.dex',b)
  with zipfile.ZipFile(output) as out:
   require(out.testzip() is None and set(out.namelist())==set(retained+['classes6.dex']),'output archive mismatch')
   require(all(out.read(n)==patches.get(n,z.read(n)) for n in retained) and out.read('classes6.dex')==b,'output bytes differ')
 print('PASS: pinned OEM metadata and lifecycle patch, 2105 original entries verified. Test-only build.')
