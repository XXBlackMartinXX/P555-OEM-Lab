package org.p555.oemclock;
import android.app.Application;
import android.appwidget.AppWidgetHost;
import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.util.ArrayList;
import java.util.List;
public final class Bootstrap extends Application {
    // Compatibility boundary only: the original OEM view has already rendered.
    // The emulator/tablet framebuffer is 768x1024. Keep aspect ratio, alpha
    // and existing artwork; never enlarge a source or override system limits.
    public static android.graphics.Bitmap copyForWidget(android.graphics.Bitmap source) {
        int w = source.getWidth(), h = source.getHeight();
        final double maxPixels = 768.0 * 1024.0;
        final double scale = Math.min(1.0, Math.min(1024.0 / Math.max(w,h),
            Math.sqrt(maxPixels / ((double)w*h))));
        if (scale >= 1.0) return android.graphics.Bitmap.createBitmap(source);
        int width = Math.max(1,(int)Math.floor(w*scale));
        int height = Math.max(1,(int)Math.floor(h*scale));
        android.graphics.Bitmap result = android.graphics.Bitmap.createScaledBitmap(source,width,height,true);
        if (result.getAllocationByteCount() > 3145728)
            throw new IllegalStateException("OEM bitmap still exceeds compatibility budget");
        return result;
    }
    @Override public void onCreate() {
        super.onCreate();
        try {
            Class<?> collection = Class.forName("com.nothing.widget.common.WidgetCollection");
            Class<?> digital = Class.forName("com.nothing.widget.collection.clock.DigitalClockWidget", false, getClassLoader());
            Class<?> analog = Class.forName("com.nothing.widget.collection.clock.AnalogClockDateWeekWidget", false, getClassLoader());
            Field field = collection.getDeclaredField("WIDGET_CLASS");
            field.setAccessible(true);
            Object raw = field.get(null);
            if (!(raw instanceof ArrayList<?>)) throw new IllegalStateException("OEM registry changed");
            @SuppressWarnings("unchecked") List<Class<?>> registry = (List<Class<?>>) raw;
            if (!registry.contains(digital) || !registry.contains(analog)) throw new IllegalStateException("Missing OEM clock entries");
            registry.clear();
            registry.add(digital);
            registry.add(analog);
            Method init = collection.getDeclaredMethod("init", Application.class, AppWidgetHost.class);
            init.setAccessible(true);
            init.invoke(null, this, null);
            Method instance = collection.getDeclaredMethod("getInstance");
            instance.setAccessible(true);
            Object activeCollection = instance.invoke(null);
            Method initWidget = collection.getDeclaredMethod("initWidget");
            initWidget.setAccessible(true);
            initWidget.invoke(activeCollection);
        } catch (ReflectiveOperationException | RuntimeException e) {
            throw new IllegalStateException("OEM initialization failed; candidate not accepted", e);
        }
    }
}
