package org.p555.oemclock;
import android.app.Application;
import android.appwidget.AppWidgetHost;
import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.util.ArrayList;
import java.util.List;
public final class Bootstrap extends Application {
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
