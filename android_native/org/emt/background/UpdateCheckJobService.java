package org.emt.background;

import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobServiceEngine;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.Process;
import android.util.Log;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import org.kivy.android.PythonService;

/** JobScheduler owns the lifetime; p4a owns Python in this dedicated process. */
public final class UpdateCheckJobService extends PythonService {
    public static final int JOB_ID = 2026;
    private static final String TAG = "EMTUpdateJob";
    private final Handler handler = new Handler(Looper.getMainLooper());
    private JobServiceEngine engine;
    private JobParameters active;
    private boolean started;

    public static boolean schedule(Context context, long intervalMillis) {
        JobScheduler scheduler = (JobScheduler) context.getSystemService(Context.JOB_SCHEDULER_SERVICE);
        if (scheduler == null) return false;
        if (intervalMillis <= 0) {
            scheduler.cancel(JOB_ID);
            return true;
        }
        JobInfo job = new JobInfo.Builder(JOB_ID,
                new ComponentName(context, UpdateCheckJobService.class))
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                .setPersisted(true)
                .setPeriodic(Math.max(JobInfo.getMinPeriodMillis(), intervalMillis),
                        JobInfo.getMinFlexMillis())
                .build();
        // Re-registering equal periodic jobs resets their timing window and can
        // stop an active check. Preserve the existing job across UI startups.
        JobInfo existing = scheduler.getPendingJob(JOB_ID);
        if (existing != null && existing.equals(job)) return true;
        return scheduler.schedule(job) == JobScheduler.RESULT_SUCCESS;
    }

    @Override
    public void onCreate() {
        super.onCreate();
        engine = new JobServiceEngine(this) {
            @Override
            public boolean onStartJob(JobParameters params) {
                if (started) return false; // A Python interpreter runs once per process.
                started = true;
                active = params;
                try {
                    // Reuse the generated p4a paths and entrypoint, never start an FGS.
                    Class<?> generated = Class.forName(getPackageName() + ".ServiceEmtchecker");
                    Intent intent = (Intent) generated.getMethod("getDefaultIntent", Context.class,
                            String.class, String.class, String.class, String.class)
                            .invoke(null, UpdateCheckJobService.this, "", "", "", "");
                    intent.putExtra("serviceStartAsForeground", "false");
                    UpdateCheckJobService.super.onStartCommand(intent, 0, 1);
                    Log.i(TAG, "Scheduled check started");
                    return true;
                } catch (Exception error) {
                    active = null;
                    Log.e(TAG, "Cannot initialize scheduled check", error);
                    handler.postDelayed(() -> Process.killProcess(Process.myPid()), 1000);
                    return false;
                }
            }

            @Override
            public boolean onStopJob(JobParameters params) {
                active = null;
                // p4a cannot interrupt its interpreter safely. Atomic repositories
                // survive process death; only this checker's process is terminated.
                Log.i(TAG, "Scheduled check stopped by system");
                handler.postDelayed(() -> Process.killProcess(Process.myPid()), 250);
                return true;
            }
        };
    }

    @Override
    public IBinder onBind(Intent intent) {
        return engine.getBinder();
    }

    public boolean isScheduledCheck() {
        return true;
    }

    /** Called on the Python worker before p4a's native exit terminates this process. */
    public void finishScheduledCheck() {
        CountDownLatch finished = new CountDownLatch(1);
        Runnable finish = () -> {
            try {
                if (active != null) {
                    JobParameters params = active;
                    active = null;
                    engine.jobFinished(params, false);
                    Log.i(TAG, "Scheduled check finished");
                }
            } finally {
                // jobFinished queues its Binder acknowledgement on this same
                // Looper. Cross a second queue turn before native Python exits.
                handler.post(() -> finished.countDown());
            }
        };
        if (Looper.myLooper() == Looper.getMainLooper()) finish.run();
        else {
            handler.post(finish);
            try {
                if (!finished.await(5, TimeUnit.SECONDS)) {
                    Log.w(TAG, "Timed out completing scheduled check");
                }
            } catch (InterruptedException error) {
                Thread.currentThread().interrupt();
            }
        }
    }
}
