package org.emt.background;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.os.Environment;
import android.os.ParcelFileDescriptor;
import android.provider.OpenableColumns;

import java.io.File;
import java.io.FileNotFoundException;
import java.io.IOException;
import java.util.List;
import java.util.Locale;

/**
 * Minimal read-only ContentProvider for sharing exported EPUB and gallery image files
 * on Android 8-16+ without requiring androidx.core FileProvider.
 */
public final class EpubContentProvider extends ContentProvider {
    private static final String MIME_EPUB = "application/epub+zip";
    private static final String MIME_JPG = "image/jpeg";
    private static final String MIME_PNG = "image/png";
    private static final String MIME_APK = "application/vnd.android.package-archive";
    private static final String[] DEFAULT_COLUMNS = new String[] {
            OpenableColumns.DISPLAY_NAME,
            OpenableColumns.SIZE,
    };

    @Override
    public boolean onCreate() {
        return true;
    }

    private File resolveSafeFile(Uri uri) throws FileNotFoundException {
        Context context = getContext();
        if (context == null || uri == null) {
            throw new FileNotFoundException("Invalid URI");
        }
        List<String> segments = uri.getPathSegments();
        if (segments == null || segments.size() != 2) {
            throw new FileNotFoundException("Invalid path");
        }
        String rootKey = segments.get(0);
        String fileName = segments.get(1);
        if (fileName == null || fileName.isEmpty()
                || fileName.contains("/") || fileName.contains("\\") || fileName.contains("..")) {
            throw new FileNotFoundException("Invalid filename");
        }
        String lower = fileName.toLowerCase(Locale.ROOT);

        File baseDir;
        if ("downloads".equals(rootKey)) {
            if (!lower.endsWith(".epub")) {
                throw new FileNotFoundException("Invalid EPUB filename");
            }
            File downloads = Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS);
            baseDir = new File(downloads, "EMT_Translator");
        } else if ("output".equals(rootKey)) {
            if (!lower.endsWith(".epub")) {
                throw new FileNotFoundException("Invalid EPUB filename");
            }
            baseDir = new File(new File(context.getFilesDir(), "emt-data"), "output");
        } else if ("share".equals(rootKey)) {
            if (!(lower.endsWith(".epub") || lower.endsWith(".jpg")
                    || lower.endsWith(".jpeg") || lower.endsWith(".png"))) {
                throw new FileNotFoundException("Invalid share filename");
            }
            baseDir = new File(context.getCacheDir(), "emt-share");
        } else if ("updates".equals(rootKey)) {
            if (!lower.endsWith(".apk")) {
                throw new FileNotFoundException("Invalid APK filename");
            }
            baseDir = new File(context.getCacheDir(), "emt-updates");
        } else {
            throw new FileNotFoundException("Unsupported root");
        }

        try {
            File canonicalBase = baseDir.getCanonicalFile();
            File target = new File(canonicalBase, fileName).getCanonicalFile();
            String basePrefix = canonicalBase.getPath() + File.separator;
            if (!target.getPath().startsWith(basePrefix) || !target.isFile()) {
                throw new FileNotFoundException("File not found");
            }
            return target;
        } catch (IOException exc) {
            throw new FileNotFoundException("File access denied");
        }
    }

    @Override
    public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        if (mode == null || !"r".equals(mode)) {
            throw new SecurityException("Read-only provider");
        }
        File file = resolveSafeFile(uri);
        return ParcelFileDescriptor.open(file, ParcelFileDescriptor.MODE_READ_ONLY);
    }

    @Override
    public String getType(Uri uri) {
        if (uri != null) {
            String last = uri.getLastPathSegment();
            if (last != null) {
                String lower = last.toLowerCase(Locale.ROOT);
                if (lower.endsWith(".jpg") || lower.endsWith(".jpeg")) {
                    return MIME_JPG;
                }
                if (lower.endsWith(".png")) {
                    return MIME_PNG;
                }
                if (lower.endsWith(".apk")) {
                    return MIME_APK;
                }
            }
        }
        return MIME_EPUB;
    }

    @Override
    public Cursor query(Uri uri, String[] projection, String selection, String[] selectionArgs, String sortOrder) {
        try {
            File file = resolveSafeFile(uri);
            String[] cols = (projection != null && projection.length > 0) ? projection : DEFAULT_COLUMNS;
            MatrixCursor cursor = new MatrixCursor(cols, 1);
            Object[] row = new Object[cols.length];
            for (int i = 0; i < cols.length; i++) {
                if (OpenableColumns.DISPLAY_NAME.equals(cols[i])) {
                    row[i] = file.getName();
                } else if (OpenableColumns.SIZE.equals(cols[i])) {
                    row[i] = file.length();
                }
            }
            cursor.addRow(row);
            return cursor;
        } catch (FileNotFoundException exc) {
            return new MatrixCursor(DEFAULT_COLUMNS, 0);
        }
    }

    @Override
    public Uri insert(Uri uri, ContentValues values) {
        throw new UnsupportedOperationException("Read-only");
    }

    @Override
    public int delete(Uri uri, String selection, String[] selectionArgs) {
        throw new UnsupportedOperationException("Read-only");
    }

    @Override
    public int update(Uri uri, ContentValues values, String selection, String[] selectionArgs) {
        throw new UnsupportedOperationException("Read-only");
    }
}
