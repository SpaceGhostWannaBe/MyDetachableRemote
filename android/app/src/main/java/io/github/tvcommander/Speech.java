package io.github.tvcommander;

import android.content.Context;
import android.os.Bundle;
import android.speech.tts.TextToSpeech;
import android.speech.tts.UtteranceProgressListener;
import android.speech.tts.Voice;

import java.io.File;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/**
 * "Speak on the TV" with the phone's own text-to-speech engine. Python calls synthesize() from a
 * worker thread; it writes a WAV file that the server hands to the TV over Google Cast.
 */
public final class Speech {
    private static final int MAX_VOICES = 8;
    private static TextToSpeech tts;
    private static final CountDownLatch ready = new CountDownLatch(1);
    private static volatile boolean ok;
    private static final ConcurrentHashMap<String, String[]> pending = new ConcurrentHashMap<>();
    private static final ConcurrentHashMap<String, CountDownLatch> waits = new ConcurrentHashMap<>();

    private Speech() {}

    /** Call once, on the main thread, before Python starts. */
    public static synchronized void init(Context context) {
        if (tts != null) return;
        tts = new TextToSpeech(context.getApplicationContext(), status -> {
            ok = status == TextToSpeech.SUCCESS;
            ready.countDown();
        });
        tts.setOnUtteranceProgressListener(new UtteranceProgressListener() {
            @Override public void onStart(String id) {}
            @Override public void onDone(String id) { finish(id, null); }
            @Override public void onError(String id) { finish(id, "The phone's voice couldn't say that"); }
            @Override public void onError(String id, int code) { finish(id, "The phone's voice couldn't say that (error " + code + ")"); }
        });
    }

    private static void finish(String id, String error) {
        pending.put(id, new String[]{error});
        CountDownLatch latch = waits.get(id);
        if (latch != null) latch.countDown();
    }

    private static boolean waitReady() {
        try {
            return ready.await(15, TimeUnit.SECONDS) && ok;
        } catch (InterruptedException e) {
            return false;
        }
    }

    /** [id, label] for each voice to offer; the first is the default. Call off the main thread. */
    public static String[][] voices() {
        List<String[]> out = new ArrayList<>();
        out.add(new String[]{"", "Phone voice (default)"});
        if (!waitReady()) return out.toArray(new String[0][]);
        try {
            Set<Voice> all = tts.getVoices();
            String lang = Locale.getDefault().getLanguage();
            if (all != null) {
                List<Voice> sorted = new ArrayList<>(all);
                sorted.sort((a, b) -> a.getName().compareTo(b.getName()));
                for (Voice v : sorted) {
                    if (out.size() > MAX_VOICES) break;
                    if (v.isNetworkConnectionRequired()) continue;
                    if (v.getFeatures() != null && v.getFeatures().contains(TextToSpeech.Engine.KEY_FEATURE_NOT_INSTALLED)) continue;
                    if (!v.getLocale().getLanguage().equals(lang)) continue;
                    out.add(new String[]{v.getName(), v.getLocale().getDisplayName() + " · " + v.getName()});
                }
            }
        } catch (RuntimeException ignored) {
            // Some engines throw from getVoices(); the default voice still works.
        }
        return out.toArray(new String[0][]);
    }

    /** Writes text as a WAV file at path. Returns null when it worked, else what went wrong. */
    public static String synthesize(String text, String voice, String path) {
        if (!waitReady()) return "The phone has no text-to-speech voice. Install one in Android Settings › Text-to-speech";
        String id = UUID.randomUUID().toString();
        CountDownLatch done = new CountDownLatch(1);
        waits.put(id, done);
        try {
            synchronized (Speech.class) {
                if (voice != null && !voice.isEmpty()) {
                    Set<Voice> all = tts.getVoices();
                    if (all != null) {
                        for (Voice v : all) {
                            if (v.getName().equals(voice)) { tts.setVoice(v); break; }
                        }
                    }
                } else if (tts.getDefaultVoice() != null) {
                    tts.setVoice(tts.getDefaultVoice());
                }
                int r = tts.synthesizeToFile(text, new Bundle(), new File(path), id);
                if (r != TextToSpeech.SUCCESS) return "The phone's voice couldn't start";
            }
            if (!done.await(60, TimeUnit.SECONDS)) return "The phone's voice took too long";
            String[] result = pending.remove(id);
            return result == null ? null : result[0];
        } catch (InterruptedException e) {
            return "Stopped";
        } finally {
            waits.remove(id);
        }
    }
}
