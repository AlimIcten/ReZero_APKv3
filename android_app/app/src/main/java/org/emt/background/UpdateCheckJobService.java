package org.emt.background;

import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.ComponentName;
import android.content.Context;
import android.util.Log;

import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import java.io.File;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * Chaquopy-backed JobService for scheduled new-chapter checks.
 * Preserves JOB_ID = 2026 so existing user schedules migrate seamlessly.
 */
public final class UpdateCheckJobService extends JobService {
    public static final int JOB_ID = 2026;
    private static final String TAG = "EMTUpdateJob";
    private final ExecutorService executor = Executors.newSingleThreadExecutor();
    private volatile boolean cancelled = false;

    public static boolean schedule(Context context, long intervalMillis) {
        JobScheduler scheduler = (JobScheduler) context.getSystemService(Context.JOB_SCHEDULER_SERVICE);
        if (scheduler == null) return false;
        if (intervalMillis <= 0) {
            scheduler.cancel(JOB_ID);
            return true;
        }
        JobInfo job = new JobInfo.Builder(
                JOB_ID,
                new ComponentName(context, UpdateCheckJobService.class)
        )
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                .setPersisted(true)
                .setPeriodic(
                        Math.max(JobInfo.getMinPeriodMillis(), intervalMillis),
                        JobInfo.getMinFlexMillis()
                )
                .build();
        JobInfo existing = scheduler.getPendingJob(JOB_ID);
        if (existing != null && existing.equals(job)) return true;
        return scheduler.schedule(job) == JobScheduler.RESULT_SUCCESS;
    }

    @Override
    public boolean onStartJob(final JobParameters params) {
        cancelled = false;
        executor.execute(() -> {
            try {
                if (!Python.isStarted()) {
                    Python.start(new AndroidPlatform(getApplicationContext()));
                }
                if (cancelled) {
                    jobFinished(params, false);
                    return;
                }
                File dataRoot = new File(getFilesDir(), "emt-data");
                dataRoot.mkdirs();
                File seedRoot = new File(getCacheDir(), "emt-seed");
                Python py = Python.getInstance();
                PyObject mod = py.getModule("src.android_bridge");
                PyObject bridge = mod.callAttr("get_bridge", dataRoot.getAbsolutePath(), seedRoot.getAbsolutePath());
                bridge.callAttr("check_new_chapters_now");
                Log.i(TAG, "Scheduled chapter check completed");
            } catch (Exception err) {
                Log.e(TAG, "Scheduled chapter check failed", err);
            } finally {
                jobFinished(params, false);
            }
        });
        return true;
    }

    @Override
    public boolean onStopJob(JobParameters params) {
        cancelled = true;
        return true;
    }

    @Override
    public void onDestroy() {
        executor.shutdownNow();
        super.onDestroy();
    }
}
