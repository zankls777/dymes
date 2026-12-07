package com.bom3.shell;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.provider.OpenableColumns;

import java.io.File;
import java.io.FileNotFoundException;

/**
 * 最小安装包 ContentProvider。
 *
 * 背景：Android 7.0 起不允许把 file:// 交给其它应用（FileUriExposedException），
 * 而本工程无 androidx，无法使用 FileProvider，故自实现一个只暴露单个固定文件的 Provider：
 *   content://com.bom3.shell.apk/BOM3-update.apk
 * 系统安装器凭 Intent 上的 FLAG_GRANT_READ_URI_PERMISSION 临时读取该文件。
 */
public class ApkProvider extends ContentProvider {

    /** 与 AndroidManifest.xml 中 provider 的 authorities 保持一致 */
    public static final String AUTHORITY = "com.bom3.shell.apk";
    /** 更新包固定文件名，下载与安装共用 */
    public static final String APK_NAME = "BOM3-update.apk";

    /** 更新包落盘位置：优先应用外部私有目录，不可用时退回内部目录 */
    public static File apkFile(Context ctx) {
        File dir = ctx.getExternalFilesDir(null);
        if (dir == null) {
            dir = ctx.getFilesDir();
        }
        return new File(dir, APK_NAME);
    }

    /** 安装时使用的 content:// 地址 */
    public static Uri uriFor() {
        return Uri.parse("content://" + AUTHORITY + "/" + APK_NAME);
    }

    @Override
    public boolean onCreate() {
        return true;
    }

    @Override
    public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        File f = apkFile(getContext());
        if (!f.exists()) {
            throw new FileNotFoundException(f.getAbsolutePath());
        }
        return ParcelFileDescriptor.open(f, ParcelFileDescriptor.MODE_READ_ONLY);
    }

    /** 只读：支持系统安装器查询文件名与大小 */
    @Override
    public Cursor query(Uri uri, String[] projection, String selection,
                        String[] selectionArgs, String sortOrder) {
        File f = apkFile(getContext());
        String[] cols = projection != null ? projection
                : new String[]{OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE};
        MatrixCursor cursor = new MatrixCursor(cols, 1);
        Object[] row = new Object[cols.length];
        for (int i = 0; i < cols.length; i++) {
            if (OpenableColumns.DISPLAY_NAME.equals(cols[i])) {
                row[i] = APK_NAME;
            } else if (OpenableColumns.SIZE.equals(cols[i])) {
                row[i] = f.length();
            }
        }
        cursor.addRow(row);
        return cursor;
    }

    @Override
    public String getType(Uri uri) {
        return "application/vnd.android.package-archive";
    }

    @Override
    public Uri insert(Uri uri, ContentValues values) {
        return null;
    }

    @Override
    public int delete(Uri uri, String selection, String[] selectionArgs) {
        return 0;
    }

    @Override
    public int update(Uri uri, ContentValues values, String selection, String[] selectionArgs) {
        return 0;
    }
}
