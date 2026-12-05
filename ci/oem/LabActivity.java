package org.p555.clocklab;
import android.app.Activity;
import android.appwidget.*;
import android.content.*;
import android.graphics.Bitmap;
import android.graphics.drawable.BitmapDrawable;
import android.os.*;
import android.view.*;
import android.widget.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.*;

public final class LabActivity extends Activity {
    private static final String OEM="com.nothing.launcher";
    private static final String PREFIX="com.nothing.widget.collection.clock.";
    private static final String[] NAMES={"DigitalClockWidgetProvider","AnalogClockDateWeekWidgetProvider"};
    private final Handler handler=new Handler();
    private final Tracking[] views=new Tracking[2];
    private final String[] first=new String[2];
    private final long[] firstAt=new long[2];
    private final boolean[] changed=new boolean[2];
    private AppWidgetHost host;
    private String phase, token;
    private long started;
    private boolean running;
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        phase=getIntent().getStringExtra("phase");
        token=getIntent().getStringExtra("token");
        if (phase==null || token==null || !token.matches("[a-f0-9]{32}")) {finish();return;}
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        try {
            AppWidgetManager manager=AppWidgetManager.getInstance(this);
            host=new AppWidgetHost(this,55530) {
                @Override protected AppWidgetHostView onCreateView(Context c,int id,AppWidgetProviderInfo info) {return new Tracking(c);}
            };
            host.startListening();
            if ("remove".equals(phase)) {
                int[] ids=host.getAppWidgetIds();
                if(ids.length!=2) throw new IllegalStateException("binding count "+ids.length);
                for(int id:ids)host.deleteAppWidgetId(id);
                if(host.getAppWidgetIds().length!=0)throw new IllegalStateException("bindings remain");
                status("PASS","bindings removed");return;
            }
            boolean config="config".equals(phase);
            if(!config && !"initial".equals(phase))throw new IllegalArgumentException("unexpected phase");
            int count=0;
            for(AppWidgetProviderInfo info:manager.getInstalledProviders())
                if(OEM.equals(info.provider.getPackageName()))count++;
            if(count!=2)throw new IllegalStateException("expected two providers, got "+count);
            LinearLayout panel=new LinearLayout(this);
            panel.setOrientation(LinearLayout.VERTICAL);panel.setGravity(Gravity.CENTER);
            panel.setBackgroundColor(0xffdddddd);setContentView(panel);
            int digital=-1;
            for(int i=0;i<2;i++) {
                ComponentName cn=new ComponentName(OEM,PREFIX+NAMES[i]);
                Bundle options=new Bundle();
                options.putInt(AppWidgetManager.OPTION_APPWIDGET_MIN_WIDTH,280);
                options.putInt(AppWidgetManager.OPTION_APPWIDGET_MAX_WIDTH,280);
                options.putInt(AppWidgetManager.OPTION_APPWIDGET_MIN_HEIGHT,220);
                options.putInt(AppWidgetManager.OPTION_APPWIDGET_MAX_HEIGHT,220);
                options.putInt(AppWidgetManager.OPTION_APPWIDGET_HOST_CATEGORY,AppWidgetProviderInfo.WIDGET_CATEGORY_HOME_SCREEN);
                int id=getPreferences(MODE_PRIVATE).getInt(NAMES[i],-1);
                if(id<0) {
                    if(!config)throw new IllegalStateException("binding lost");
                    id=host.allocateAppWidgetId();
                    if(!manager.bindAppWidgetIdIfAllowed(id,cn,options))throw new IllegalStateException("bind denied: "+cn);
                    if(!getPreferences(MODE_PRIVATE).edit().putInt(NAMES[i],id).commit())throw new IllegalStateException("id not saved");
                }
                AppWidgetProviderInfo info=manager.getAppWidgetInfo(id);
                if(info==null || !cn.equals(info.provider))throw new IllegalStateException("wrong provider");
                if(i==0)digital=id;
                views[i]=(Tracking)host.createView(this,id,info);
                panel.addView(views[i],new LinearLayout.LayoutParams(dp(280),dp(220)));
                manager.updateAppWidgetOptions(id,options);
            }
            if(config) {
                status("CONFIGURE","launching original OEM configuration activity");
                host.startAppWidgetConfigureActivityForResult(this,digital,0,100,null);
            }else{
                started=SystemClock.elapsedRealtime();running=true;
                status("RUNNING","waiting for OEM provider bitmaps");
                handler.postDelayed(this::sample,1000);
            }
        }catch(Exception e){status("FAIL",e.toString());}
    }
    @Override protected void onActivityResult(int req,int result,Intent data){
        super.onActivityResult(req,result,data);
        if(req==100)status(result==RESULT_OK?"PASS":"FAIL","configuration result "+result);
    }
    private int dp(int n){return (int)(n*getResources().getDisplayMetrics().density+.5f);}
    private void sample(){
        if(!running)return;
        try {
            boolean both=true;StringBuilder report=new StringBuilder();
            for(int i=0;i<2;i++){
                String hash=views[i].bitmapHash();
                if(hash==null)both=false;
                else if(first[i]==null){first[i]=hash;firstAt[i]=SystemClock.elapsedRealtime();}
                else if(SystemClock.elapsedRealtime()-firstAt[i]>=61000 && !first[i].equals(hash))changed[i]=true;
                report.append(NAMES[i]).append(" updates=").append(views[i].updates).append(" layout=").append(Integer.toHexString(views[i].layout)).append(" bitmap=").append(hash).append(" changed=").append(changed[i]).append('\n');
            }
            if(both && changed[0] && changed[1]){running=false;status("PASS",report.toString());return;}
            if(SystemClock.elapsedRealtime()-started>165000){running=false;status("FAIL","OEM bitmap/tick timeout\n"+report);return;}
            status("RUNNING",report.toString());handler.postDelayed(this::sample,1000);
        }catch(Exception e){running=false;status("FAIL",e.toString());}
    }
    private void status(String result,String detail){
        try {
            File tmp=new File(getFilesDir(),"status.tmp");
            try(FileOutputStream out=new FileOutputStream(tmp)){
                out.write(("TOKEN="+token+"\nPHASE="+phase+"\nRESULT="+result+"\n"+detail+"\n").getBytes(StandardCharsets.UTF_8));
                out.getFD().sync();
            }
            if(!tmp.renameTo(new File(getFilesDir(),"status.txt")))throw new IllegalStateException("status rename");
        }catch(Exception e){throw new IllegalStateException(e);}
    }
    @Override protected void onDestroy(){running=false;handler.removeCallbacksAndMessages(null);if(host!=null)host.stopListening();super.onDestroy();}
    private static final class Tracking extends AppWidgetHostView{
        int updates,layout;
        Tracking(Context c){super(c);}
        @Override public void updateAppWidget(RemoteViews r){
            if(r!=null && OEM.equals(r.getPackage())){updates++;layout=r.getLayoutId();}
            super.updateAppWidget(r);
        }
        String bitmapHash() throws Exception {
            if(updates==0 || !(layout==0x7f0d012b||layout==0x7f0d012c||layout==0x7f0d012d||layout==0x7f0d0135||layout==0x7f0d0136))return null;
            for(int id:new int[]{0x7f0a00c4,0x7f0a0301}){
                View v=findViewById(id);
                if(!(v instanceof ImageView) || !v.isShown() || v.getWidth()<=0 || v.getHeight()<=0)continue;
                if(!(((ImageView)v).getDrawable() instanceof BitmapDrawable))continue;
                Bitmap b=((BitmapDrawable)((ImageView)v).getDrawable()).getBitmap();
                if(b==null||b.getWidth()<16||b.getHeight()<16||b.getWidth()>4096||b.getHeight()>4096)continue;
                if(b.getAllocationByteCount()>3145728 || (long)b.getWidth()*b.getHeight()>786432L)
                    throw new IllegalStateException("widget exceeded tablet bitmap budget: "+b.getWidth()+"x"+b.getHeight()+" bytes="+b.getAllocationByteCount());
                Bitmap copy=b.copy(Bitmap.Config.ARGB_8888,false);
                if(copy==null)continue;
                try {
                    MessageDigest d=MessageDigest.getInstance("SHA-256");int[] row=new int[copy.getWidth()];byte[] bytes=new byte[row.length*4];Set<Integer> colors=new HashSet<>();int visible=0;
                    for(int y=0;y<copy.getHeight();y++){
                        copy.getPixels(row,0,row.length,0,y,row.length,1);
                        for(int x=0;x<row.length;x++){int p=row[x];if((p>>>24)>=16)visible++;if(colors.size()<32)colors.add(p);bytes[x*4]=(byte)(p>>>24);bytes[x*4+1]=(byte)(p>>>16);bytes[x*4+2]=(byte)(p>>>8);bytes[x*4+3]=(byte)p;}
                        d.update(bytes);
                    }
                    if(visible<16||colors.size()<2)continue;
                    StringBuilder s=new StringBuilder();for(byte x:d.digest())s.append(String.format(Locale.ROOT,"%02x",x&255));return s.toString();
                }finally{copy.recycle();}
            }
            return null;
        }
    }
}
