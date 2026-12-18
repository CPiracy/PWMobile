package com.zeus.zeusnativedownloader;

import java.util.Map;

@SuppressWarnings("unused")
public class NativeDownloader {
    public NativeDownloader() {}
    public int getProgress(int id) { return 100; }
    public int getState(int id) { return 2; }
    public void init(android.content.Context c) {}
    public void pause(int id) {}
    public void resume(int id) {}
    public void setListener(Object l) {}
    public int start(String url, String path, Map<String, String> opts) { return 1; }
    public void stop(int id) {}
}
