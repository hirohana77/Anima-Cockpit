package com.anima.cockpit;

import android.app.Application;

import java.io.File;
import java.io.FileOutputStream;
import java.io.PrintWriter;
import java.io.StringWriter;
import java.nio.charset.StandardCharsets;

public class AnimaApp extends Application {

    public static final String CRASH_FILE = "last_crash.txt";

    @Override
    public void onCreate() {
        super.onCreate();
        final Thread.UncaughtExceptionHandler prev = Thread.getDefaultUncaughtExceptionHandler();
        Thread.setDefaultUncaughtExceptionHandler(new Thread.UncaughtExceptionHandler() {
            @Override
            public void uncaughtException(Thread thread, Throwable throwable) {
                try {
                    StringWriter sw = new StringWriter();
                    PrintWriter pw = new PrintWriter(sw);
                    pw.println("Thread: " + (thread != null ? thread.getName() : "unknown"));
                    if (throwable != null) {
                        throwable.printStackTrace(pw);
                    }
                    pw.flush();
                    File f = new File(getFilesDir(), CRASH_FILE);
                    FileOutputStream fos = new FileOutputStream(f, false);
                    fos.write(sw.toString().getBytes(StandardCharsets.UTF_8));
                    fos.close();
                } catch (Throwable ignored) {
                }
                if (prev != null) {
                    prev.uncaughtException(thread, throwable);
                }
            }
        });
    }
}
